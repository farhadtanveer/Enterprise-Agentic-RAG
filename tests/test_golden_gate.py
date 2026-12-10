"""P6.3: the golden-gate seeder + runner, offline (docs/tasks/pgvector-p6.md
P6.3; design §8.2 step 6, DECISION #10).

Two committed scripts make the gate runnable:

- scripts/eval/pgvector_golden/seed.py — writes the manifest world
  (golden-team group, golden-member editor, 12 synthetic org docs, 2 group
  docs, the 2 sample-KB docs BY REFERENCE to their uploads/ files) into
  whatever database it is handed. It MUST refuse the dev `rag` database
  outright (DECISION 1: dev stays clean — no corpus rows, no eval data).
- scripts/eval/run_golden_gate.py — loads questions.json, resolves each
  expected display name to a seeded doc id, searches through
  PgVectorStore under the question's context (org → ORG_ONLY, group → the
  golden member), and passes ONLY if every expected document lands in the
  top-k (DECISION #10: 100%). A deliberately seeded MISS must produce
  rank=null + gate FAIL — that is the gate's own red-run (§11.4 M-V10:
  a gate that cannot fail is not a gate).

The runner's LOGIC is tested against a fake store (deterministic); the
STORE WIRING is tested against real pgvector + the hash embedder the same
way the contract suite does it — audience SETS, never semantic order,
with ≤ top_k visible documents per context so "expected in top-k" is
deterministic under any ranking. ZERO Pinecone, ZERO LLM, ZERO real
embeddings (hash embedder only).

RED before both scripts exist (recorded in
docs/evidence/pgvector-p6-evidence.md).
"""
import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text as sa_text

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "pgvector_golden"
RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "run_golden_gate.py"
WRAPPER = Path(__file__).resolve().parents[1] / "scripts" / "verify" / "pgvector-golden.sh"


def _load_module(name: str, path: Path):
    """Exec a committed eval script as a module (script-mode layout: the
    file is not under a package; the script itself bootstraps sys.path so
    its `import app…` resolves from the repo root)."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"{path}: not loadable"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _seed():
    return _load_module("golden_seed", GOLDEN_DIR / "seed.py")


def _gate():
    return _load_module("golden_gate", RUNNER)


# --- existence pins (RED: the files are absent) -------------------------------


def test_seed_module_exists():
    _seed()


def test_gate_runner_module_exists():
    _gate()


def test_wrapper_script_pins_the_structural_guards():
    """DECISION 1/2 live in the wrapper: an isolated scratch database
    (rag_verify_golden — created AND dropped by the wrapper) and a BLANKED
    PINECONE_API_KEY so an accidental Pinecone touch raises loudly. The
    committed corpus test references this script by name; its guards are
    pinned here so they cannot silently regress."""
    body = WRAPPER.read_text(encoding="utf-8")
    assert "rag_verify_golden" in body, "wrapper must name the scratch database"
    assert "PINECONE_API_KEY" in body, "wrapper must blank the Pinecone key (DECISION 2)"
    assert "dropdb" in body, "the scratch DB must be dropped again (DECISION 1)"


# --- the seeder ----------------------------------------------------------------


def test_seed_refuses_the_dev_rag_database(db_session, monkeypatch):
    """DECISION 1: the dev `rag` database stays clean — the seeder refuses
    it outright instead of trusting every caller to check."""
    mod = _seed()
    real_probe = mod.current_database

    def fake_probe(db):  # the suite's DB is rag_test; pretend it says 'rag'
        return "rag"

    def real_via_db(db):
        from sqlalchemy import text

        return db.execute(text("SELECT current_database()")).scalar_one()

    monkeypatch.setattr(mod, "current_database", fake_probe)
    with pytest.raises(SystemExit, match="REFUSING"):
        mod.assert_target_ok(db_session)
    monkeypatch.setattr(mod, "current_database", real_via_db)
    mod.assert_target_ok(db_session)  # rag_test (this suite's DB) is fine
    assert real_probe(db_session) == "rag_test"  # the real probe agrees


def test_seed_corpus_writes_the_manifest_world(db_session):
    mod = _seed()
    mod.assert_target_ok(db_session)
    world = mod.seed_corpus(db_session)

    manifest = json.loads((GOLDEN_DIR / "manifest.json").read_text(encoding="utf-8"))
    corpus_names = sorted(p.name for p in (GOLDEN_DIR / "corpus").iterdir()
                          if p.suffix in (".md", ".txt"))
    sample_names = [d["display_name"] for d in manifest["sample_docs"]]
    group_docs = set(manifest["group_docs"])

    assert sorted(world["doc_ids"]) == sorted(corpus_names + sample_names)
    for name, doc_id in world["doc_ids"].items():
        scope, owner_id, _gid, status, storage_path = db_session.execute(
            sa_text(
                "SELECT scope, owner_id, group_id, status, storage_path"
                " FROM documents WHERE id = :i"), {"i": doc_id},
        ).one()
        assert scope == ("group" if name in group_docs else "org"), name
        assert owner_id is None, f"{name}: org/group docs are OWNERLESS (D16)"
        assert status == "indexed", f"{name}: the gate world must be indexed"
        if name in corpus_names:
            assert Path(storage_path).is_file(), \
                f"{name}: corpus storage_path must exist: {storage_path}"
        else:  # sample docs by REFERENCE — the manifest string verbatim
            assert storage_path == next(
                d["storage_path"] for d in manifest["sample_docs"]
                if d["display_name"] == name)
        if name in group_docs:
            assert _gid == world["group_id"], f"{name}: must belong to golden-team"
    # the group + member exist; the membership makes the member an editor
    # (the P4b write policy's group-chunk actor)
    assert db_session.execute(sa_text(
        "SELECT count(*) FROM groups WHERE name = :n AND is_active"),
        {"n": manifest["group"]}).scalar_one() == 1
    assert db_session.execute(sa_text(
        "SELECT m.role FROM group_memberships m"
        " JOIN users u ON u.id = m.user_id JOIN groups g ON g.id = m.group_id"
        " WHERE u.username = :u AND g.name = :g"),
        {"u": manifest["member"], "g": manifest["group"]}).scalar_one() == "editor"


def test_seed_corpus_is_idempotent(db_session):
    mod = _seed()
    first = mod.seed_corpus(db_session)
    second = mod.seed_corpus(db_session)
    assert sorted(first["doc_ids"]) == sorted(second["doc_ids"])
    assert db_session.execute(sa_text(
        "SELECT count(*) FROM documents")).scalar_one() == len(first["doc_ids"])
    assert db_session.execute(sa_text("SELECT count(*) FROM groups")).scalar_one() == 1
    assert db_session.execute(sa_text("SELECT count(*) FROM users")).scalar_one() == 1


# --- the gate runner -----------------------------------------------------------


class _FakeStore:
    """search() returns what the test scripted; records every call so the
    tests can pin the CONTEXT and the k the runner actually uses."""

    def __init__(self, results_per_query):
        self.results_per_query = results_per_query
        self.calls = []

    def search(self, query_text, *, context=None, k=None):
        self.calls.append({"q": query_text, "context": context, "k": k})
        return self.results_per_query[query_text]


def _doc(doc_id, source):
    from langchain_core.documents import Document

    return Document(page_content="chunk", metadata={"doc_id": str(doc_id), "source": source})


def _q(id_, question, expected, context_type="org"):
    return {"id": id_, "question": question, "expected": expected,
            "language": "en", "dimension": "prose",
            "context": {"type": context_type}}


def test_load_questions_reads_the_committed_set():
    qs = _gate().load_questions()
    assert len(qs) >= 20
    assert all({"id", "question", "expected", "language", "dimension", "context"} <= set(q) for q in qs)


def test_run_gate_all_hits_pass_with_ranked_table():
    mod = _gate()
    org_id, grp_id = uuid4(), uuid4()
    store = _FakeStore({
        "org question": [_doc(org_id, "org.md")],
        "group question": [_doc(org_id, "org.md"), _doc(grp_id, "team.md")],
    })
    result = mod.run_gate(
        [_q("q1", "org question", "org.md"),
         _q("q2", "group question", "team.md", context_type="group")],
        store=store,
        doc_id_for={"org.md": org_id, "team.md": grp_id}.get,
        member_id=uuid4(),
        top_k=4,
    )
    assert result.passed is True
    assert [r.rank for r in result.rows] == [1, 2]
    md = mod.render_markdown(result)
    assert "q1" in md and "q2" in md and "org.md" in md and "team.md" in md
    assert "PASS" in md


def test_deliberate_miss_fails_the_gate():
    """The gate's own red-run (§11.4 M-V10): a question whose expected doc
    never reaches the top-k must yield rank=null and FAIL the gate."""
    mod = _gate()
    store = _FakeStore({"miss question": [_doc(uuid4(), "other.md")]})
    result = mod.run_gate(
        [_q("q1", "miss question", "expected.md")],
        store=store,
        doc_id_for={"expected.md": uuid4()}.get,
        member_id=uuid4(),
        top_k=4,
    )
    assert result.passed is False
    row = result.rows[0]
    assert row.hit is False and row.rank is None
    assert "FAIL" in mod.render_markdown(result)


def test_group_questions_run_under_the_member_context():
    mod = _gate()
    from app.services.access import ORG_ONLY

    member_id = uuid4()
    store = _FakeStore({
        "org q": [_doc(uuid4(), "org.md")],
        "group q": [_doc(uuid4(), "team.md")],
    })
    mod.run_gate(
        [_q("q1", "org q", "org.md"),
         _q("q2", "group q", "team.md", context_type="group")],
        store=store,
        doc_id_for={n: uuid4() for n in ("org.md", "team.md")}.get,
        member_id=member_id,
        top_k=4,
    )
    contexts = {c["q"]: c["context"] for c in store.calls}
    assert contexts["org q"] is ORG_ONLY
    assert contexts["group q"].user == member_id


def test_missing_expected_document_fails_its_row():
    """A manifest/seed drift (expected doc not seeded) is a FAIL with a
    reason — never a crash, never a silent pass."""
    mod = _gate()
    store = _FakeStore({"q": []})
    result = mod.run_gate(
        [_q("q1", "q", "ghost.md")],
        store=store,
        doc_id_for={}.get,  # nothing seeded → resolve returns None
        member_id=uuid4(),
        top_k=4,
    )
    assert result.passed is False
    assert result.rows[0].hit is False and result.rows[0].rank is None
    assert result.rows[0].note  # a reason is recorded


def test_gate_on_real_pgvector_world(db_session, joined_session_factory):
    """The store-wiring leg: real PgVectorStore + hash embedder over the
    SEEDED world (org doc, group doc, sample doc — each one chunk, ≤ top_k
    visible per context so 'expected in top-k' is deterministic). The gate
    hits for the org question under ORG_ONLY and for the group question
    under the member's context; an ORG question expecting a GROUP document
    MISSES — the RLS-visibility rule the manifest validator pins."""
    from app.models.user import User
    from app.rag.vector_backend import PgVectorStore
    from app.services.access import AccessContext

    from tests.test_vectorstore_contract import _HashEmbedder

    seed, gate = _seed(), _gate()
    world = seed.seed_corpus(db_session)
    admin = User(username=f"gate-admin-{uuid4().hex[:8]}", password_hash="x",
                 role="admin", is_active=True)
    db_session.add(admin)
    db_session.commit()

    store = PgVectorStore(session_factory=joined_session_factory,
                          embedder=_HashEmbedder())

    def chunk(doc_name, body, context):
        store.add_chunks(
            [type("C", (), {"page_content": body, "metadata": {}})()],
            doc_id=world["doc_ids"][doc_name],
            scope="group" if doc_name in world["group_doc_names"] else "org",
            owner_id=None, source_name=doc_name,
            group_id=world["group_id"], context=context,
        )

    # each chunk under the actor the P4b write policy expects: group → the
    # ACTIVE group's editor (the golden member); org → an active admin.
    chunk("golden-team-rota.md",
          "team rota: weekend escalations mailbox is rota@pkm.internal",
          AccessContext(user=world["member_id"]))
    chunk("golden-error-codes.md",
          "error code E-202 means the sensor cable is unplugged",
          AccessContext(user=admin.id))
    chunk("company_it_handbook.md",
          "if a company laptop is lost, report it to the helpdesk immediately",
          AccessContext(user=admin.id))

    result = gate.run_gate(
        [_q("g-org", "error code E-202", "golden-error-codes.md"),
         _q("g-grp", "weekend escalations mailbox", "golden-team-rota.md",
            context_type="group"),
         # negative control: an ORG-context question expecting a GROUP doc
         _q("g-bad", "error code E-202", "golden-team-rota.md")],
        store=store,
        doc_id_for=world["doc_ids"].get,
        member_id=world["member_id"],
        top_k=4,
    )
    rows = {r.id: r for r in result.rows}
    assert rows["g-org"].hit is True
    assert rows["g-grp"].hit is True, "the member's context must surface the group doc"
    assert rows["g-bad"].hit is False, "ORG_ONLY must NOT surface a group document"
