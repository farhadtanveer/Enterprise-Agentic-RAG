import hashlib
import logging
import time
from pinecone import Pinecone , ServerlessSpec
from pinecone.exceptions import NotFoundException
from langchain_openai import OpenAIEmbeddings
from langchain_pinecone import PineconeVectorStore
from app.core.config import get_settings

settings = get_settings()
logger = logging.getLogger(__name__)


_embeddings = None
_vectorstore = None


EMBEDDING_DIMENSIONS = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
    "all-minilm-l6-v2": 384,
}



def get_embedding_dimension(model_name: str | None = None) -> int:
    name = (model_name or settings.embedding_model or "").strip()
    if not name:
        raise RuntimeError("Embedding model is not configured")

    normalized = name.lower()
    if normalized in EMBEDDING_DIMENSIONS:
        return EMBEDDING_DIMENSIONS[normalized]
    if "text-embedding-3-small" in normalized:
        return 1536
    if "text-embedding-3-large" in normalized:
        return 3072
    if "text-embedding-ada-002" in normalized:
        return 1536
    if "all-minilm" in normalized:
        return 384

    raise ValueError(
        f"Unsupported embedding model '{model_name or settings.embedding_model}' for Pinecone. "
        "Add the matching dimension to EMBEDDING_DIMENSIONS."
    )



def get_embeddings():
    global _embeddings
    if _embeddings is None:
        if not settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is missing")
        _embeddings = OpenAIEmbeddings(
            model=settings.embedding_model,
            api_key=settings.openai_api_key,
        )
    return _embeddings




def ensure_index():
    if not settings.pinecone_api_key:
        raise RuntimeError("PINECONE_API_KEY is missing")

    desired_dimension = get_embedding_dimension()
    pc = Pinecone(api_key=settings.pinecone_api_key)
    names = [x["name"] for x in pc.list_indexes()]

    if settings.pinecone_index_name in names:
        index_info = pc.describe_index(settings.pinecone_index_name)
        current_dimension = getattr(index_info, "dimension", None)
        if current_dimension is None and isinstance(index_info, dict):
            current_dimension = index_info.get("dimension")

        if current_dimension is not None and current_dimension != desired_dimension:
            # Never delete existing data automatically. Fail loudly instead.
            raise RuntimeError(
                f"Pinecone index '{settings.pinecone_index_name}' has dimension {current_dimension}, "
                f"but embedding model '{settings.embedding_model}' requires {desired_dimension}. "
                "Existing vectors were NOT touched. Fix EMBEDDING_MODEL, or manually delete the "
                "index (Pinecone console or pc.delete_index) and re-run ingestion."
            )

    if settings.pinecone_index_name not in [x["name"] for x in pc.list_indexes()]:
        pc.create_index(
            name=settings.pinecone_index_name,
            dimension=desired_dimension,
            metric="cosine",
            spec=ServerlessSpec(cloud="aws", region="us-east-1"),
        )
        deadline = time.monotonic() + settings.index_ready_timeout_seconds
        while not pc.describe_index(settings.pinecone_index_name).status["ready"]:
            if time.monotonic() > deadline:
                raise RuntimeError(
                    f"Pinecone index '{settings.pinecone_index_name}' not ready after "
                    f"{settings.index_ready_timeout_seconds}s"
                )
            time.sleep(1)

    return pc.Index(settings.pinecone_index_name)





def get_vectorstore():
    global _vectorstore
    if _vectorstore is None:
        index = ensure_index()
        _vectorstore = PineconeVectorStore(
            index=index,
            embedding=get_embeddings(),
            namespace=settings.pinecone_namespace,
        )
    return _vectorstore



def pinecone_retriever(filter: dict):
    """The LEGACY Pinecone retriever path (the $in-dict world — dies at P10
    with the adapter; P5 renamed it so get_retriever could become the
    context-shaped seam). The filter uses Pinecone array semantics:
    ``read_access`` is per-vector ``["org"]`` or ``[<owner_id>]``, and
    ``$in`` matches if ANY element matches — i.e. exactly
    ``scope == org OR owner == me``.
    """
    if not filter:
        raise ValueError(
            "pinecone_retriever requires a server-built ACL filter (§A7) — "
            "unfiltered retrieval is not a code path this application has."
        )
    return get_vectorstore().as_retriever(search_kwargs={"k": settings.top_k, "filter": filter})


class _ContextRetriever:
    """The pgvector leg's retriever shim (§2.3): the graph's seam shape
    stays ``get_retriever(context).invoke(query)``; on pgvector the invoke
    IS the store's audience-filtered search (audiences derived in SQL,
    enforced again by row-level security)."""

    def __init__(self, store, context):
        self._store = store
        self._context = context

    def invoke(self, query: str):
        return self._store.search(query, context=self._context)


def get_retriever(context):
    """Retriever under the caller's AccessContext (P5 seam switch, §2.3;
    B4's filter-REQUIRED rule carries over — §A7: "there is no code path
    where retrieval runs unfiltered", and the context IS the filter's
    source now). Dispatches over the configured backend: the Pinecone
    adapter renders its $in dict internally (``filter_for`` — its own
    short resolver session per user-context search); pgvector derives the
    audiences in SQL behind the shim.

    None, an empty value, or the OLD dict shape are REFUSED: a filter dict
    at this seam means a caller that bypassed the context contract, and
    silently honoring it would be a hole, not a compatibility feature."""
    from app.rag.vector_backend import PgVectorStore, get_vector_store_backend
    from app.services.access import AccessContext

    if not isinstance(context, AccessContext):
        raise ValueError(
            "get_retriever requires a server-built AccessContext (§A7) — "
            "unfiltered retrieval is not a code path this application has."
        )
    backend = get_vector_store_backend()
    if isinstance(backend, PgVectorStore):
        return _ContextRetriever(backend, context)
    return pinecone_retriever(backend.filter_for(context))



def _chunk_id(doc_id: str, chunk) -> str:
    # Deterministic, DOC-SCOPED (M2 follow-up, §A7): re-ingesting unchanged
    # content upserts over itself; two users uploading the same filename can
    # never collide or delete each other's chunks. start_index disambiguates
    # repeated chunks within one document.
    start = str(chunk.metadata.get("start_index", ""))
    return hashlib.sha256(
        f"{doc_id}\x00{start}\x00{chunk.page_content}".encode("utf-8")
    ).hexdigest()


def _pinecone_add_documents(chunks, *, doc_id: str, scope: str, owner_id: str | None,
                            source_name: str, group_id: str | None = None):
    """The LEGACY Pinecone indexing body (dies at P10 with the adapter):
    attach the ACL metadata scheme (§A14.1, G1.2) and index the document's
    chunks. read_access tokens are STRICTLY prefixed (DECISION #9 — rag-v2
    verified to hold zero bare-UUID vectors on 2026-11-12):
    org → ["org"], private → ["user:<owner>"], group → ["group:<group>"].

    Replace semantics per DOCUMENT: wipe this doc_id's vectors before
    adding, so a changed re-upload never leaves stale chunks behind —
    delete-by-doc_id can never touch another document's chunks.
    """
    store = get_vectorstore()
    doc_id = str(doc_id)
    if scope == "org":
        read_access = ["org"]
    elif scope == "group":
        if not group_id:
            raise ValueError("group-scope documents require group_id")
        read_access = [f"group:{group_id}"]
    else:
        if not owner_id:
            raise ValueError("private documents require owner_id")
        read_access = [f"user:{owner_id}"]
    for chunk in chunks:
        chunk.metadata.update(
            doc_id=doc_id,
            scope=scope,
            read_access=read_access,
            source=source_name,  # display name — drives citation titles
        )
        if owner_id:
            # Pinecone metadata REJECTS null values (found live, 2026-11-05:
            # every org ingest 400'd on owner_id=None). Org docs omit the key
            # entirely — D16 ownerlessness lives in Postgres' CHECK; access
            # control rides on read_access, never on owner_id.
            chunk.metadata["owner_id"] = str(owner_id)
    try:
        store.index.delete(
            filter={"doc_id": {"$eq": doc_id}},
            namespace=settings.pinecone_namespace,
        )
    except NotFoundException:
        # Pinecone 404s a delete-by-filter against a namespace that has no
        # vectors yet (found live, 2026-11-05: the FIRST ingest into a fresh
        # namespace would crash). Nothing to delete — the replace step is a
        # no-op by definition.
        logger.info("no existing vectors for doc %s (empty namespace) — replace delete skipped", doc_id)
    ids = [_chunk_id(doc_id, c) for c in chunks]
    return store.add_documents(chunks, ids=ids)


def add_documents(chunks, *, doc_id: str, scope: str, owner_id: str | None, source_name: str,
                  group_id: str | None = None, context=None):
    """Dispatch to the configured backend's add_chunks (P5 seam switch,
    §2.3; the P4 Protocol carries the actor as ``context`` — the Pinecone
    adapter ignores it, pgvector enforces the RLS write policy with it).
    Returns the CHUNK COUNT (the legacy ids-list return was dead — the
    routes report len(chunks)).

    TRANSITIONAL (declared in both commits): ``context`` defaults to None
    until P5.3 makes every caller name its actor — then the default is
    removed and the kwarg is required, exactly like the Protocol."""
    from app.rag.vector_backend import get_vector_store_backend

    backend = get_vector_store_backend()
    return backend.add_chunks(
        list(chunks), doc_id=doc_id, scope=scope, owner_id=owner_id,
        source_name=source_name, group_id=group_id, context=context,
    )


def _pinecone_delete_document_vectors(doc_id: str) -> None:
    """The LEGACY Pinecone delete body (dies at P10): idempotent
    delete-by-doc_id (§A9.1: vectors first, rows last — a Pinecone outage
    leaves the retry safe to repeat)."""
    try:
        get_vectorstore().index.delete(
            filter={"doc_id": {"$eq": str(doc_id)}},
            namespace=settings.pinecone_namespace,
        )
    except NotFoundException:
        logger.info("no vectors for doc %s (empty/unknown namespace) — delete is a no-op", doc_id)


def delete_document_vectors(doc_id: str, *, context=None) -> None:
    """Dispatch to the configured backend's delete_document (P5 seam
    switch, §2.3; the P4 Protocol carries the actor as ``context``).
    TRANSITIONAL default None until P5.3 (declared)."""
    from app.rag.vector_backend import get_vector_store_backend

    backend = get_vector_store_backend()
    backend.delete_document(doc_id, context=context)