"""P7.2: the §A9.1 collapse (docs/tasks/pgvector-p7.md; design §8.4, §10).

The two-system delete dance (TX1 'deleting' → external vector delete →
TX2 row+file) CEASES TO EXIST on the pgvector default: ONE transaction
deletes the documents row and the chunks go by the 0006 FK CASCADE —
which runs as the table owner and bypasses row security, so the P4b
write policy needs NO actor on this path (that is why admin delete-ANY
of GROUP documents works where the old vectors-first step would have
been RLS-denied: the P5/P6 ledger case, proven here). The failure mode
the sweeps existed for — an external-system outage mid-delete — is gone,
so:

- begin_delete / complete_delete / retry_stuck_deletes /
  list_stuck_deletes and the documents-retry-deleting CLI are GONE;
- migration 0009 removes 'deleting' from ck_documents_status (the P7.0
  probe showed 0 such rows; Farhad approved 0009);
- every delete path is proven by an EXACT chunk-count CASCADE probe.

RED against the standing machinery (recorded in
docs/evidence/pgvector-p7-evidence.md). Chunk rows in these tests are
seeded through the PRIVILEGED session (admin_session — the operator-era
row pattern the contract suite uses); the DELETE paths run through the
real routes/service as the app role, under RLS exactly as production.
"""
import pytest
from click.testing import CliRunner
from sqlalchemy import func, select as sa_select, text
from uuid import uuid4

from app.cli import cli
from app.models.document import Document

PASSWORD = "a valid longer passphrase"


# the client fixture is module-local in the API test modules — copy the
# established shape (db override + peer cookie jar) rather than import it
@pytest.fixture()
def client(db_session):
    from fastapi.testclient import TestClient

    from app.core.db import get_db
    from app.main import app as fastapi_app
    from tests.test_auth_api import PEER

    def _override():
        yield db_session

    fastapi_app.dependency_overrides[get_db] = _override
    try:
        yield TestClient(fastapi_app, client=PEER)
    finally:
        fastapi_app.dependency_overrides.clear()


def _chunk_seed(admin_session, doc_id, n=2):
    from tests.test_vectorstore_contract import _vector_literal

    for i in range(n):
        admin_session.execute(
            text(
                "INSERT INTO document_chunks"
                " (document_id, chunk_index, content, embedding, embedding_model)"
                " VALUES (:d, :i, 'seed chunk', CAST(:v AS vector), 'm')"),
            {"d": doc_id, "i": i, "v": _vector_literal(f"cascade seed {i}")},
        )
    admin_session.commit()


def _chunk_count(admin_session, doc_id) -> int:
    """PRIVILEGED exact probe (the P4 lesson: a context-less count under
    RLS sees ONLY org rows — private/group chunks would read 0 even when
    present, making every post-delete assertion vacuous). admin_session
    bypasses row security, so 0 means the rows are truly GONE."""
    return admin_session.execute(
        text("SELECT count(*) FROM document_chunks WHERE document_id = :d"),
        {"d": doc_id},
    ).scalar_one()


def _row_count(db_session, doc_id) -> int:
    return db_session.execute(
        sa_select(func.count()).select_from(Document).where(Document.id == doc_id)
    ).scalar_one()


def _org_doc_with_chunks(db_session, admin_session, *, scope="org",
                         owner_id=None, group_id=None, name="cascade.txt"):
    doc = Document(scope=scope, owner_id=owner_id, group_id=group_id,
                   display_name=name, storage_path="s/c",
                   checksum=uuid4().hex, size_bytes=10, status="indexed")
    db_session.add(doc)
    db_session.commit()
    _chunk_seed(admin_session, doc.id)
    assert _chunk_count(admin_session, doc.id) == 2
    return doc


# --- the machinery is GONE (absence pins) --------------------------------------


def test_the_a91_machinery_symbols_are_gone():
    from app.services import documents as docs_service

    for dead in ("begin_delete", "complete_delete", "retry_stuck_deletes",
                 "list_stuck_deletes"):
        assert not hasattr(docs_service, dead), (
            f"§A9.1 collapse: documents_service.{dead} must be removed "
            "(design §8.4 — the two-system delete machinery dies at P7)")
    assert hasattr(docs_service, "delete_document"), (
        "the ONE-transaction delete_document service must exist")
    assert hasattr(docs_service, "remove_stored_file"), (
        "the F1-hardened single-file removal stays")


def test_the_retry_cli_is_gone():
    result = CliRunner().invoke(cli, ["documents-retry-deleting", "--help"])
    assert result.exit_code != 0, (
        "documents-retry-deleting must be removed (the sweep resumes a "
        "status that no longer exists)")


# --- migration 0009 ------------------------------------------------------------


def test_0009_refuses_the_deleting_status(admin_session):
    """'deleting' left the status vocabulary with the machinery that used
    it (Farhad approved 0009; the P7.0 probe showed 0 such rows). The
    downgrade-restores-0008 probe lives in tests/test_migrations.py
    (the alembic_cfg chain fixture is module-scoped there)."""
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        admin_session.execute(text(
            "INSERT INTO documents (scope, display_name, storage_path,"
            " checksum, size_bytes, status)"
            " VALUES ('org', 'x', 's/x', 'k', 1, 'deleting')"))
        admin_session.commit()
    admin_session.rollback()
    # the surviving vocabulary is untouched
    admin_session.execute(text(
        "INSERT INTO documents (scope, display_name, storage_path,"
        " checksum, size_bytes, status)"
        " VALUES ('org', 'x', 's/x', 'k2', 1, 'pending')"))
    admin_session.commit()


# --- the CASCADE proofs ----------------------------------------------------------


def test_user_delete_route_cascades_the_chunks(
        db_session, admin_session, client):
    from tests.test_documents_api import login, make

    u = make(db_session, "casc-owner")
    doc = _org_doc_with_chunks(db_session, admin_session, scope="private",
                               owner_id=u.id, name="casc-private.txt")
    doc_id = str(doc.id)
    csrf = login(client, "casc-owner")

    r = client.delete(f"/api/documents/{doc_id}", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert _chunk_count(admin_session, doc_id) == 0, "chunks must cascade with the row"
    assert _row_count(db_session, doc.id) == 0


def test_admin_delete_any_org_document_cascades(
        db_session, admin_session, client):
    from tests.test_documents_api import login, make

    make(db_session, "casc-admin", role="admin")
    doc = _org_doc_with_chunks(db_session, admin_session, scope="org")
    doc_id = str(doc.id)
    csrf = login(client, "casc-admin")
    r = client.delete(f"/api/admin/documents/{doc_id}",
                      headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert _chunk_count(admin_session, doc_id) == 0
    assert _row_count(db_session, doc.id) == 0


def test_admin_delete_any_group_document_cascades_the_ledger_case(
        db_session, admin_session, client):
    """THE P5/P6 LEDGER CASE: P4b gave admins NO group branch in the chunk
    write policy, so the old vectors-first delete step was RLS-denied for
    group documents. The CASCADE path has no actor at all — the admin
    route deletes the row and the chunks go with it. On the OLD code this
    test RED-s against a live RLS denial at the vector-delete step."""
    from tests.test_documents_api import login, make

    from app.services.groups import create_group

    make(db_session, "casc-gadmin", role="admin")
    g = create_group(db_session, "casc-g")
    doc = _org_doc_with_chunks(db_session, admin_session, scope="group",
                               group_id=g.id, name="casc-group.txt")
    doc_id = str(doc.id)
    csrf = login(client, "casc-gadmin")
    r = client.delete(f"/api/admin/documents/{doc_id}",
                      headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert _chunk_count(admin_session, doc_id) == 0
    assert _row_count(db_session, doc.id) == 0


def test_user_row_delete_cascades_private_documents_and_chunks(
        db_session, admin_session, client):
    """§A9.1's user-deletion protocol collapses too: the per-document
    vector loop is gone; documents.owner_id CASCADE removes the private
    rows and the chunk FK CASCADE follows. Org documents (ownerless, C2)
    survive."""
    from tests.test_documents_api import login, make

    make(db_session, "casc-killer", role="admin")
    doomed = make(db_session, "casc-doomed")
    priv = _org_doc_with_chunks(db_session, admin_session, scope="private",
                                owner_id=doomed.id, name="casc-doomed.txt")
    org = _org_doc_with_chunks(db_session, admin_session, scope="org",
                               name="casc-survivor.txt")
    # capture ids BEFORE the deletion: after expire_all(), even `.id` on an
    # expired instance whose row the endpoint deleted raises
    # ObjectDeletedError (the identity-map rule the groups C2 test documents)
    priv_id, org_id = priv.id, org.id
    did = str(doomed.id)
    csrf = login(client, "casc-killer")
    r = client.delete(f"/api/admin/users/{did}?confirm=true",
                      headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert _chunk_count(admin_session, priv_id) == 0, "private chunks cascade with the user"
    assert _chunk_count(admin_session, org_id) == 2, "org docs + their chunks survive (C2)"
    assert _row_count(db_session, priv_id) == 0
    assert _row_count(db_session, org_id) == 1


def test_delete_service_removes_row_file_and_audits(
        db_session, admin_session, tmp_path, monkeypatch):
    """The ONE-transaction service: row + audit inside the caller's
    transaction, the stored file removed under the F1 rules (single
    regular file, realpath inside upload_dir, the DB-derived directory
    stays)."""
    from app.core.config import get_settings
    from app.models.audit_event import AuditEvent
    from app.services import documents as docs_service

    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path / "uploads"))
    storage_dir = tmp_path / "uploads" / "svc-doc"
    storage_dir.mkdir(parents=True)
    storage_file = storage_dir / "svc.txt"
    storage_file.write_text("svc content", encoding="utf-8")
    doc = _org_doc_with_chunks(db_session, admin_session, name="svc.txt")
    doc.storage_path = str(storage_file)
    db_session.commit()

    docs_service.delete_document(db_session, doc, actor_user_id=None)
    db_session.commit()

    assert _chunk_count(admin_session, doc.id) == 0
    assert _row_count(db_session, doc.id) == 0
    assert not storage_file.exists()
    assert storage_dir.exists()  # never delete the DB-derived directory
    ev = db_session.execute(
        sa_select(AuditEvent).where(AuditEvent.event_type == "document_deleted")
    ).scalar_one()
    assert ev.actor_user_id is None  # CLI actor
    assert ev.outcome == "ok"
