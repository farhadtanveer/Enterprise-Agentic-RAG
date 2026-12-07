"""Admin surface (§A8 Admin + docs/tasks/phase-b5-b6.md Part 4, B6).

Conventions (§A8): session + CSRF on every mutating call; a plain user
gets 403 (require_admin), an anonymous caller 401; a nonexistent target
is 404 (existence not leaked); the last-admin guard answers 409 on EVERY
path that could leave zero active admins — including the admin acting on
themselves. Audit events carry counts/ids only, never content.

C2/C3/C4 rules: deleting a user removes ONLY their private documents
(org/group documents are ownerless and survive, uploaded_by concept lands
with the groups phase); admin document WRITE access outside org is
delete-only; the admin document listing is metadata-only and ORG-only —
private documents never appear per-document (no filenames, DECISION #1).
"""
import logging
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete as sa_delete
from sqlalchemy import and_ as sa_and
from sqlalchemy import func, select
from sqlalchemy import or_ as sa_or
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DBSession

from app.api.deps import require_admin
from app.core.config import get_settings
from app.core.db import get_db
from app.models.document import Document
from app.models.group import Group, GroupMembership
from app.models.user import User
from app.rag.vectorstore import add_documents, delete_document_vectors
from app.services import documents as documents_service
from app.services import groups as groups_service
from app.services import sessions as sessions_service
from app.services import users as users_service
from app.services.access import AccessContext
from app.services.audit_events import record_event
from app.services.ingestion import (
    ContentRejected,
    chunk_documents,
    content_matches_suffix,
    ingest_gate,
    load_file,
    make_text_validator,
    SUPPORTED,
)
from app.services.validation import display_name_problems

router = APIRouter(prefix="/api/admin", tags=["admin"])
settings = get_settings()
logger = logging.getLogger(__name__)


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    role: str = Field(default="user")
    display_name: str | None = Field(default=None, max_length=200)


class UpdateUserRequest(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    display_name: str | None = Field(default=None, max_length=200)


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str | None
    role: str
    is_active: bool
    must_change_password: bool
    created_at: str


def _user_out(u: User) -> dict:
    return {
        "id": str(u.id),
        "username": u.username,
        "display_name": u.display_name,
        "role": u.role,
        "is_active": u.is_active,
        "must_change_password": u.must_change_password,
        "created_at": u.created_at.isoformat(),
    }


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _get_user_or_404(db: DBSession, user_id: UUID) -> User:
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(status_code=404, detail="Not found")
    return u


def _guard_last_admin(db: DBSession, target: User, *, role: str | None, is_active: bool | None) -> None:
    """409 when this change would leave zero ACTIVE admins (§A5) — applies
    to demotions, disables and deletes, including on the admin themselves."""
    new_role = role if role is not None else target.role
    new_active = is_active if is_active is not None else target.is_active
    if not (target.role == "admin" and target.is_active):
        return  # target isn't an active admin; nothing can be lost
    if new_role == "admin" and new_active:
        return  # still an active admin afterwards
    if users_service.active_admin_count(db) <= 1:
        raise HTTPException(
            status_code=409, detail={"code": "last_admin"}
        )


# --- users ----------------------------------------------------------------------


@router.get("/users")
def list_users(
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    rows = db.execute(
        select(User).order_by(User.created_at).limit(500)
    ).scalars().all()
    _no_store(response)
    return {"items": [_user_out(u) for u in rows], "total": len(rows)}


@router.post("/users", status_code=201)
def create_user(
    payload: CreateUserRequest,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    if payload.role not in ("user", "admin"):
        raise HTTPException(status_code=422, detail="role must be 'user' or 'admin'")
    try:
        u = users_service.create_user(
            db, payload.username, password=payload.password,
            role=payload.role, display_name=payload.display_name,
            must_change_password=True,  # admin-issued credentials are temp
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Username already exists") from None
    record_event(
        db, "user_created", actor_user_id=admin.id,
        object_type="user", object_id=u.id, outcome="ok",
        details={"role": u.role, "must_change_password": True},
    )
    db.commit()
    _no_store(response)
    return _user_out(u)


@router.patch("/users/{user_id}")
def update_user(
    user_id: UUID,
    payload: UpdateUserRequest,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    u = _get_user_or_404(db, user_id)
    if payload.role is not None and payload.role not in ("user", "admin"):
        raise HTTPException(status_code=422, detail="role must be 'user' or 'admin'")
    _guard_last_admin(db, u, role=payload.role, is_active=payload.is_active)
    changed = {}
    if payload.role is not None and payload.role != u.role:
        u.role = payload.role
        changed["role"] = payload.role
    if payload.is_active is not None and payload.is_active != u.is_active:
        u.is_active = payload.is_active
        changed["is_active"] = payload.is_active
        if not payload.is_active:
            revoked = sessions_service.revoke_user_sessions(db, u.id)
            changed["revoked_sessions"] = revoked
    if payload.display_name is not None:
        u.display_name = payload.display_name
        changed["display_name_set"] = True
    if not changed:
        raise HTTPException(status_code=422, detail="No changes supplied")
    record_event(
        db, "user_updated", actor_user_id=admin.id,
        object_type="user", object_id=u.id, outcome="ok",
        details=changed,
    )
    db.commit()
    _no_store(response)
    return _user_out(u)


@router.post("/users/{user_id}/reset-password")
def reset_password(
    user_id: UUID,
    payload: ResetPasswordRequest,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    u = _get_user_or_404(db, user_id)
    try:
        users_service.admin_reset_password(db, u, payload.new_password)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from None
    db.commit()
    _no_store(response)
    return {"status": "password_reset", "must_change_password": True}


@router.delete("/users/{user_id}")
def delete_user(
    user_id: UUID,
    response: Response,
    confirm: str = Query(default=""),
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    if confirm != "true":
        raise HTTPException(
            status_code=422, detail="Delete requires confirm=true (double confirmation)"
        )
    u = _get_user_or_404(db, user_id)
    _guard_last_admin(db, u, role="user", is_active=False)
    # §A9.1: the user's PRIVATE documents (vectors + stored files) go first,
    # while the doc rows and ids are still resolvable; the user-row cascade
    # then removes sessions, conversations -> messages -> feedback and the
    # private document rows. Org documents are ownerless (C2) and survive.
    docs = documents_service.private_documents_of(db, u.id)
    for d in docs:
        delete_document_vectors(str(d.id), context=AccessContext(admin.id))
        documents_service.remove_stored_file(d.storage_path)
    db.execute(sa_delete(User).where(User.id == u.id))
    record_event(
        db, "user_deleted", actor_user_id=admin.id,
        object_type="user", object_id=u.id, outcome="ok",
        details={"private_documents": len(docs)},
    )
    db.commit()
    _no_store(response)
    return {"status": "deleted", "private_documents": len(docs)}


@router.post("/users/{user_id}/purge-private-documents")
def purge_private_documents(
    user_id: UUID,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    """C4 bulk delete: all private documents of user X (+ vectors + files).
    The user keeps their account and their chats; org documents (C2) are
    never touched by this endpoint."""
    u = _get_user_or_404(db, user_id)
    docs = documents_service.private_documents_of(db, u.id)
    for d in docs:
        delete_document_vectors(str(d.id), context=AccessContext(admin.id))
        documents_service.remove_stored_file(d.storage_path)
        db.delete(d)
    record_event(
        db, "private_documents_purged", actor_user_id=admin.id,
        object_type="user", object_id=u.id, outcome="ok",
        details={"purged": len(docs)},
    )
    db.commit()
    _no_store(response)
    return {"status": "purged", "purged": len(docs)}


# --- documents ------------------------------------------------------------------


# C4/DECISION #1 + A14.6: the "over or NEAR quota" threshold on either
# personal-quota axis (bytes, doc count).
NEAR_QUOTA_RATIO = 0.8


@router.get("/documents")
def list_documents(
    response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    """C4/DECISION #1 (A5): ORG and GROUP documents per-document (meta
    only). Private documents NEVER appear here — no rows, no filenames
    (a filename is itself a leak), not even existence. Private volume is
    served by SYSTEM-WIDE aggregates suppressed below 5 users (D3) plus
    the enforcement-relevant list of users over or NEAR quota."""
    q = (
        select(Document)
        .where(sa_or(Document.scope == "org", Document.scope == "group"))
        .order_by(Document.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = db.execute(q).scalars().all()
    total_org = db.execute(
        select(func.count()).select_from(Document).where(Document.scope == "org")
    ).scalar_one()
    total_group = db.execute(
        select(func.count()).select_from(Document).where(Document.scope == "group")
    ).scalar_one()
    total_private = db.execute(
        select(func.count()).select_from(Document).where(Document.scope == "private")
    ).scalar_one()

    # --- private aggregates (D3: suppressed below 5 distinct owners) -------
    private_aggregates = None
    distinct_owners = db.execute(
        select(func.count(func.distinct(Document.owner_id)))
        .select_from(Document)
        .where(Document.scope == "private")
    ).scalar_one()
    if distinct_owners >= 5:
        priv_total_docs, priv_total_bytes = db.execute(
            select(func.count(), func.coalesce(func.sum(Document.size_bytes), 0))
            .select_from(Document)
            .where(Document.scope == "private")
        ).one()
        private_aggregates = {
            "users": distinct_owners,
            "total_docs": priv_total_docs,
            "total_bytes": int(priv_total_bytes),
        }

    # --- users over or NEAR quota (the enforcement view, per A14.6) --------
    # A5.2: the SAME accounting as enforce_private_quota — only statuses
    # that actually hold the user's storage (pending/indexed) can push a
    # user into this view; failed rows do not consume quota.
    near_quota_users = []
    if total_private > 0:
        settings = get_settings()
        per_user = db.execute(
            select(
                Document.owner_id,
                func.count().label("docs"),
                func.coalesce(func.sum(Document.size_bytes), 0).label("bytes"),
            )
            .where(
                Document.scope == "private",
                Document.status.in_(documents_service.QUOTA_COUNTED_STATUSES),
            )
            .group_by(Document.owner_id)
        ).all()
        max_bytes = settings.user_upload_total_mb * 1024 * 1024
        max_docs = settings.user_upload_max_docs
        for owner_id, docs, nbytes in per_user:
            if owner_id is None:
                continue
            near_bytes = max_bytes > 0 and int(nbytes) >= NEAR_QUOTA_RATIO * max_bytes
            near_docs = max_docs > 0 and docs >= NEAR_QUOTA_RATIO * max_docs
            if not (near_bytes or near_docs):
                continue
            u = db.get(User, owner_id)
            near_quota_users.append({
                "user_id": str(owner_id),
                "username": u.username if u else None,
                "private_docs": docs,
                "private_bytes": int(nbytes),
            })
        near_quota_users.sort(key=lambda x: x["private_bytes"], reverse=True)

    items = [
        {
            "id": str(d.id),
            "scope": d.scope,
            "display_name": d.display_name,
            "status": d.status,
            "size_bytes": d.size_bytes,
            "chunk_count": d.chunk_count,
            "created_at": d.created_at.isoformat(),
        }
        for d in rows
    ]
    _no_store(response)
    return {
        "items": items,
        "total_org": total_org,
        "total_group": total_group,
        "private_documents_total": total_private,  # count only — never rows
        "private_aggregates": private_aggregates,  # null below 5 users (D3)
        "near_quota_users": near_quota_users,
    }


@router.post("/documents", status_code=201)
async def upload_org_document(
    response: Response,
    file: UploadFile = File(...),
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    """Org upload over the admin SESSION (no static key). Same gates and
    error contract as the legacy ingest (F1/F3/F6/S2)."""
    display_name = Path(file.filename or "").name
    name_problems = display_name_problems(display_name)
    if name_problems:
        raise HTTPException(status_code=422, detail="; ".join(name_problems))
    suffix = Path(display_name).suffix.lower()
    if suffix not in SUPPORTED:
        raise HTTPException(
            status_code=400, detail=f"Supported: {', '.join(sorted(SUPPORTED))}"
        )
    header = file.file.read(8)
    file.file.seek(0)
    if not content_matches_suffix(header, suffix):
        raise HTTPException(
            status_code=415, detail="File content does not match the claimed type"
        )
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(status_code=413, detail="File exceeds MAX_UPLOAD_MB")

    # Stream to a SERVER-GENERATED staging file first (F1 rules hold: pure
    # basename inside upload_dir, exclusive create, per-file cap enforced
    # mid-stream). The document row is only created inside TX1 below — a
    # rejected upload leaves NO row (same shape as the user route).
    try:
        part_path, size, checksum = documents_service.save_upload_stream(
            file.file, dest_dir=Path(settings.upload_dir) / ".incoming",
            storage_name=f"{uuid4().hex}.part",
            chunk_validator=make_text_validator() if suffix in {".txt", ".md"} else None,
            max_mb=settings.max_upload_mb,
        )
    except documents_service.UploadTooLarge:
        raise HTTPException(status_code=413, detail="File exceeds MAX_UPLOAD_MB") from None
    except documents_service.UploadRejected:
        raise HTTPException(status_code=422, detail="Invalid storage name") from None
    except ContentRejected:
        raise HTTPException(
            status_code=422,
            detail="Text upload must be valid UTF-8 without NUL bytes",
        ) from None

    # TX1 (§A5.1 connection discipline): the pending row + the staging-file
    # rename commit BEFORE any parse/embed work — no DB connection or
    # transaction is held across the ingest (pool-proven by
    # tests/test_upload_pool_discipline.py).
    try:
        doc = documents_service.create_document(
            db, scope="org", owner_id=None, display_name=display_name,
            storage_path="", checksum="", size_bytes=size, mime_suffix=suffix or None,
        )
        final_dir = Path(settings.upload_dir) / str(doc.id)
        final_dir.mkdir(parents=True, exist_ok=True)
        final_path = final_dir / f"{doc.id}{suffix}"
        part_path.replace(final_path)  # bytes are already on disk
        doc.storage_path = str(final_path)
        doc.checksum = checksum
        db.commit()  # releases the connection for the ingest below
    except Exception:
        part_path.unlink(missing_ok=True)  # our own staging file only
        db.rollback()
        raise

    with ingest_gate:  # DECISION #7: bounded parse/embed concurrency
        try:
            loaded = load_file(final_path)
            chunks = chunk_documents(loaded)
        except Exception as exc:
            documents_service.mark_failed(db, doc, "unparseable")
            record_event(
                db, "document_uploaded", actor_user_id=admin.id,
                object_type="document", object_id=doc.id,
                outcome="error", route="/api/admin/documents",
                details={"scope": "org", "error_class": "unparseable"},
            )
            db.commit()
            logger.error("admin ingest failed: %s", type(exc).__name__)
            raise HTTPException(status_code=422, detail="File could not be parsed") from None
        try:
            add_documents(chunks, doc_id=doc.id, scope="org", owner_id=None,
                          source_name=display_name, context=AccessContext(admin.id))
        except Exception as exc:
            documents_service.mark_failed(db, doc, "ingest_failed")
            record_event(
                db, "document_uploaded", actor_user_id=admin.id,
                object_type="document", object_id=doc.id,
                outcome="error", route="/api/admin/documents",
                details={"scope": "org", "error_class": "ingest_failed"},
            )
            db.commit()
            logger.error("admin ingest failed: %s", type(exc).__name__)
            raise HTTPException(status_code=500, detail="Ingest failed") from None
    documents_service.attach_ingest_result(db, doc, len(chunks))
    record_event(
        db, "document_uploaded", actor_user_id=admin.id,
        object_type="document", object_id=doc.id,
        outcome="ok", route="/api/admin/documents",
        details={"scope": "org", "chunks": len(chunks)},
    )
    db.commit()
    _no_store(response)
    return {
        "message": "Document indexed",
        "document_id": str(doc.id),
        "file": display_name,
        "chunks": len(chunks),
    }


@router.delete("/documents/{document_id}")
def delete_document(
    document_id: UUID,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    """C3: admin may delete ANY document (org, group, or private) — audited,
    with no content access. 404 for unknown ids; §A9.1 vectors-first."""
    doc = documents_service.get_document(db, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Not found")
    documents_service.begin_delete(db, doc)
    db.commit()
    delete_document_vectors(str(doc.id), context=AccessContext(admin.id))  # idempotent, outside TX
    documents_service.complete_delete(db, doc.id, actor_user_id=admin.id)
    db.commit()
    _no_store(response)
    return {"status": "deleted", "id": str(document_id)}


# --- groups (§A14.7, G1.4) -------------------------------------------------------
# Conventions: require_admin on all; group CRUD + membership management is
# ADMIN-ONLY (DECISION #5 — editors manage documents, not people). Every
# change writes an audit event with ids/roles only. An admin adding
# THEMSELVES is audited with actor==target and shows up where the group's
# editors can see it (DECISION #4). Deleting a group is RESTRICTed while
# documents reference it (409) — archiving (is_active false) is the
# reversible path.


class CreateGroupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(default="department")
    contact: str | None = Field(default=None, max_length=200)


class UpdateGroupRequest(BaseModel):
    kind: str | None = None
    contact: str | None = Field(default=None, max_length=200)
    is_active: bool | None = None


class MembershipRequest(BaseModel):
    username: str | None = Field(default=None, max_length=64)
    user_id: UUID | None = None
    role: str = Field(default="member")


class RoleChangeRequest(BaseModel):
    role: str


class GroupOut(BaseModel):
    id: str
    name: str
    kind: str
    contact: str | None
    is_active: bool
    member_count: int
    created_at: str


def _group_out(db: DBSession, g: Group) -> dict:
    from sqlalchemy import func, select as _select

    count = db.execute(
        _select(func.count()).select_from(GroupMembership).where(GroupMembership.group_id == g.id)
    ).scalar_one()
    return {
        "id": str(g.id), "name": g.name, "kind": g.kind, "contact": g.contact,
        "is_active": g.is_active, "member_count": count,
        "created_at": g.created_at.isoformat(),
    }


def _value_error_to_status(exc: ValueError) -> HTTPException:
    """Service rule violations: duplicates and RESTRICT refusals → 409,
    everything else (validation, no-op) → 422."""
    text = str(exc)
    status = 409 if ("already" in text or "still holds" in text) else 422
    return HTTPException(status_code=status, detail=text)


@router.get("/groups")
def list_groups(
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    rows = db.execute(
        select(Group).order_by(Group.created_at).limit(500)
    ).scalars().all()
    _no_store(response)
    return {"items": [_group_out(db, g) for g in rows], "total": len(rows)}


@router.post("/groups", status_code=201)
def create_group(
    payload: CreateGroupRequest,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    try:
        group = groups_service.create_group(
            db, payload.name, kind=payload.kind, contact=payload.contact,
            actor_user_id=admin.id,
        )
    except ValueError as exc:
        db.rollback()
        raise _value_error_to_status(exc) from None
    db.commit()
    _no_store(response)
    return _group_out(db, group)


@router.patch("/groups/{group_id}")
def update_group(
    group_id: UUID,
    payload: UpdateGroupRequest,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    group = groups_service.get_group(db, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        groups_service.update_group(
            db, group, kind=payload.kind, contact=payload.contact,
            is_active=payload.is_active, actor_user_id=admin.id,
        )
    except ValueError as exc:
        db.rollback()
        raise _value_error_to_status(exc) from None
    db.commit()
    _no_store(response)
    return _group_out(db, group)


@router.delete("/groups/{group_id}")
def delete_group(
    group_id: UUID,
    response: Response,
    confirm: str = "",
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    if confirm != "true":
        raise HTTPException(
            status_code=422, detail="Delete requires confirm=true (double confirmation)"
        )
    group = groups_service.get_group(db, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        groups_service.delete_group(db, group, actor_user_id=admin.id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise _value_error_to_status(exc) from None
    except IntegrityError:
        # the FK RESTRICT is the backstop behind the service's own refusal
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="group still holds documents — delete or re-home them first",
        ) from None
    _no_store(response)
    return {"status": "deleted", "id": str(group_id)}


@router.post("/groups/{group_id}/members", status_code=201)
def add_group_member(
    group_id: UUID,
    payload: MembershipRequest,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    group = groups_service.get_group(db, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Not found")
    if payload.user_id is not None:
        target = db.get(User, payload.user_id)
    elif payload.username is not None:
        target = users_service.get_by_username(db, payload.username)
    else:
        raise HTTPException(status_code=422, detail="username or user_id is required")
    if target is None:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        membership = groups_service.add_member(
            db, group, target, role=payload.role, added_by=admin.id,
        )
    except ValueError as exc:
        db.rollback()
        raise _value_error_to_status(exc) from None
    db.commit()
    _no_store(response)
    return {
        "group_id": str(group.id), "user_id": str(target.id),
        "username": target.username, "role": membership.role,
    }


@router.patch("/groups/{group_id}/members/{user_id}")
def change_group_member_role(
    group_id: UUID,
    user_id: UUID,
    payload: RoleChangeRequest,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    group = groups_service.get_group(db, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Not found")
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Not found")
    if groups_service.get_membership(db, group.id, target.id) is None:
        raise HTTPException(status_code=404, detail="Not found")  # no such membership
    try:
        membership = groups_service.set_member_role(
            db, group, target, role=payload.role, actor_user_id=admin.id,
        )
    except ValueError as exc:
        db.rollback()
        raise _value_error_to_status(exc) from None
    db.commit()
    _no_store(response)
    return {
        "group_id": str(group.id), "user_id": str(target.id),
        "username": target.username, "role": membership.role,
    }


@router.delete("/groups/{group_id}/members/{user_id}")
def remove_group_member(
    group_id: UUID,
    user_id: UUID,
    response: Response,
    admin: User = Depends(require_admin),
    db: DBSession = Depends(get_db),
) -> dict:
    group = groups_service.get_group(db, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Not found")
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Not found")
    if groups_service.get_membership(db, group.id, target.id) is None:
        raise HTTPException(status_code=404, detail="Not found")  # no such membership
    try:
        groups_service.remove_member(db, group, target, actor_user_id=admin.id)
    except ValueError as exc:
        db.rollback()
        raise _value_error_to_status(exc) from None
    db.commit()
    _no_store(response)
    return {"status": "removed", "group_id": str(group.id), "user_id": str(user_id)}
