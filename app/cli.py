"""Operator CLIs (docs/backend-design.md §A5) — run inside the compose network:

    docker compose run --rm app python -m app.cli bootstrap-admin
    docker compose run --rm app python -m app.cli reset-password <username>
    docker compose run --rm app python -m app.cli unlock <username>

Interactive getpass prompts (no echo, confirmed); the operator has shell
access — the same trust level as the design assumes. Every command writes
an audit event. There is no default password anywhere (§A5).
"""
from pathlib import Path

import click
import os

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.services import users
from app.services.access import ORG_ONLY
from app.services.audit_events import record_event
from app.services.passwords import validate_password


def _session():
    """Fresh session from settings (DATABASE_URL) — db:5432 in compose."""
    return get_sessionmaker()()


def _prompt_username() -> str:
    while True:
        username = users.normalize_username(click.prompt("Username"))
        if users.USERNAME_RE.fullmatch(username):
            return username
        click.echo("  invalid username: 3–64 chars of a-z, 0-9, dot, underscore, dash", err=True)


def _prompt_password(username: str, label: str = "Password") -> str:
    """getpass-style prompt with confirmation + policy loop (§A5)."""
    while True:
        password = click.prompt(label, hide_input=True, confirmation_prompt=True)
        problems = validate_password(password, username)
        if not problems:
            return password
        for problem in problems:
            click.echo(f"  invalid password: {problem}", err=True)


@click.group()
def cli() -> None:
    """Multi-user operator commands."""


@cli.command("bootstrap-admin")
def bootstrap_admin() -> None:
    """Interactive FIRST-admin bootstrap; refuses if any admin exists."""
    db = _session()
    try:
        if users.has_any_admin(db):
            raise click.ClickException(
                "An admin already exists — bootstrap-admin refuses to run."
            )
        username = _prompt_username()
        if users.get_by_username(db, username):
            raise click.ClickException(f"Username '{username}' is already taken.")
        password = _prompt_password(username)
        user = users.bootstrap_first_admin(db, username, password)
        db.commit()
        click.echo(f"Admin '{username}' created (id {user.id}).")
    finally:
        db.close()


@cli.command("reset-password")
@click.argument("username")
def reset_password(username: str) -> None:
    """Operator recovery: temp password + forced change + revoke sessions."""
    db = _session()
    try:
        user = users.get_by_username(db, username)
        if user is None:
            raise click.ClickException(f"No such user: {username}")
        password = _prompt_password(user.username, label="New temporary password")
        users.admin_reset_password(db, user, password)
        db.commit()
        click.echo(f"Password for '{user.username}' reset; all their sessions revoked.")
        click.echo(
            "The temporary password is NOT shown anywhere — hand it over out-of-band."
        )
    finally:
        db.close()


@cli.command("unlock")
@click.argument("username")
def unlock(username: str) -> None:
    """Operator recovery: clear (username, IP) login-throttle counters."""
    db = _session()
    try:
        cleared = users.unlock_username(db, users.normalize_username(username))
        db.commit()
        click.echo(f"Cleared {cleared} throttle record(s) for '{username}'.")
    finally:
        db.close()


# --- B4 document ingestion (operator) ----------------------------------------


def _operator_backend():
    """P7 ledger reconciliation (docs/tasks/pgvector-p7.md P7.3; §5.3,
    DECISION #2): the operator ingest CLIs are operator-era jobs — the
    backend is built on the OWNER credential (ALEMBIC_DATABASE_URL,
    falling back to DATABASE_URL, the backfill pattern). On pgvector this
    is the sanctioned owner bypass (an ORG_ONLY chunk write as rag_app is
    RLS-denied — the fail-closed control in tests/test_groups_cli.py);
    on the Pinecone rollback adapter the factory is resolver-only and the
    context is ignored, so the CLIs behave identically there."""
    from app.core.db import get_sessionmaker
    from app.rag.vector_backend import get_vector_store_backend

    owner_url = os.environ.get("ALEMBIC_DATABASE_URL") or get_settings().database_url
    return get_vector_store_backend(get_sessionmaker(owner_url))


def _ingest_one(db, *, path: Path, scope: str, owner_id, source_label: str,
                group_id=None, uploaded_by=None) -> str:
    from app.services import documents as docs_service
    from app.services.ingestion import (
        ContentRejected,
        chunk_documents,
        content_matches_suffix,
        load_file,
        make_text_validator,
    )
    from app.services.validation import display_name_problems

    display_name = path.name
    suffix = path.suffix.lower()
    problems = display_name_problems(display_name)
    if problems:
        # F3: the same hygiene rules apply to operator-supplied names
        raise click.ClickException(
            f"invalid filename {display_name!r}: " + "; ".join(problems)
        )
    # F6: same content-vs-suffix gate as the API
    with path.open("rb") as fh:
        header = fh.read(8)
    if not content_matches_suffix(header, suffix):
        raise click.ClickException(
            f"{display_name!r}: content does not match the {suffix} type"
        )
    doc = docs_service.create_document(
        db, scope=scope, owner_id=owner_id, display_name=display_name,
        storage_path="", checksum="", size_bytes=0,
        mime_suffix=suffix or None, group_id=group_id, uploaded_by=uploaded_by,
    )
    dest_dir = Path(get_settings().upload_dir) / str(doc.id)
    try:
        dest, size, checksum = docs_service.save_upload_stream(
            path.open("rb"), dest_dir=dest_dir,
            storage_name=f"{doc.id}{suffix}",  # F1: server-generated
            chunk_validator=make_text_validator() if suffix in {".txt", ".md"} else None,
        )
    except ContentRejected as exc:
        db.rollback()  # the pending row dies; partial file already removed
        raise click.ClickException(f"{display_name!r}: {exc}") from None
    doc.storage_path = str(dest)
    doc.size_bytes = size
    doc.checksum = checksum
    # A5.1's TX1/TX2 shape (the P7.4 live find, same as the legacy ingest
    # route): the chunk write below runs on the OWNER backend's OWN
    # connection — an UNCOMMITTED documents row is invisible to it (the
    # document_chunks FK would refuse). TX1 makes the pending row durable
    # first; the ingest result + audit commit as TX2.
    db.commit()
    chunks = chunk_documents(load_file(dest))
    # P7.3: the write crosses the OPERATOR BACKEND (the owner credential —
    # §5.3/DECISION #2); the context stays ORG_ONLY, which the owner bypass
    # renders irrelevant on pgvector and the Pinecone adapter ignores.
    _operator_backend().add_chunks(
        chunks, doc_id=doc.id, scope=scope, owner_id=owner_id,
        source_name=display_name, group_id=group_id, context=ORG_ONLY)
    docs_service.attach_ingest_result(db, doc, len(chunks))
    record_event(
        db, "document_uploaded", object_type="document", object_id=doc.id,
        outcome="ok", route="cli", details={"scope": scope, "chunks": len(chunks), "via": source_label},
    )
    db.commit()
    return str(doc.id)


@cli.command("ingest-org")
@click.argument("directory", type=click.Path(exists=True, file_okay=False, path_type=Path))
def ingest_org(directory: Path) -> None:
    """Ingest every supported file in DIRECTORY as ORG documents (§A7)."""
    from app.services.ingestion import SUPPORTED

    files = sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED)
    if not files:
        raise click.ClickException(f"No supported files ({', '.join(sorted(SUPPORTED))}) in {directory}")
    db = _session()
    try:
        for path in files:
            doc_id = _ingest_one(db, path=path, scope="org", owner_id=None, source_label="ingest-org")
            click.echo(f"indexed {path.name} → org document {doc_id}")
    finally:
        db.close()


@cli.command("ingest-private")
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--owner", required=True, help="Username of the private owner (e.g. D15 re-ingest).")
def ingest_private(path: Path, owner: str) -> None:
    """Ingest one file as a PRIVATE document owned by --owner (D15)."""
    db = _session()
    try:
        user = users.get_by_username(db, owner)
        if user is None:
            raise click.ClickException(f"No such user: {owner}")
        doc_id = _ingest_one(db, path=path, scope="private", owner_id=user.id, source_label="ingest-private")
        click.echo(f"indexed {path.name} → private document {doc_id} (owner {user.username})")
    finally:
        db.close()


@cli.command("create-group")
@click.argument("name")
@click.option("--kind", type=click.Choice(["department", "project_team"]),
              default="department", show_default=True)
@click.option("--contact", default=None, help="Shown on insufficient-evidence answers (G2 surface).")
def create_group(name: str, kind: str, contact: str | None) -> None:
    """Create a department/project_team group (§A14.4 M1)."""
    from app.services import groups as groups_svc

    db = _session()
    try:
        group = groups_svc.create_group(db, name, kind=kind, contact=contact)
        db.commit()
        click.echo(f"Group '{group.name}' created (id {group.id}, kind {group.kind}).")
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    finally:
        db.close()


def _active_group_or_fail(db, name: str):
    from app.services import groups as groups_svc

    group = groups_svc.get_active_by_name(db, name)
    if group is None:
        raise click.ClickException(f"No active group named '{name}'.")
    return group


@cli.command("add-member")
@click.argument("group")
@click.argument("username")
@click.option("--role", type=click.Choice(["member", "editor"]),
              default="member", show_default=True)
def add_member(group: str, username: str, role: str) -> None:
    """Add USERNAME to GROUP with a membership role (C1 — editor-ness lives
    HERE, never on users.role)."""
    from app.services import groups as groups_svc
    from app.services import users as users_svc

    db = _session()
    try:
        g = _active_group_or_fail(db, group)
        user = users_svc.get_by_username(db, username)
        if user is None:
            raise click.ClickException(f"No such user: {username}")
        m = groups_svc.add_member(db, g, user, role=role)
        db.commit()
        click.echo(f"{user.username} added to '{g.name}' as {m.role}.")
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    finally:
        db.close()


@cli.command("remove-member")
@click.argument("group")
@click.argument("username")
def remove_member(group: str, username: str) -> None:
    """Remove USERNAME from GROUP (membership row deleted; audited)."""
    from app.services import groups as groups_svc
    from app.services import users as users_svc

    db = _session()
    try:
        g = _active_group_or_fail(db, group)
        user = users_svc.get_by_username(db, username)
        if user is None:
            raise click.ClickException(f"No such user: {username}")
        groups_svc.remove_member(db, g, user)
        db.commit()
        click.echo(f"{user.username} removed from '{g.name}'.")
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    finally:
        db.close()


@cli.command("ingest-group")
@click.argument("group")
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def ingest_group(group: str, path: Path) -> None:
    """Ingest one file as a GROUP document (§A14.4 M2): ownerless (C2),
    group_id set, vectors carry the strictly prefixed group:<id> token."""
    db = _session()
    try:
        g = _active_group_or_fail(db, group)
        doc_id = _ingest_one(db, path=path, scope="group", owner_id=None,
                             source_label="ingest-group", group_id=g.id)
        click.echo(f"indexed {path.name} → group document {doc_id} (group {g.name})")
    finally:
        db.close()


@cli.command("backfill-chunks")
@click.option("--dry-run", is_flag=True, help="Print the plan; write nothing.")
def backfill_chunks_command(dry_run: bool) -> None:
    """P6 (§8.1): re-embed INDEXED documents from their STORED FILES into
    document_chunks — never from Pinecone (DECISION #5). Writes run as
    the OWNER role (ALEMBIC_DATABASE_URL, §5.3 bypass); idempotent per
    document (replace in one transaction). Skips + reports non-indexed
    rows and missing files."""
    from app.core.db import get_sessionmaker
    from app.services.backfill import backfill_all

    owner_url = os.environ.get("ALEMBIC_DATABASE_URL") or get_settings().database_url
    db = get_sessionmaker(owner_url)()
    try:
        result = backfill_all(db, dry_run=dry_run)
    finally:
        db.close()
    tag = "WOULD backfill" if dry_run else "backfilled"
    for doc_id, n in result["backfilled"]:
        click.echo(f"{tag} {doc_id}: {n} chunk(s)")
    for doc_id, reason in result["skipped"]:
        click.echo(f"skipped {doc_id}: {reason}")
    click.echo(
        f"{'DRY-RUN ' if dry_run else ''}summary: "
        f"{len(result['backfilled'])} backfilled, {len(result['skipped'])} skipped"
    )


@cli.command("uploads-sweep-stale")
def uploads_sweep_stale() -> None:
    """Sweep (§A5.2): mark stale 'pending' uploads 'failed' so they stop
    consuming quota (a process died between TX1 and TX2). Rows newer than
    USER_UPLOAD_PENDING_STALE_MINUTES are in-flight uploads and are never
    touched. Audited (stale_pending_swept, CLI actor None)."""
    from app.services import documents as docs_service

    db = _session()
    try:
        swept = docs_service.sweep_stale_pending(db)
        db.commit()
        click.echo(f"Swept {swept} stale pending upload(s) to 'failed'.")
    finally:
        db.close()


@cli.command("delete-document")
@click.argument("document_id")
def delete_document(document_id: str) -> None:
    """Operator deletion of ONE document (§A9.1 since P7): ONE transaction
    — row + audit, chunks cascade, stored file removed. IDEMPOTENT — an
    unknown or already-deleted id is a successful no-op. Audited
    (document_deleted, CLI actor None)."""
    from uuid import UUID as UUIDType

    from app.services import documents as docs_service

    try:
        doc_uuid = UUIDType(document_id)
    except ValueError:
        raise click.ClickException(f"Not a document id: {document_id}") from None
    db = _session()
    try:
        doc = docs_service.get_document(db, doc_uuid)
        if doc is None:
            click.echo(f"No document {doc_uuid} — nothing to do.")
            return
        docs_service.delete_document(db, doc, actor_user_id=None)
        db.commit()
        click.echo(f"Deleted document {doc_uuid} (row, chunks, stored file).")
    finally:
        db.close()


if __name__ == "__main__":
    cli()
