import logging
import secrets
import time
from pathlib import Path
from fastapi import APIRouter, Depends, Request, UploadFile, File, HTTPException, Header
from pydantic import BaseModel, Field
from app.core.config import get_settings
from app.core.db import get_db
from app.rag.workflow import ask
from app.rag.vectorstore import add_documents
from app.services import documents as documents_service
from app.services.ingestion import (
    ContentRejected,
    content_matches_suffix,
    ingest_gate,
    load_file,
    chunk_documents,
    make_text_validator,
    SUPPORTED,
)
from app.services.audit_events import record_event
from app.services.ratelimit import SlidingWindowLimiter
from app.services.access import ORG_ONLY
from app.services.validation import display_name_problems

router = APIRouter(prefix="/api")
settings = get_settings()
logger = logging.getLogger(__name__)
chat_limiter = SlidingWindowLimiter(settings.chat_rate_limit_per_minute)

class ChatRequest(BaseModel):
    question: str = Field(min_length=2, max_length=3000)


@router.get("/health")
def health():
    return {"status": "ok", "service": settings.app_name}


@router.post("/chat")
def chat(payload: ChatRequest, request: Request, x_api_key: str = Header(default="")):
    if settings.chat_api_key and not secrets.compare_digest(
        x_api_key.encode("utf-8"), settings.chat_api_key.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")
    if settings.chat_rate_limit_per_minute > 0 and not chat_limiter.allow(
        request.client.host if request.client else "unknown"
    ):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Try again shortly.",
            headers={"Retry-After": "60"},
        )
    try:
        started = time.perf_counter()
        # D8/§A7: a static key proves no identity — legacy retrieval is
        # org-only from B4 on (private chunks never match this filter).
        result = ask(payload.question, access_context=ORG_ONLY)
        duration_ms = int((time.perf_counter() - started) * 1000)
        # B5 (C8): NO content audit anywhere — the legacy SQLite writer is
        # removed; every chat is counted content-lessly in audit_events
        # (chat_asked) on the session-auth path only.

        return {
            "answer": result["answer"],
            "source_used": result["source_used"],
            "trace": result.get("trace", []),
            "citations": result.get("citations", []),
            "rewritten_query": result.get("current_query", payload.question),

        }

    except Exception as exc:
        # F4 (review finding 5): static line + exception CLASS only.
        # logger.exception embedded the full traceback, and upstream
        # exceptions can echo the QUESTION verbatim into shared logs.
        logger.error("chat request failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Internal error") from exc



def _legacy_ingest_actor(db):
    """P7 ledger reconciliation (docs/tasks/pgvector-p7.md P7.3; Farhad's
    decision (a)): legacy /api/ingest is ADMIN-KEY-gated, and on the
    pgvector default an ORG_ONLY chunk write is RLS-denied — so the write
    carries ONE designated ACTIVE ADMIN as the honest actor (earliest
    created; the org branch of the P4b chunk write policy). Fails CLOSED
    with 503 when no active admin exists: there is never an actorless
    write, and the check runs BEFORE any row or file is created."""
    from sqlalchemy import select

    from app.models.user import User
    from app.services.access import AccessContext

    admin_id = db.execute(
        select(User.id)
        .where(User.role == "admin", User.is_active.is_(True))
        .order_by(User.created_at)
        .limit(1)
    ).scalar_one_or_none()
    if admin_id is None:
        raise HTTPException(
            status_code=503,
            detail="No active admin exists to own this legacy ingest — "
                   "bootstrap an admin first (python -m app.cli bootstrap-admin)",
        )
    return AccessContext(user=admin_id)


@router.post("/ingest")
async def ingest(
    file: UploadFile = File(...),
    x_admin_key: str = Header(default=""),
    db=Depends(get_db),
):
    """Legacy admin ingest (D8): unchanged contract, but from B4 it routes
    through the documents flow — an org document with owner_id = NULL,
    streamed under MAX_UPLOAD_MB, ACL metadata attached (§A7/§A10).
    P7.3: the chunk write runs as the designated ACTIVE ADMIN (see
    _legacy_ingest_actor) — never ORG_ONLY, which the RLS write policy
    denies on the pgvector default."""
    # encode() so odd header bytes can't raise TypeError inside compare_digest
    if not secrets.compare_digest(
        x_admin_key.encode("utf-8"), settings.admin_api_key.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Invalid admin key")
    display_name = Path(file.filename or "").name
    # F3 (review finding 3): the client-controlled filename is validated —
    # NUL/control characters (a raw NUL used to crash the DB driver as an
    # unhandled 500), Windows reserved device names, reserved filesystem
    # characters, trailing dot/space, over-length — before any row or file.
    name_problems = display_name_problems(display_name)
    if name_problems:
        raise HTTPException(status_code=422, detail="; ".join(name_problems))
    suffix = Path(display_name).suffix.lower()
    if suffix not in SUPPORTED:
        raise HTTPException(status_code=400, detail=f"Supported: {', '.join(sorted(SUPPORTED))}")

    # F6 (review finding 4): type by CONTENT, not by the client-controlled
    # suffix — sniff the first bytes BEFORE creating any row or writing any
    # file. PDF must start with %PDF-, docx with a ZIP local file header;
    # .txt/.md have no cheap magic and are validated for UTF-8/NUL while
    # streaming instead.
    header = file.file.read(8)
    file.file.seek(0)
    if not content_matches_suffix(header, suffix):
        raise HTTPException(
            status_code=415,
            detail="File content does not match the claimed type",
        )

    # reject early on Content-Length when the client told the truth (§A7)
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(status_code=413, detail="File exceeds MAX_UPLOAD_MB")

    # P7.3: the actor gate runs AFTER every cheap client-error validation
    # (client errors never depend on server state) and BEFORE any row or
    # file is created — the fail-closed shape.
    ingest_actor = _legacy_ingest_actor(db)

    doc = documents_service.create_document(
        db, scope="org", owner_id=None, display_name=display_name,
        storage_path="", checksum="", size_bytes=0, mime_suffix=suffix or None,
    )
    try:
        dest, size, checksum = documents_service.save_upload_stream(
            file.file, dest_dir=Path(settings.upload_dir) / str(doc.id),
            storage_name=f"{doc.id}{suffix}",  # F1: server-generated stored name
            chunk_validator=(
                make_text_validator() if suffix in {".txt", ".md"} else None
            ),
        )
    except documents_service.UploadTooLarge:
        db.rollback()  # the pending row dies with the request transaction
        raise HTTPException(status_code=413, detail="File exceeds MAX_UPLOAD_MB") from None
    except documents_service.UploadRejected:
        db.rollback()  # the pending row dies with the request transaction
        raise HTTPException(status_code=422, detail="Invalid storage name") from None
    except ContentRejected:
        db.rollback()  # no row, no partial file — content contract violated
        raise HTTPException(
            status_code=422,
            detail="Text upload must be valid UTF-8 without NUL bytes",
        ) from None
    doc.storage_path = str(dest)
    doc.size_bytes = size
    doc.checksum = checksum
    # A5.1's TX1/TX2 shape (the P7.4 live find): the chunk write below runs
    # in the STORE'S OWN session/connection, and the RLS chunk policy JOINs
    # `documents` — an UNCOMMITTED row is invisible to it, so the write
    # would be denied. TX1 makes the pending row durable first (the same
    # shape the modern upload route has always had); the failure paths
    # below commit their 'failed' transitions (S2 semantics unchanged).
    db.commit()
    # S2: content (parse) failures and infrastructure failures answer
    # DIFFERENT codes. The parser stage is driven entirely by the uploaded
    # bytes — a corrupt/unparseable file is the CLIENT's error (422,
    # generic message). Everything downstream (the vector store) is
    # infrastructure — still the handled 500. Both keep the row marked
    # 'failed' and log the exception CLASS only (F4).
    with ingest_gate:  # DECISION #7: bounded parse/embed concurrency
        try:
            loaded = load_file(dest)
            chunks = chunk_documents(loaded)
        except Exception as exc:
            documents_service.mark_failed(db, doc, "unparseable")
            record_event(
                db, "document_uploaded", object_type="document", object_id=doc.id,
                outcome="error", route="/api/ingest",
                details={"scope": "org", "via": "legacy_ingest", "error_class": "unparseable"},
            )
            db.commit()
            # parser errors can embed file content (e.g. XML fragments from a
            # malformed docx) — log the class only, never the body (F4)
            logger.error("legacy ingest failed: %s", type(exc).__name__)
            raise HTTPException(
                status_code=422, detail="File could not be parsed"
            ) from None
        try:
            ids = add_documents(
                chunks, doc_id=doc.id, scope="org", owner_id=None,
                source_name=display_name, context=ingest_actor,
            )
        except Exception as exc:
            db.rollback()  # the vector write's session state never joins this TX
            documents_service.mark_failed(db, doc, "ingest_failed")
            record_event(
                db, "document_uploaded", object_type="document", object_id=doc.id,
                outcome="error", route="/api/ingest",
                details={"scope": "org", "via": "legacy_ingest", "error_class": "ingest_failed"},
            )
            db.commit()
            logger.error("legacy ingest failed: %s", type(exc).__name__)
            raise HTTPException(status_code=500, detail="Ingest failed") from None

    documents_service.attach_ingest_result(db, doc, len(chunks))
    record_event(
        db, "document_uploaded", object_type="document", object_id=doc.id,
        outcome="ok", route="/api/ingest",
        details={"scope": "org", "via": "legacy_ingest", "chunks": len(chunks)},
    )
    db.commit()
    return {
        "message": "Document indexed",
        "file": display_name,
        "chunks": len(chunks),
        # P5: the dispatcher returns the CHUNK COUNT (the Pinecone-era
        # ids list was dead) — the legacy field name survives unchanged.
        "ids_created": ids,
        "document_id": str(doc.id),
    }