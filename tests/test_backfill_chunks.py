"""P6.1: the chunks backfill job (docs/tasks/pgvector-p6.md; design §8.1,
§5.3, DECISIONS #2/#5).

The job re-embeds INDEXED documents from their STORED FILES through the
SAME pipeline (ingestion.load_file + chunk_documents) into
document_chunks — NEVER from Pinecone (DECISION #5). Writes go through
the OWNER role the caller hands in (the CLI resolves
ALEMBIC_DATABASE_URL): ENABLE-without-FORCE lets the owner bypass RLS
exactly as §5.3 designed for backfill/re-embed jobs, and the fail-closed
control proves the same write as rag_app (no actor) is DENIED — the
owner path is required, not theater.

RED before app/services/backfill.py exists (recorded in
docs/evidence/pgvector-p6-evidence.md).

Corpus-reality tie-in (docs/tasks/pgvector-p6.md P6.0): the dev DB's
dead rows (notes.txt status=failed; bad%00name.txt missing file) are the
shapes tests 3 pins — skipped without error, never touched.
"""
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.conftest import ALEMBIC_URL

PASSWORD = "a valid longer passphrase"


def _hash_embedder():
    from tests.test_vectorstore_contract import _HashEmbedder

    return _HashEmbedder()


@pytest.fixture()
def owner_session():
    """The role the CLI hands the service: rag_owner (ALEMBIC_DATABASE_URL)
    — owns document_chunks, bypasses RLS (ENABLE without FORCE, §5.3)."""
    from sqlalchemy.orm import Session

    from app.core.db import get_engine

    connection = get_engine(ALEMBIC_URL).connect()
    session = Session(bind=connection, expire_on_commit=False)
    yield session
    session.rollback()
    session.close()
    connection.close()


def _seed_doc(admin_session, tmp_path, *, name="bf-note.txt",
              body="backfill corpus body: reset the VPN tunnel first.",
              status="indexed", storage_path=None):
    """A documents row + a real file under tmp_path (never settings
    defaults). Returns (id, path)."""
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    sp = str(p) if storage_path is None else storage_path
    doc_id = admin_session.execute(
        text(
            "INSERT INTO documents (scope, display_name, storage_path,"
            " checksum, size_bytes, status)"
            " VALUES ('org', :n, :sp, :c, 10, :st) RETURNING id"
        ),
        {"n": name, "sp": sp, "c": uuid4().hex, "st": status},
    ).scalar_one()
    admin_session.commit()
    return doc_id, p


def _chunks_of(admin_session, doc_id):
    return admin_session.execute(
        text(
            "SELECT chunk_index, content, page, embedding_model,"
            " embedding_version FROM document_chunks"
            " WHERE document_id = :d ORDER BY chunk_index"
        ),
        {"d": doc_id},
    ).all()


def test_backfill_service_and_cli_command_exist():
    from click.testing import CliRunner

    from app.cli import cli

    from app.services.backfill import backfill_all  # noqa: F401 — import IS the pin

    res = CliRunner().invoke(cli, ["backfill-chunks", "--help"])
    assert res.exit_code == 0, res.output
    assert "--dry-run" in res.output


def test_backfills_indexed_docs_through_the_same_pipeline(
        admin_session, owner_session, tmp_path):
    """Indexed + stored file → parsed by load_file, chunked by
    chunk_documents, embedded, and written with the store's stamps
    (embedding_model/embedding_version/page) — count EQUAL to running the
    same pipeline in the test."""
    from app.core.config import get_settings
    from app.services.backfill import backfill_all
    from app.services.ingestion import chunk_documents, load_file

    doc_id, path = _seed_doc(admin_session, tmp_path)
    expected = chunk_documents(load_file(path))
    assert len(expected) >= 1

    result = backfill_all(owner_session, embedder=_hash_embedder())
    assert (doc_id, len(expected)) in result["backfilled"]
    assert owner_session.commit() is None

    rows = _chunks_of(admin_session, doc_id)
    assert [r[1] for r in rows] == [c.page_content for c in expected]
    assert all(r[3] == get_settings().embedding_model for r in rows)
    assert all(r[4] == 1 for r in rows)  # embedding_version default


def test_skips_failed_and_missing_file_rows_without_error(
        admin_session, owner_session, tmp_path):
    """The dev-DB dead-row dispositions (notes.txt failed,
    bad%00name.txt missing file): skipped with reasons, never raised,
    never written."""
    from app.services.backfill import backfill_all

    dead_failed, _ = _seed_doc(admin_session, tmp_path, name="bf-failed.txt",
                               status="failed")
    dead_missing, _ = _seed_doc(admin_session, tmp_path, name="bf-orphan.txt",
                                storage_path="Z:/nowhere/never.txt")
    good, _ = _seed_doc(admin_session, tmp_path, name="bf-good.txt")

    result = backfill_all(owner_session, embedder=_hash_embedder())
    owner_session.commit()

    backfilled = {str(k): v for k, v in result["backfilled"]}
    assert backfilled[str(good)] >= 1
    skipped = {str(k): v for k, v in result["skipped"]}
    assert skipped[str(dead_failed)] == "status:failed"
    assert skipped[str(dead_missing)] == "file_missing"
    assert _chunks_of(admin_session, dead_failed) == []
    assert _chunks_of(admin_session, dead_missing) == []


def test_idempotent_rerun_produces_identical_rows(
        admin_session, owner_session, tmp_path):
    from app.services.backfill import backfill_all

    doc_id, _ = _seed_doc(admin_session, tmp_path, name="bf-idem.txt")
    backfill_all(owner_session, embedder=_hash_embedder())
    owner_session.commit()
    first = _chunks_of(admin_session, doc_id)

    result = backfill_all(owner_session, embedder=_hash_embedder())
    owner_session.commit()
    second = _chunks_of(admin_session, doc_id)

    assert first == second, "a re-run must replace, never duplicate"
    assert (doc_id, len(first)) in result["backfilled"]


def test_dry_run_writes_nothing(admin_session, owner_session, tmp_path):
    from app.services.backfill import backfill_all

    doc_id, _ = _seed_doc(admin_session, tmp_path, name="bf-dry.txt")

    result = backfill_all(owner_session, embedder=_hash_embedder(), dry_run=True)

    backfilled = {str(k): v for k, v in result["backfilled"]}
    assert backfilled[str(doc_id)] >= 1
    owner_session.rollback()
    assert _chunks_of(admin_session, doc_id) == []
    audits = admin_session.execute(
        text("SELECT count(*) FROM audit_events WHERE"
             " event_type = 'chunks_backfilled'")).scalar_one()
    assert audits == 0


def test_rls_fail_closed_control_app_role_write_is_denied(
        admin_session, db_session, tmp_path):
    """WHY the owner path: the identical write as rag_app with no actor is
    REFUSED by the P4b write policy (nothing is writable without an
    actor). The backfill MUST run through the owner credential (§5.3) —
    this control is the reason, pinned so nobody 'simplifies' it later."""
    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.services.backfill import backfill_all

    doc_id, path = _seed_doc(admin_session, tmp_path, name="bf-rls.txt")
    assert _chunks_of(admin_session, doc_id) == []

    app_session = Session(bind=db_session.get_bind(), expire_on_commit=False)
    try:
        with pytest.raises(Exception, match="row-level security"):
            backfill_all(app_session, embedder=_hash_embedder())
        app_session.rollback()
    finally:
        app_session.close()
    assert _chunks_of(admin_session, doc_id) == []


def test_audit_events_are_content_free(admin_session, owner_session, tmp_path):
    from sqlalchemy import select

    from app.models.audit_event import AuditEvent
    from app.services.backfill import backfill_all

    doc_id, path = _seed_doc(admin_session, tmp_path, name="bf-audit.txt")
    backfill_all(owner_session, embedder=_hash_embedder())
    owner_session.commit()

    ev = admin_session.execute(
        select(AuditEvent).where(AuditEvent.event_type == "chunks_backfilled")
    ).scalar_one()
    assert ev.actor_user_id is None  # CLI actor
    assert ev.object_id is not None
    assert "backfill corpus body" not in str(ev.details)  # no chunk content
    assert "chunks" in ev.details


def test_cli_run_uses_the_owner_url(admin_session, tmp_path, monkeypatch):
    """Wiring pin: the CLI resolves the writer from ALEMBIC_DATABASE_URL
    (rag_owner in the compose test env). If it wrongly used the app-role
    DATABASE_URL, the RLS control above would fire and the command would
    exit non-zero. The lazy real embedder is patched (hermetic suite has
    no key) — the service resolves it through app.rag.vectorstore at
    call time."""
    import app.rag.vectorstore as vs
    from click.testing import CliRunner

    from app.cli import cli

    monkeypatch.setattr(vs, "get_embeddings", _hash_embedder)
    doc_id, _ = _seed_doc(admin_session, tmp_path, name="bf-cli.txt")
    result = CliRunner().invoke(cli, ["backfill-chunks"])
    assert result.exit_code == 0, result.output
    assert str(doc_id) in result.output
    assert _chunks_of(admin_session, doc_id), "the CLI must have written chunks"


def test_cli_dry_run_prints_plan_writes_nothing(admin_session, tmp_path, monkeypatch):
    import app.rag.vectorstore as vs
    from click.testing import CliRunner

    from app.cli import cli

    monkeypatch.setattr(vs, "get_embeddings", _hash_embedder)
    doc_id, _ = _seed_doc(admin_session, tmp_path, name="bf-clidry.txt")
    result = CliRunner().invoke(cli, ["backfill-chunks", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert str(doc_id) in result.output
    assert _chunks_of(admin_session, doc_id) == []
