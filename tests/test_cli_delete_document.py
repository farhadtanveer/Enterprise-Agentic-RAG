"""H10 (docs/tasks/g2.md): the operator CLI ``delete-document <id>``.

Contract, REWRITTEN at the P7 §A9.1 collapse (design §8.4; DECLARED — the
subject the old pins tested, the two-system vectors-first dance, is
REMOVED by Farhad's approved P7 decision, not weakened):
- the row + audit go in ONE transaction, chunks cascade (0006 FK),
  the stored file is removed under the F1 rules;
- IDEMPOTENT: an unknown/already-deleted id is a successful no-op;
- AUDITED: document_deleted with actor NULL (CLI actor).

Files: every path in these tests lives under a per-test ``tmp_path``
upload_dir (never settings defaults) — the working-tree safety rule.
"""
import pytest
from click.testing import CliRunner
from pathlib import Path

from sqlalchemy import select, text

from app.cli import cli
from app.models.document import Document
from app.services import documents as docs_service


def _row_count(db, doc_id) -> int:
    """Fresh query — the caller's identity map may still hold the deleted
    instance (expire+get would raise ObjectDeletedError)."""
    return len(
        db.execute(select(Document).where(Document.id == doc_id)).scalars().all()
    )


def _chunk_count(db, doc_id) -> int:
    return db.execute(
        text("SELECT count(*) FROM document_chunks WHERE document_id = :d"),
        {"d": doc_id},
    ).scalar_one()


@pytest.fixture()
def cli_env(joined_session_factory, admin_session, monkeypatch, tmp_path):
    """CLI session factory + a tmp_path upload_dir. (The old vector-delete
    spy is GONE with the machinery — the absence pin lives in
    tests/test_a91_cascade.py.)"""
    from app.core.config import get_settings

    monkeypatch.setattr("app.cli._session", joined_session_factory)
    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    return {"tmp_path": tmp_path, "factory": joined_session_factory}


def _make_doc(db, upload_dir: Path, admin_session=None, *,
              scope="org", owner_id=None, with_chunks=False) -> Document:
    doc = docs_service.create_document(
        db, scope=scope, owner_id=owner_id, display_name="h10-note.txt",
        storage_path="", checksum="deadbeef", size_bytes=10, mime_suffix=".txt",
    )
    dest_dir = upload_dir / str(doc.id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    stored = dest_dir / f"{doc.id}.txt"
    stored.write_text("h10 note", encoding="utf-8")
    doc.storage_path = str(stored)
    db.commit()
    if with_chunks:  # privileged seed (RLS-free) — the chunks the CASCADE must remove
        from tests.test_vectorstore_contract import _vector_literal

        for i in range(2):
            admin_session.execute(
                text("INSERT INTO document_chunks"
                     " (document_id, chunk_index, content, embedding, embedding_model)"
                     " VALUES (:d, :i, 'h10 chunk', CAST(:v AS vector), 'm')"),
                {"d": doc.id, "i": i, "v": _vector_literal(f"h10 {i}")},
            )
        admin_session.commit()
    return doc


def run_cli(document_id: str):
    return CliRunner().invoke(cli, ["delete-document", document_id])


def test_delete_document_removes_row_chunks_and_file(cli_env, db_session, admin_session):
    doc = _make_doc(db_session, cli_env["tmp_path"], admin_session, with_chunks=True)
    doc_id = str(doc.id)
    assert _chunk_count(db_session, doc_id) == 2

    result = run_cli(doc_id)
    assert result.exit_code == 0, result.output
    assert "Deleted" in result.output

    db_session.expire_all()  # doc.id is now unusable — use the captured doc_id
    assert _row_count(db_session, doc_id) == 0  # row gone (fresh read)
    assert _chunk_count(db_session, doc_id) == 0  # chunks cascaded with the row
    assert not (cli_env["tmp_path"] / doc_id / f"{doc_id}.txt").exists()  # file gone


def test_delete_document_is_idempotent(cli_env, db_session):
    doc = _make_doc(db_session, cli_env["tmp_path"])
    first = run_cli(str(doc.id))
    assert first.exit_code == 0, first.output

    second = run_cli(str(doc.id))  # unknown NOW — still exit 0, "nothing to do"
    assert second.exit_code == 0, second.output
    assert "nothing to do" in second.output


def test_delete_document_unknown_id_is_a_clean_noop(cli_env):
    result = run_cli("00000000-0000-0000-0000-000000000000")
    assert result.exit_code == 0
    assert "nothing to do" in result.output


def test_delete_document_rejects_non_uuid_input(cli_env):
    result = run_cli("not-a-uuid")
    assert result.exit_code != 0
    assert "Not a document id" in result.output


def test_delete_document_writes_document_deleted_audit(cli_env, db_session):
    from sqlalchemy import select
    from app.models.audit_event import AuditEvent

    doc = _make_doc(db_session, cli_env["tmp_path"])
    result = run_cli(str(doc.id))
    assert result.exit_code == 0, result.output

    events = list(
        db_session.execute(
            select(AuditEvent).where(AuditEvent.event_type == "document_deleted")
        ).scalars().all()
    )
    assert len(events) == 1
    ev = events[0]
    assert str(ev.object_id) == str(doc.id)
    assert ev.actor_user_id is None  # CLI actor
    assert ev.outcome == "ok"
    assert ev.details.get("scope") == "org"
    # no filenames, no content in the audit details
    assert "h10-note" not in str(ev.details)
