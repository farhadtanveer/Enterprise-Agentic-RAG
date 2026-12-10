"""B4: documents flow — ACL filter (§A7/§A11.5), doc_id-scoped chunk ids
(M2 follow-up), legacy ingest routing (D8), MAX_UPLOAD_MB (413), and
Postgres↔Pinecone delete consistency (§A9.1).

Pinecone is faked everywhere (offline suite); the live semantic check is
gated in tests/test_live_pinecone.py.
"""
import hashlib
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as _ObserverSession

from app.api import auth as auth_api
from app.api import conversations as conv_api
from app.api import routes as legacy_routes
from app.core.config import get_settings
from app.core.db import get_db
from app.main import app as fastapi_app
from app.models.audit_event import AuditEvent
from app.models.document import Document
from app.services import conversations as svc_conv
from app.services import documents as docs_service
from app.services import users
from app.services.access import AccessContext, DbAccessResolver, ORG_ONLY
from app.services.retrieval import ORG_ONLY_FILTER
from app.services.ratelimit import SlidingWindowLimiter

PEER = ("203.0.113.5", 50000)
PASSWORD = "a valid longer passphrase"


@pytest.fixture(autouse=True)
def _fresh_limiters(monkeypatch):
    monkeypatch.setattr(conv_api, "chat_limiter", SlidingWindowLimiter(10**9))
    monkeypatch.setattr(auth_api, "login_limiter", SlidingWindowLimiter(10**9))


@pytest.fixture()
def client(db_session):
    def _override():
        yield db_session

    fastapi_app.dependency_overrides[get_db] = _override
    yield TestClient(fastapi_app, client=PEER)
    fastapi_app.dependency_overrides.clear()


def make_user(db, username, password=PASSWORD):
    user = users.create_user(db, username, password=password)
    db.commit()
    return user


def login(client, username):
    r = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200
    return r.json()["csrf_token"]


# --- ACL filters (§A7, review of §A11.5) ---------------------------------------


def test_filter_builders():
    """CONTRACT CHANGE (G1.2, DECISION #9): the authenticated filter is built
    by the AccessResolver with STRICTLY prefixed tokens — "org" plus
    "user:<id>" (plus group:<id> tokens when memberships exist; covered in
    tests/security/test_access_resolver.py). The old bare-UUID form is gone."""
    class U:
        id = "01900000-0000-7000-8000-000000000001"

    class _NoMemberships:
        def scalars(self):
            return self

        def all(self):
            return []

    class _DB:
        def execute(self, *a, **kw):
            return _NoMemberships()

    # P5.5: the resolver exposes AUDIENCES (the dict rendering is
    # adapter-owned — pinned in test_retrieval_acl/test_retrieval_seam)
    assert DbAccessResolver(_DB()).audiences_for(U()) == [
        "org", "user:01900000-0000-7000-8000-000000000001",
    ]
    assert ORG_ONLY_FILTER == {"read_access": {"$in": ["org"]}}


def test_authenticated_chat_sends_the_session_users_context(client, db_session, monkeypatch):
    user = make_user(db_session, "acl-user")
    csrf = login(client, "acl-user")
    conv = client.post("/api/conversations", json={}, headers={"X-CSRF-Token": csrf}).json()
    captured = {}

    def fake_ask(question, access_context=None):
        captured["context"] = access_context
        return {
            "answer": "ok", "source_used": "direct", "trace": [],
            "citations": [], "current_query": question, "token_usage": {},
        }

    monkeypatch.setattr(conv_api, "ask", fake_ask)
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"question": "what is in the KB?"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r.status_code == 200
    # P5 (§2.3): TX1 builds the CONTEXT; the audiences it resolves to are
    # the resolver's business (rendered at search time — pinned by the
    # adapter pins in test_access_resolver/test_retrieval_seam).
    assert captured["context"] == AccessContext(user=user.id)


def test_legacy_chat_sends_org_only(client, db_session, monkeypatch):
    """D8: a static value proves no identity — legacy retrieval never sees
    private chunks (the ORG_ONLY context resolves to org-only audiences)."""
    make_user(db_session, "legacy-acl")
    captured = {}

    def fake_ask(question, access_context=None):
        captured["context"] = access_context
        return {"answer": "ok", "source_used": "direct", "trace": [], "citations": [], "current_query": question}

    monkeypatch.setattr(legacy_routes, "ask", fake_ask)
    r = client.post("/api/chat", json={"question": "any question at all"})
    assert r.status_code == 200
    assert captured["context"] is ORG_ONLY


def test_get_retriever_is_context_required(monkeypatch):
    """§A7 via the P5 seam: get_retriever takes an AccessContext — None,
    an empty value, or the OLD dict shape are refused loudly (a dict at
    the context seam is a caller that bypassed the contract). DECLARED
    contract change (P5.1): the previous pin asserted the dict-shaped
    seam — the very contract P5 replaces; strength preserved (the refusal
    widens to cover the old shape, the passthrough pin moves to the
    legacy pinecone_retriever path it always described)."""
    from app.rag import vectorstore as vs

    with pytest.raises(ValueError, match="AccessContext"):
        vs.get_retriever(None)
    with pytest.raises(ValueError, match="AccessContext"):
        vs.get_retriever({})
    with pytest.raises(ValueError, match="AccessContext"):
        vs.get_retriever({"read_access": {"$in": ["org"]}})

    captured = {}

    class _FakeStore:
        def as_retriever(self, search_kwargs):
            captured["kwargs"] = search_kwargs
            return "retriever"

    monkeypatch.setattr(vs, "get_vectorstore", lambda: _FakeStore())
    retriever = vs.pinecone_retriever({"read_access": {"$in": ["org"]}})
    assert retriever == "retriever"
    assert captured["kwargs"]["filter"] == {"read_access": {"$in": ["org"]}}


# --- chunk ids + metadata scheme (item 16, §A7) ---------------------------------


class _FakeIndex:
    def __init__(self):
        self.delete_filters = []

    def delete(self, filter, namespace):
        self.delete_filters.append((filter, namespace))


class _FakeStore:
    def __init__(self):
        self.index = _FakeIndex()
        self.added = []

    def add_documents(self, chunks, ids):
        self.added.append((list(chunks), list(ids)))
        return ids


def test_chunk_ids_are_doc_scoped():
    from app.rag.vectorstore import _chunk_id

    class C:
        def __init__(self, content, start="0"):
            self.page_content = content
            self.metadata = {"start_index": start}

    a = _chunk_id("doc-1", C("identical text"))
    b = _chunk_id("doc-2", C("identical text"))
    assert a != b  # same filename/text in two docs can never collide (M2)
    assert a == _chunk_id("doc-1", C("identical text"))  # deterministic upsert


def test_add_documents_attaches_acl_metadata_and_replaces_by_doc_id():
    """P5 (declared): the chunk-id/metadata pins follow their subject into
    the LEGACY Pinecone body (_pinecone_add_documents) — the module-level
    add_documents is the dispatcher now (the seam pins live in
    tests/test_retrieval_seam.py)."""
    from app.rag import vectorstore as vs

    store = _FakeStore()
    monkey_ws = patch.object(vs, "get_vectorstore", return_value=store)
    with monkey_ws:
        class C:
            def __init__(self, content):
                self.page_content = content
                self.metadata = {"start_index": "0", "source": "whatever"}

        vs._pinecone_add_documents(
            [C("chunk one"), C("chunk two")],
            doc_id="11111111-1111-4111-8111-111111111111",
            scope="private", owner_id="22222222-2222-4222-8222-222222222222",
            source_name="roadmap.md",
        )
        vs._pinecone_add_documents(
            [C("org chunk")],
            doc_id="33333333-3333-4333-8333-333333333333",
            scope="org", owner_id=None, source_name="policy.pdf",
        )

    # replace semantics target the doc_id, never a source string (M2)
    assert store.index.delete_filters[0][0] == {"doc_id": {"$eq": "11111111-1111-4111-8111-111111111111"}}
    assert store.index.delete_filters[1][0] == {"doc_id": {"$eq": "33333333-3333-4333-8333-333333333333"}}
    private_chunks, private_ids = store.added[0]
    for c in private_chunks:
        assert c.metadata["doc_id"] == "11111111-1111-4111-8111-111111111111"
        # CONTRACT CHANGE (G1.2, DECISION #9): strictly prefixed private token
        assert c.metadata["read_access"] == ["user:22222222-2222-4222-8222-222222222222"]
        assert c.metadata["source"] == "roadmap.md"
    org_chunks, org_ids = store.added[1]
    assert org_chunks[0].metadata["read_access"] == ["org"]
    # Pinecone metadata cannot hold null (live-found 2026-11-05): org docs
    # OMIT owner_id entirely — D16 ownerlessness lives in the Postgres CHECK.
    assert "owner_id" not in org_chunks[0].metadata
    # ids derive from doc_id + start + content
    expected = hashlib.sha256(
        "11111111-1111-4111-8111-111111111111\x000\x00chunk one".encode()
    ).hexdigest()
    assert private_ids[0] == expected


def test_first_ingest_into_empty_namespace_survives_pinecone_404(monkeypatch):
    """Found live (2026-11-05): Pinecone 404s a delete-by-filter against a
    namespace with no vectors, which crashed the FIRST document ingest into
    a fresh namespace. The replace delete must treat that as a no-op."""
    from app.rag import vectorstore as vs
    from pinecone.exceptions import NotFoundException

    class _EmptyIndex:
        def __init__(self):
            self.delete_calls = 0

        def delete(self, filter, namespace):
            self.delete_calls += 1
            raise NotFoundException("Namespace not found")

    class _EmptyStore:
        def __init__(self):
            self.index = _EmptyIndex()
            self.added = []

        def add_documents(self, chunks, ids):
            self.added.append((list(chunks), list(ids)))
            return ids

    store = _EmptyStore()
    with patch.object(vs, "get_vectorstore", return_value=store):
        class C:
            def __init__(self, content):
                self.page_content = content
                self.metadata = {"start_index": "0"}

        ids = vs._pinecone_add_documents(
            [C("first chunk ever")],
            doc_id="44444444-4444-4444-8444-444444444444",
            scope="org", owner_id=None, source_name="first.txt",
        )
    assert store.index.delete_calls == 1  # the replace delete ran, 404 swallowed
    assert len(ids) == 1 and store.added[0][1] == ids  # the chunks STILL got added


def test_fake_acl_store_semantics_org_vs_private():
    """§A11.5 semantics with a fake store: the $in filter decides per-vector
    via read_access membership — A never receives B's private chunk.
    CONTRACT CHANGE (G1.2, DECISION #9): strictly prefixed user: tokens."""
    A, B = "01900000-0000-7000-8000-00000000000a", "01900000-0000-7000-8000-00000000000b"
    vectors = {
        "org-1": ["org"],
        "a-private": [f"user:{A}"],
        "b-private": [f"user:{B}"],
    }

    def query(filter):
        allowed = set(filter["read_access"]["$in"])
        return sorted(k for k, access in vectors.items() if allowed & set(access))

    class _NoMemberships:
        def scalars(self):
            return self

        def all(self):
            return []

    class _DB:
        def execute(self, *a, **kw):
            return _NoMemberships()

    resolver = DbAccessResolver(_DB())
    assert query({"read_access": {"$in": resolver.audiences_for(
        type("U", (), {"id": A})())}}) == [
        "a-private", "org-1"
    ]
    assert query(ORG_ONLY_FILTER) == ["org-1"]


# --- legacy ingest through the documents flow (item 15 + D8) ---------------------


POLICY_CONTENT = "VPN reset steps:\n1. portal\n"


def _ingest(client, tmp_path, name="policy.txt", content=POLICY_CONTENT):
    p = tmp_path / name
    p.write_text(content)
    with p.open("rb") as fh:
        return client.post(
            "/api/ingest",
            files={"file": (name, fh, "text/plain")},
            headers={"X-Admin-Key": "test-admin-key"},
        )


def test_legacy_ingest_creates_org_document(client, db_session, monkeypatch, tmp_path):
    # P7.3: the flow writes as the designated ACTIVE ADMIN — one must exist
    from app.models.user import User

    db_session.add(User(username="legacy-flow-admin", password_hash="x",
                        role="admin", is_active=True))
    db_session.commit()
    monkeypatch.setattr(legacy_routes.settings, "admin_api_key", "test-admin-key")
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(legacy_routes.settings, "upload_dir", str(uploads))

    class C:
        def __init__(self, content):
            self.page_content = content
            self.metadata = {"start_index": "0"}

    store = _FakeStore()
    with patch.object(legacy_routes, "add_documents", return_value=["id1"]):
        with patch.object(legacy_routes, "chunk_documents", return_value=[C("c1"), C("c2")]):
            with patch.object(legacy_routes, "load_file", return_value=[object()]):
                r = _ingest(client, tmp_path)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["file"] == "policy.txt" and body["chunks"] == 2

    doc = db_session.execute(
        select(Document).where(Document.id == body["document_id"])
    ).scalar_one()
    assert doc.scope == "org" and doc.owner_id is None  # D16: ownerless
    assert doc.status == "indexed" and doc.chunk_count == 2
    assert Path(doc.storage_path).parent == uploads / str(doc.id)  # uploads/<doc_id>/
    assert doc.checksum == hashlib.sha256(POLICY_CONTENT.encode("utf-8")).hexdigest()
    ev = db_session.execute(
        select(AuditEvent).where(AuditEvent.event_type == "document_uploaded")
    ).scalar_one()
    assert ev.outcome == "ok" and ev.details["scope"] == "org"


def test_legacy_ingest_writes_as_a_designated_active_admin(client, db_session, monkeypatch, tmp_path):
    """P7 (DECLARED rewrite of test_legacy_ingest_names_no_actor_org_only —
    Farhad's decision (a) on the P5/P6 ledger): on the pgvector default an
    ORG_ONLY chunk write is RLS-denied, and the legacy /api/ingest route
    is ADMIN-KEY-gated — so the write carries ONE designated ACTIVE ADMIN
    as the honest actor (org write branch: active admin). Fails closed
    with 503 when no active admin exists (next test)."""
    from app.services.access import AccessContext

    from app.models.user import User
    from sqlalchemy import select as sa_select

    admin = User(username="legacy-ingest-admin", password_hash="x",
                 role="admin", is_active=True)
    db_session.add(admin)
    db_session.commit()

    monkeypatch.setattr(legacy_routes.settings, "admin_api_key", "test-admin-key")
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(legacy_routes.settings, "upload_dir", str(uploads))
    captured = {}

    class C:
        def __init__(self, content="c"):
            self.page_content = content
            self.metadata = {"start_index": "0"}

    def fake_add(chunks, **kwargs):
        captured.update(kwargs)
        return ["id1"]

    monkeypatch.setattr(legacy_routes, "load_file", lambda p: [C()])
    monkeypatch.setattr(legacy_routes, "chunk_documents", lambda loaded: [C()])
    monkeypatch.setattr(legacy_routes, "add_documents", fake_add)
    r = _ingest(client, tmp_path)
    assert r.status_code == 200, r.text
    assert captured["context"] == AccessContext(admin.id), (
        "the legacy ingest must write as the designated ACTIVE ADMIN "
        "(RLS org branch) — never ORG_ONLY (denied) and never an admin "
        "that does not exist")
    # the designated admin is an ACTIVE ADMIN in the DB
    assert db_session.execute(
        sa_select(User.id).where(User.id == admin.id,
                                 User.role == "admin", User.is_active.is_(True))
    ).scalar_one() is not None


def test_legacy_ingest_fails_closed_without_an_active_admin(client, db_session, monkeypatch, tmp_path):
    """DECISION (a)'s fail-closed half: with NO active admin, the legacy
    ingest answers 503 BEFORE creating a document row or a file — there is
    never an actorless write and no orphaned half-ingest."""
    monkeypatch.setattr(legacy_routes.settings, "admin_api_key", "test-admin-key")
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(legacy_routes.settings, "upload_dir", str(uploads))
    # no users at all (the truncate-per-test fixture starts empty)
    r = _ingest(client, tmp_path)
    assert r.status_code == 503, r.text
    assert db_session.execute(select(Document)).scalars().all() == []
    assert not any(p.is_file() for p in uploads.rglob("*")) if uploads.exists() else True


def test_legacy_ingest_rejects_oversize_early_and_mid_stream(client, db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(legacy_routes.settings, "admin_api_key", "test-admin-key")
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(legacy_routes.settings, "upload_dir", str(uploads))
    monkeypatch.setattr(legacy_routes.settings, "max_upload_mb", 1)

    big = tmp_path / "big.txt"
    big.write_bytes(b"x" * (1024 * 1024 + 1))
    with big.open("rb") as fh:
        r = client.post(
            "/api/ingest",
            files={"file": ("big.txt", fh, "text/plain")},
            headers={"X-Admin-Key": "test-admin-key"},
        )
    assert r.status_code == 413
    # no document row, no leftover partial FILE (the per-document directory
    # itself is never deleted — working-tree safety rule)
    assert db_session.execute(select(Document)).scalars().all() == []
    assert not any(p.is_file() for p in uploads.rglob("*")) if uploads.exists() else True


# --- deletion consistency (§A9.1, REWRITTEN at the P7 collapse, design §8.4) ------


def test_delete_document_removes_row_and_files(db_session, tmp_path, monkeypatch):
    """ONE transaction: the row + audit go, the stored file is removed
    under the F1 rules. (DECLARED rewrite of
    test_complete_delete_removes_row_and_files: the TX1 'deleting' step
    and the vectors-first ordering are REMOVED at P7, not weakened —
    their subject, the two-system dance, no longer exists.)"""
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path / "uploads"))
    doc = docs_service.create_document(
        db_session, scope="org", owner_id=None, display_name="gone.txt",
        storage_path=str(tmp_path / "uploads" / "doc-1" / "gone.txt"),
        checksum="c" * 64, size_bytes=10, mime_suffix=".txt",
    )
    db_session.commit()
    doc_dir = tmp_path / "uploads" / "doc-1"
    doc_dir.mkdir(parents=True)
    (doc_dir / "gone.txt").write_text("content")

    docs_service.delete_document(db_session, doc)
    db_session.commit()
    assert docs_service.get_document(db_session, doc.id) is None
    # working-tree safety rule: only the single FILE is deleted (its path
    # resolved inside upload_dir) — never the DB-derived directory itself
    assert not (doc_dir / "gone.txt").exists()
    assert doc_dir.exists()  # the directory stays; pruning is an operator action
    ev = db_session.execute(
        select(AuditEvent).where(AuditEvent.event_type == "document_deleted")
    ).scalar_one()
    assert ev.outcome == "ok"


def test_delete_document_refuses_paths_outside_upload_dir(db_session, tmp_path, monkeypatch, caplog):
    """Defense-in-depth (2026-11-05 incident): a malformed storage_path whose
    parent is NOT the configured uploads/<doc_id>/ tree must never be
    rmtree'd — the row still goes, the foreign directory stays."""
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path / "uploads"))
    foreign = tmp_path / "elsewhere" / "doc-x"
    foreign.mkdir(parents=True)
    (foreign / "f.txt").write_text("keep me")
    doc = docs_service.create_document(
        db_session, scope="org", owner_id=None, display_name="f.txt",
        storage_path=str(foreign / "f.txt"),
        checksum="d" * 64, size_bytes=6, mime_suffix=".txt",
    )
    db_session.commit()

    docs_service.delete_document(db_session, doc)
    db_session.commit()
    assert docs_service.get_document(db_session, doc.id) is None  # row gone
    assert (foreign / "f.txt").exists()  # foreign file untouched
    assert "refusing to unlink" in caplog.text


def test_sweep_vectors_before_rows_and_survives_outage_placeholder_removed():
    """REMOVED at the P7 §A9.1 collapse (declared): the two-system ordering
    and sweep-restartability this test pinned (begin_delete → external
    vector delete → retry_stuck_deletes) are REMOVED BY DESIGN (§8.4,
    Farhad's P7 decision) — the failure mode they tolerated (an external
    system outage mid-delete) ceases to exist when deletion is one
    transaction and the chunks cascade. The CASCADE proofs live in
    tests/test_a91_cascade.py. Kept as a named placeholder so the
    removal is explicit in the suite, never silent."""
