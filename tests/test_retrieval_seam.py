"""P5: the module seam dispatches (docs/tasks/pgvector-p5.md P5.1/P5.2/P5.4).

app/rag/vectorstore.py keeps its function-level entry points (§2.3 — the
seam-mocking tests keep their file) but they become DISPATCHERS over the
P3/P4 adapters:

- get_retriever(context: AccessContext) — the graph's retrieval seam; the
  argument is the CONTEXT, never a filter dict. The Pinecone leg renders
  its $in internally (adapter.filter_for — the ONLY place the dict is
  built); the pgvector leg derives audiences in SQL through a thin
  retriever shim. None / {} / the OLD dict shape are REFUSED (§A7 fail
  closed — a dict at this seam means a caller that bypassed the context
  contract).
- add_documents(..., context) / delete_document_vectors(doc_id,
  context=...) — forward to the configured backend's add_chunks/
  delete_document (the P4 Protocol made the actor mandatory; P5.3 makes
  the kwarg required on this seam once every caller names its actor —
  transitional default None until then, DECLARED).

RED before the dispatch exists (recorded in docs/evidence/
pgvector-p5-evidence.md): get_retriever takes ``filter: dict`` — a
context is truthy, so it is passed through as the "filter" and the fake's
$in reader crashes; add_documents/delete_document_vectors raise TypeError
on the unknown ``context`` kwarg; vector_store="pgvector" is ignored by
the seam (it still calls the Pinecone factory).
"""
from uuid import uuid4

import pytest

from app.services.access import AccessContext, ORG_ONLY

ORG_TEXT = "Seam org chunk: the VPN portal requires MFA."
ALICE_TEXT = "Seam private chunk for Alice only."
BOB_TEXT = "Seam private chunk for Bob only."
GA_TEXT = "Seam group chunk for GA."


@pytest.fixture
def pinecone_fake(monkeypatch):
    """The fake Pinecone beneath the LEGACY retriever path (the contract
    suite's fake, re-exported so both seam suites share one behavior)."""
    from tests.test_vectorstore_contract import _FakeStore

    fake = _FakeStore()
    import app.rag.vectorstore as vs

    monkeypatch.setattr(vs, "get_vectorstore", lambda: fake)
    return fake


@pytest.fixture
def pinecone_backend(monkeypatch, joined_session_factory):
    """The REAL Pinecone adapter behind the dispatch — filter_for resolves
    a user context through the resolver on the test engine."""
    from app.rag import vector_backend

    adapter = vector_backend.PineconeVectorStoreAdapter(
        session_factory=joined_session_factory
    )
    monkeypatch.setattr(vector_backend, "get_vector_store_backend", lambda: adapter)
    return adapter


def _seed_fake(fake, chunks: list[tuple[str, str, list[str]]]):
    """(doc_id, text, read_access) triples via the fake's own add path."""
    from langchain_core.documents import Document

    fake.add_documents(
        [
            Document(
                page_content=text,
                metadata={"doc_id": doc_id, "read_access": tokens,
                          "scope": "org" if tokens == ["org"] else "private",
                          "source": f"{doc_id}.md"},
            )
            for doc_id, text, tokens in chunks
        ],
        ids=[f"{doc_id}-0" for doc_id, _, _ in chunks],
    )


def _doc_ids(docs):
    return {str(d.metadata["doc_id"]) for d in docs}


def test_get_retriever_user_context_is_audience_filtered(
        pinecone_fake, pinecone_backend):
    """get_retriever(AccessContext(user)) ≡ backend.search(q, context):
    the seam and the store agree, and the audience boundary holds."""
    alice = uuid4()
    bob = uuid4()
    _seed_fake(pinecone_fake, [
        ("org", ORG_TEXT, ["org"]),
        ("alice", ALICE_TEXT, [f"user:{alice}"]),
        ("bob", BOB_TEXT, [f"user:{bob}"]),
    ])
    ctx = AccessContext(user=alice)
    from app.rag import vectorstore as vs

    seam_docs = vs.get_retriever(ctx).invoke("q")
    store_docs = pinecone_backend.search("q", context=ctx, k=10)
    assert _doc_ids(seam_docs) == _doc_ids(store_docs) == {
        "org", "alice",
    }, "the seam must be exactly the store's audience-filtered search"


def test_get_retriever_org_only_and_refusals(pinecone_fake, pinecone_backend):
    """ORG_ONLY sees org only; None / {} / the OLD dict shape are refused
    (§A7 — a dict at the context seam is a caller that bypassed the
    contract, not a legal filter)."""
    from app.rag import vectorstore as vs

    _seed_fake(pinecone_fake, [("org", ORG_TEXT, ["org"])])
    assert _doc_ids(vs.get_retriever(ORG_ONLY).invoke("q")) == {"org"}
    with pytest.raises(ValueError, match="AccessContext"):
        vs.get_retriever(None)
    with pytest.raises(ValueError, match="AccessContext"):
        vs.get_retriever({})
    with pytest.raises(ValueError, match="AccessContext"):
        vs.get_retriever({"read_access": {"$in": ["org"]}})


def test_get_retriever_pgvector_leg(db_session, admin_session, monkeypatch,
                                    joined_session_factory):
    """vector_store="pgvector" → the seam returns the PgVectorStore-backed
    retriever; the invoke contract equals the store's context search, and
    the audience boundary holds through REAL row-level security (the same
    world shape as the RLS suite: org + alice-private + GA group)."""
    from sqlalchemy import text

    from app.core.config import get_settings
    from app.rag import vector_backend
    from app.rag import vectorstore as vs
    from tests.test_vectorstore_contract import _FakeStore, _HashEmbedder

    monkeypatch.setattr(get_settings(), "vector_store", "pgvector")
    monkeypatch.setattr(vs, "get_embeddings", lambda: _HashEmbedder())
    # the store the dispatch builds resolves its sessions through the
    # module-level get_sessionmaker — bind it to the test engine (the H8
    # DATABASE_URL sentinel would fail loudly instead). get_sessionmaker's
    # REAL shape is a factory OF session factories: calling it yields the
    # sessionmaker (here: joined_session_factory), calling THAT yields a
    # Session — the contract the hotfix normalized the adapters to.
    monkeypatch.setattr(vector_backend, "get_sessionmaker",
                        lambda url=None: joined_session_factory)
    # stay offline whatever the dispatch does today (RED: it ignores the
    # setting and would hit the Pinecone factory)
    monkeypatch.setattr(vs, "get_vectorstore", lambda: _FakeStore())

    alice = admin_session.execute(
        text("INSERT INTO users (username, password_hash, role, is_active,"
             " must_change_password) VALUES ('seam-alice', 'x', 'user', true,"
             " false) RETURNING id")).scalar_one()
    ga = admin_session.execute(
        text("INSERT INTO groups (name, kind, is_active) VALUES ('seam-ga',"
             " 'department', true) RETURNING id")).scalar_one()
    qvec = "[" + ",".join(["0.1"] * 1536) + "]"
    ids = {}
    for key, sql, params in [
        ("org", "INSERT INTO documents (scope, display_name, storage_path, checksum,"
                " size_bytes, status) VALUES ('org', 'seam-org.md', 'x', :c, 1,"
                " 'indexed') RETURNING id", {"c": uuid4().hex}),
        ("alice_priv", "INSERT INTO documents (scope, owner_id, display_name,"
                       " storage_path, checksum, size_bytes, status) VALUES"
                       " ('private', :o, 'seam-alice.md', 'x', :c, 1, 'indexed')"
                       " RETURNING id", {"o": str(alice), "c": uuid4().hex}),
        ("ga_doc", "INSERT INTO documents (scope, group_id, display_name,"
                   " storage_path, checksum, size_bytes, status) VALUES ('group',"
                   " :g, 'seam-ga.md', 'x', :c, 1, 'indexed') RETURNING id",
         {"g": str(ga), "c": uuid4().hex}),
    ]:
        ids[key] = admin_session.execute(text(sql), params).scalar_one()
    admin_session.execute(text(
        "INSERT INTO group_memberships (group_id, user_id, role)"
        " VALUES (:g, :u, 'member')"), {"g": str(ga), "u": str(alice)})
    for key, content in [("org", ORG_TEXT), ("alice_priv", ALICE_TEXT),
                         ("ga_doc", GA_TEXT)]:
        admin_session.execute(text(
            "INSERT INTO document_chunks (document_id, chunk_index, content,"
            " embedding, embedding_model) VALUES (:d, 0, :c, CAST(:v AS vector),"
            " 'text-embedding-3-small')"),
            {"d": str(ids[key]), "c": content, "v": qvec})
    admin_session.commit()

    org_docs = vs.get_retriever(ORG_ONLY).invoke("q")
    assert _doc_ids(org_docs) == {str(ids["org"])}

    alice_docs = vs.get_retriever(AccessContext(user=alice)).invoke("q")
    assert _doc_ids(alice_docs) == {str(ids["org"]), str(ids["alice_priv"]),
                                    str(ids["ga_doc"])}


def test_add_and_delete_dispatch_to_the_configured_backend(monkeypatch):
    """add_documents/delete_document_vectors forward to the CONFIGURED
    adapter's add_chunks/delete_document with the caller's context; the
    legacy ids-list return dies with the dispatch (the chunk count is the
    contract — routes use len(chunks))."""
    from app.rag import vector_backend
    from app.rag import vectorstore as vs

    calls = []

    class _SpyBackend:
        def add_chunks(self, chunks, **kwargs):
            calls.append(("add_chunks", list(chunks), kwargs))
            return len(chunks)

        def delete_document(self, doc_id, **kwargs):
            calls.append(("delete_document", str(doc_id), kwargs))

    monkeypatch.setattr(vector_backend, "get_vector_store_backend",
                        lambda: _SpyBackend())
    n = vs.add_documents(
        [type("C", (), {"page_content": "x", "metadata": {}})()],
        doc_id="doc-1", scope="org", owner_id=None, source_name="x.md",
        group_id=None, context=ORG_ONLY,
    )
    assert n == 1
    vs.delete_document_vectors("doc-1", context=ORG_ONLY)
    assert [c[0] for c in calls] == ["add_chunks", "delete_document"]
    assert calls[0][2]["context"] is ORG_ONLY
    assert calls[1][2]["context"] is ORG_ONLY
    assert calls[0][2]["doc_id"] == "doc-1"


# --- P5.2: the graph state carries the AccessContext ------------------------
# (the route-arrival pins are the P5 forms of test_documents_b4's
# authenticated/legacy chat pins — converted THERE, red-first against the
# unwired routes; the state-shape gate lives here.)


def test_state_carries_access_context_not_a_filter_dict():
    """§2.3: AgentState.retrieval_filter (a Pinecone $in dict) is GONE —
    the state carries access_context: Optional[AccessContext]. The key
    says what it is; nothing Pinecone-shaped crosses the seam."""
    from app.rag.state import AgentState

    assert "access_context" in AgentState.__annotations__
    assert "retrieval_filter" not in AgentState.__annotations__


# --- P5.4: pool discipline extended to the search path (§11.6) --------------
# Disclosure: §2.3's session-per-search was implemented WITH the merged
# P5.1+P5.2 step, so these gates are REGRESSION pins (they passed on
# arrival) — recorded honestly in docs/evidence/pgvector-p5-evidence.md.


def test_search_session_is_short_lived_and_released(db_session, monkeypatch):
    """A user-context search opens EXACTLY ONE short session (the audiences
    read), closes it BEFORE the retriever runs, and holds NOTHING across a
    SLOW search or after ask() — the §2.3/§A8 discipline at the seam.

    P7 (declared): this gate pins the PINECONE ADAPTER's discipline (the
    §8.3 rollback backend until P10) — the fake store IS the Pinecone
    behavior under test, so the dispatch opts into pinecone explicitly.
    The pgvector product path's discipline is pinned by
    test_pgvector_default_ask_holds_nothing_across_the_graph below."""
    from tests.conftest import TEST_DATABASE_URL

    from app.core.config import get_settings

    from app.rag import vector_backend
    from app.rag import workflow as wf
    from app.rag.state import EvidenceGrade, RouteDecision
    from tests.test_vectorstore_contract import _FakeStore

    monkeypatch.setattr(get_settings(), "vector_store", "pinecone")
    real_factory = vector_backend.get_sessionmaker(TEST_DATABASE_URL)
    counts = {"opens": 0, "outstanding": 0, "peak": 0, "at_retriever": None}

    class _CountingSession:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def close(self):
            counts["outstanding"] -= 1
            return self._inner.close()

    def counting_sessionmaker():
        """The sessionmaker shape: each call opens one counted session."""
        counts["opens"] += 1
        counts["outstanding"] += 1
        counts["peak"] = max(counts["peak"], counts["outstanding"])
        return _CountingSession(real_factory())

    def counting_get_sessionmaker(url=None):
        """db.py's shape: the factory-of-factories."""
        return counting_sessionmaker

    monkeypatch.setattr(vector_backend, "get_sessionmaker", counting_get_sessionmaker)

    alice = uuid4()
    fake = _FakeStore()
    fake.add_documents(
        [type("D", (), {"page_content": ORG_TEXT,
                        "metadata": {"doc_id": "org", "read_access": ["org"],
                                     "scope": "org", "source": "org.md"}})()],
        ids=["org-0"],
    )
    import app.rag.vectorstore as vs

    monkeypatch.setattr(vs, "get_vectorstore", lambda: fake)

    class _SlowRetrieverStore:
        def __init__(self, inner):
            self._inner = inner

        def as_retriever(self, search_kwargs):
            counts["at_retriever"] = counts["outstanding"]
            inner = self._inner

            class _R:
                def invoke(self, _q):
                    import time

                    time.sleep(0.05)  # the slow search nothing may be held across
                    return inner.as_retriever(search_kwargs).invoke(_q)

            return _R()

    monkeypatch.setattr(vs, "get_vectorstore", lambda: _SlowRetrieverStore(fake))

    class FakeLLM:
        def with_structured_output(self, schema, method=None):
            class _S:
                def invoke(self, prompt):
                    if schema is RouteDecision:
                        return RouteDecision(route="kb")
                    return EvidenceGrade(grade="good")

            return _S()

        def invoke(self, prompt):
            return type("R", (), {"content": "Answer."})()

    monkeypatch.setattr(wf, "llm", lambda: FakeLLM())
    out = wf.ask("q", access_context=AccessContext(user=alice))
    assert out["source_used"] in ("private_kb", "direct", "kb")

    assert counts["opens"] == 1, "exactly ONE audiences session per search"
    assert counts["at_retriever"] == 0, "the session closed BEFORE the retriever ran"
    assert counts["outstanding"] == 0, "nothing held after ask()"
    assert counts["peak"] == 1, "never more than one concurrent seam session"


def test_org_only_search_opens_zero_sessions(db_session, monkeypatch):
    """ORG_ONLY needs no DB at all (D8) — the seam must not open a session.

    P7 (declared): pins the PINECONE ADAPTER's ORG_ONLY shortcut (the
    rollback backend until P10) — its static ORG_ONLY_FILTER needs no
    resolver session. On the pgvector default the KNN query itself needs
    ONE session (the audience derivation lives IN the search SQL), which
    the new default-path gate pins below."""
    from tests.conftest import TEST_DATABASE_URL

    from app.core.config import get_settings

    from app.rag import vector_backend
    from app.rag import workflow as wf
    from app.rag.state import EvidenceGrade, RouteDecision
    from tests.test_vectorstore_contract import _FakeStore

    monkeypatch.setattr(get_settings(), "vector_store", "pinecone")
    real_factory = vector_backend.get_sessionmaker(TEST_DATABASE_URL)
    counts = {"opens": 0}

    def counting_sessionmaker():
        counts["opens"] += 1
        return real_factory()

    def counting_get_sessionmaker(url=None):
        return counting_sessionmaker

    monkeypatch.setattr(vector_backend, "get_sessionmaker", counting_get_sessionmaker)

    fake = _FakeStore()
    fake.add_documents(
        [type("D", (), {"page_content": ORG_TEXT,
                        "metadata": {"doc_id": "org", "read_access": ["org"],
                                     "scope": "org", "source": "org.md"}})()],
        ids=["org-0"],
    )
    import app.rag.vectorstore as vs

    monkeypatch.setattr(vs, "get_vectorstore", lambda: fake)

    class FakeLLM:
        def with_structured_output(self, schema, method=None):
            class _S:
                def invoke(self, prompt):
                    if schema is RouteDecision:
                        return RouteDecision(route="kb")
                    return EvidenceGrade(grade="good")

            return _S()

        def invoke(self, prompt):
            return type("R", (), {"content": "Answer."})()

    monkeypatch.setattr(wf, "llm", lambda: FakeLLM())
    wf.ask("q", access_context=ORG_ONLY)
    assert counts["opens"] == 0, "ORG_ONLY must not touch the database"


# --- P7: the DEFAULT backend's pool discipline at the seam -------------------


def test_pgvector_default_ask_opens_one_short_session_and_holds_nothing(
        db_session, joined_session_factory, monkeypatch):
    """The P7 flip made pgvector the PRODUCT default — this gate pins the
    §A8 discipline on THAT path (the pinecone-adapter gates above opted
    out explicitly): ask() opens EXACTLY ONE short store session (the
    audience derivation lives IN the search SQL, design §5 — there is no
    separate resolver session), closes it before the graph continues,
    and holds NOTHING after the run; the slow EMBEDDING — the model call
    — happens with zero sessions open (the store embeds BEFORE opening
    its session, §2.3)."""
    import time
    from uuid import uuid4

    from tests.conftest import TEST_DATABASE_URL

    from app.core.config import get_settings
    from app.models.user import User
    from app.rag import vector_backend
    from app.rag import workflow as wf
    from app.rag.state import EvidenceGrade, RouteDecision
    from app.rag.vector_backend import PgVectorStore
    from app.services.access import AccessContext, ORG_ONLY
    from tests.test_vectorstore_contract import _HashEmbedder

    admin = User(username=f"seam-admin-{uuid4().hex[:8]}", password_hash="x",
                 role="admin", is_active=True)
    # the manage policy JOINs documents (fail-closed: no chunks for a
    # phantom document) and the search JOINs them too — the documents row
    # comes first, exactly like the contract suite's world fixture.
    from app.models.document import Document

    doc = Document(scope="org", display_name="org.md",
                   storage_path=f"uploads/{uuid4()}/x.md",
                   checksum=uuid4().hex, size_bytes=10, status="indexed")
    db_session.add_all([admin, doc])
    db_session.commit()
    # seed one ORG chunk on the test connection (the contract-suite
    # seeding pattern); the searches below run under the REAL engine the
    # store resolves by default.
    PgVectorStore(session_factory=joined_session_factory,
                  embedder=_HashEmbedder()).add_chunks(
        [type("C", (), {"page_content": ORG_TEXT, "metadata": {}})()],
        doc_id=doc.id, scope="org", owner_id=None, source_name="org.md",
        group_id=None, context=AccessContext(user=admin.id))

    counts = {"opens": 0, "outstanding": 0, "peak": 0, "during_embed": None}
    real_factory = vector_backend.get_sessionmaker(TEST_DATABASE_URL)  # BEFORE the patch

    class _CountingSession:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def close(self):
            counts["outstanding"] -= 1
            return self._inner.close()

    def counting_sessionmaker():
        counts["opens"] += 1
        counts["outstanding"] += 1
        counts["peak"] = max(counts["peak"], counts["outstanding"])
        return _CountingSession(real_factory())

    def counting_get_sessionmaker(url=None):
        return counting_sessionmaker

    monkeypatch.setattr(vector_backend, "get_sessionmaker", counting_get_sessionmaker)

    class _SlowHashEmbedder(_HashEmbedder):
        def embed_query(self, text):
            counts["during_embed"] = counts["outstanding"]
            time.sleep(0.05)  # the model call nothing may be held across
            return super().embed_query(text)

    import app.rag.vectorstore as vs

    monkeypatch.setattr(vs, "get_embeddings", lambda: _SlowHashEmbedder())

    class FakeLLM:
        def with_structured_output(self, schema, method=None):
            class _S:
                def invoke(self, prompt):
                    if schema is RouteDecision:
                        return RouteDecision(route="kb")
                    return EvidenceGrade(grade="good")

            return _S()

        def invoke(self, prompt):
            return type("R", (), {"content": "Answer."})()

    monkeypatch.setattr(wf, "llm", lambda: FakeLLM())

    out = wf.ask("q", access_context=AccessContext(user=admin.id))
    assert out["source_used"] in ("private_kb", "direct", "kb")
    assert any("org.md" in str(c) for c in out.get("citations", [])), (
        "positive control: the default backend must retrieve the org chunk")
    assert counts["during_embed"] == 0, "the model call ran with a session open"
    assert counts["opens"] == 1, "exactly ONE store session per ask()"
    assert counts["peak"] == 1, "never more than one concurrent seam session"
    assert counts["outstanding"] == 0, "nothing held after ask()"

    before = counts["opens"]
    wf.ask("q", access_context=ORG_ONLY)
    assert counts["opens"] - before == 1, "ORG_ONLY: one short search session"
    assert counts["outstanding"] == 0, "nothing held after ask()"


# --- P5 hotfix: the DEFAULT factory must yield Sessions (g1.sh live find) ---


class _FakeResult:
    def scalars(self):
        return self

    def all(self):
        return []  # no memberships → audiences = org + user token


class _FakeSession:
    def execute(self, *a, **kw):
        return _FakeResult()

    def close(self):
        pass


class _FakeSessionmaker:
    """db.py's REAL shape: get_sessionmaker() → a sessionmaker; calling THAT
    yields a Session."""

    def __call__(self):
        return _FakeSession()


def _fake_get_sessionmaker(url=None):
    return _FakeSessionmaker()


def test_pinecone_default_factory_yields_sessions_for_user_context(monkeypatch):
    """HOTFIX (found by the live g1.sh run, 2026-12-07): the adapter's
    DEFAULT factory is db.py's get_sessionmaker — a factory OF session
    factories. Binding it raw made `self.session_factory()` return the
    SESSIONMAKER, so every USER-context search died on
    `'sessionmaker' object has no attribute 'execute'` (ORG_ONLY never
    touches a session — why b2.sh's legacy chat stayed green while every
    authenticated g1.sh query errored with source_used=None). The adapter
    must normalize the default to the call→Session contract the injected
    test factories already follow."""
    from app.rag import vector_backend

    monkeypatch.setattr(vector_backend, "get_sessionmaker", _fake_get_sessionmaker)
    adapter = vector_backend.PineconeVectorStoreAdapter()  # the DEFAULT factory
    uid = uuid4()
    f = adapter.filter_for(AccessContext(user=uid))
    assert f == {"read_access": {"$in": ["org", f"user:{uid}"]}}


def test_pgvector_default_factory_yields_sessions(monkeypatch):
    """The same latent shape bug in PgVectorStore's default factory: every
    operation opens `self.session_factory()` — it must be a Session, not a
    sessionmaker (contract-tested only with injected factories until now)."""
    from app.rag import vector_backend

    monkeypatch.setattr(vector_backend, "get_sessionmaker", _fake_get_sessionmaker)
    store = vector_backend.PgVectorStore()
    session = store.session_factory()
    assert hasattr(session, "execute") and hasattr(session, "close"), (
        "the default factory must yield a SESSION per call, not a sessionmaker"
    )
