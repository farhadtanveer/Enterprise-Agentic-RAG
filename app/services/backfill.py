"""The chunks backfill job (pgvector P6, docs/pgvector-design.md §8.1,
§5.3; docs/tasks/pgvector-p6.md).

Source of truth: the stored originals + the `documents` rows — NEVER
Pinecone (DECISION #5). For every documents row with status='indexed'
and a present stored file, the job re-parses through the SAME pipeline
(`ingestion.load_file` + `chunk_documents` — byte-identical chunking),
embeds once, and writes `document_chunks` with the store's stamps
(embedding_model from settings, embedding_version=1, page from chunk
metadata), replacing any existing rows of that document inside ONE
transaction per document — so a crash leaves old or new, never neither,
and RE-RUNS are idempotent.

The caller hands in the session: the CLI resolves the OWNER role
(ALEMBIC_DATABASE_URL, §5.3 — "the owner bypass is exactly what
backfills/re-embed jobs need"). The same write as the app role without
an actor is REFUSED by the P4b write policy — pinned as the fail-closed
control in tests/test_backfill_chunks.py; the owner path is required,
not theater.

Skip rules (reported, never raised): status != 'indexed'
(`status:<status>`), stored file missing (`file_missing`), parse failure
(`parse_failed:<class>`). The dev database's dead rows
(notes.txt=failed, bad%00name.txt=no file) are exactly these shapes.
Audit: one content-free `chunks_backfilled` event per document (actor
NULL — CLI actor).
"""
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session as DBSession

from app.core.config import get_settings
from app.models.document import Document
from app.models.document_chunk import DocumentChunk


def backfill_all(db: DBSession, *, embedder=None, dry_run: bool = False) -> dict:
    """Backfill document_chunks from stored files. Returns
    {"backfilled": [(doc_id, chunk_count)], "skipped": [(doc_id, reason)]}."""
    from app.services.audit_events import record_event
    from app.services.ingestion import chunk_documents, load_file

    if embedder is None:
        from app.rag.vectorstore import get_embeddings

        embedder = get_embeddings()
    dim = get_settings().embedding_dimensions
    model = get_settings().embedding_model

    def literal(vec) -> str:
        if len(vec) != dim:
            raise ValueError(
                f"embedding has {len(vec)} dimensions, EMBEDDING_DIMENSIONS"
                f" is {dim} — a model change needs the §7 dual-column"
                " procedure, never a silent dimension drift"
            )
        return "[" + ",".join(str(float(v)) for v in vec) + "]"

    backfilled: list[tuple[object, int]] = []
    skipped: list[tuple[object, str]] = []
    rows = db.execute(
        select(Document).order_by(Document.created_at, Document.id)
    ).scalars().all()

    for doc in rows:
        if doc.status != "indexed":
            skipped.append((doc.id, f"status:{doc.status}"))
            continue
        path = Path(doc.storage_path) if doc.storage_path else None
        if path is None or not path.exists():
            skipped.append((doc.id, "file_missing"))
            continue
        try:
            chunks = chunk_documents(load_file(path))
        except Exception as exc:  # one bad file never kills the sweep
            skipped.append((doc.id, f"parse_failed:{type(exc).__name__}"))
            continue

        if dry_run:
            backfilled.append((doc.id, len(chunks)))
            continue

        vectors = embedder.embed_documents([c.page_content for c in chunks])
        # replace semantics inside ONE transaction (the store's contract):
        # a crash leaves old or new, never neither; re-runs are idempotent.
        db.execute(
            text("DELETE FROM document_chunks WHERE document_id = :d"),
            {"d": doc.id},
        )
        for i, (chunk, vec) in enumerate(zip(chunks, vectors)):
            db.add(DocumentChunk(
                document_id=doc.id,
                chunk_index=i,
                content=chunk.page_content,
                page=chunk.metadata.get("page"),
                embedding=literal(vec),
                embedding_model=model,
            ))
        record_event(
            db, "chunks_backfilled",
            actor_user_id=None,  # CLI actor
            object_type="document", object_id=doc.id,
            details={"chunks": len(chunks), "via": "backfill"},
        )
        db.commit()
        backfilled.append((doc.id, len(chunks)))

    return {"backfilled": backfilled, "skipped": skipped}
