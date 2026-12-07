# PKM Internal RAG — Architecture Audit & Project Assessment

**Repository:** `Enterprise-Agentic-RAG` · **Branch:** `backend/multi-user`
**Audit date:** 2026-12-07 · **HEAD:** `f893f57` · **Suite:** 497 passed / 3 skipped (compose + CI modes), CI green (test + audit + SAST)
**Scope:** read-only audit of the full tree — app code, frontend, pipelines, Docker/CI, tests, docs. **No files were modified, no migrations run, no infrastructure touched.** Cross-checked against the prior audit (`docs/review/architecture-audit-2026-11-23.md`) with deltas for the pgvector P3–P5 phases (migrations 0006–0008, RLS, the AccessContext seam switch) that landed since.
**Company context assumed:** PKM GmbH & Co. KG, ~35–40 employees, 5–10 concurrent users, own server infrastructure, local LLM inference preferred for cost control. Target architecture (React / FastAPI / Postgres / Qdrant / Redis / Ollama / BGE-M3 / Docling / Langfuse) used as a **reference, not a checklist**.

---

## A. Executive Summary

This is an **unusually well-engineered backend with a minimal frontend and thin operations layer**. The multi-user core — session auth, org/group/private document audiences, a permission-aware retrieval seam, and (since migration 0008) row-level security in Postgres itself — is production-grade and proven by ~500 tests plus mutation testing and live verify scripts. The RAG pipeline is functional but **first-generation**: dense-only retrieval, one hard-coded chunking profile, no reranker, no citation pages, no evaluation harness.

Three facts dominate the assessment:

1. **A vector-store migration is already half-done, by design.** Pinecone is still the running default, but migrations 0006–0008 (`document_chunks` in Postgres + RLS) and the P5 seam switch are complete and CI-green. The remaining P6 (backfill + golden-question gate) and P7 (flip default to pgvector) are *exactly* the steps that also fix several stated requirements — PDF page references in citations, no second stateful system (the Qdrant slot in the target), hybrid retrieval substrate, and operator-local control. **Finishing this migration should precede any new feature work.**
2. **Production is currently blocked by an expired OpenAI key** (`OPENAI_API_KEY` in `.env` — OpenAI returns `expired_secret_key`, verified 2026-12-07 via the free `/v1/models` probe). Chat works end-to-end except for the actual LLM call. This is an operator credential action, not a code defect.
3. **The "simple permissions" requirement is already exceeded, not missing.** The system implements the *more complex* model (org/group/private + group editors) that PKM wants to keep simple for now. Do not remove it — it degrades gracefully: company-wide = everyone sees org docs; admin-only enforcement exists (`/api/admin` + `require_admin`); private docs are simply never created until wanted. The simple model runs *on top* of what exists.

Local LLM inference (Ollama/BGE-M3) is **architecturally close but not implemented**: both LLM and embeddings are hardcoded to OpenAI endpoints with no `base_url` passthrough. The pgvector design already names BGE-M3/Qwen3 as embedding candidates via a planned `embedding_base_url` setting (`docs/pgvector-design.md` §7) — that setting does not exist yet.

---

## B. Existing Architecture Diagram (as implemented)

```mermaid
flowchart TB
    subgraph Client["Browser (same-origin, served by FastAPI)"]
        UI["templates/index.html<br/>static/js/app.js · static/css/style.css<br/>Jinja2 + vanilla JS, no SPA build"]
    end

    subgraph App["FastAPI app (single uvicorn process, non-root container)"]
        subgraph API["Routers — all under /api"]
        R1["routes.py<br/>/api/chat (legacy, ORG_ONLY)<br/>/api/ingest (legacy, org)"]
        R2["auth.py<br/>login · logout · sessions ·<br/>PATCH me · DELETE /api/me"]
        R3["conversations.py<br/>conversations + messages<br/>(chat entrypoint, TX1→TX2)"]
        R4["documents.py<br/>user uploads/list/patch/delete<br/>quotas · IngestGate"]
        R5["groups.py<br/>groups + members (G1.4)"]
        R6["admin.py<br/>/api/admin: users, groups,<br/>documents, purge (require_admin)"]
        end
        SVC["services/: users · sessions ·<br/>conversations · documents · groups ·<br/>access (AccessResolver) · ratelimit ·<br/>audit_events · passwords (argon2id)"]
        subgraph RAG["app/rag — LangGraph"]
        WF["workflow.py: route_question → retrieve_kb →<br/>grade_kb → (generate_from_kb · search_web →<br/>grade_web → rewrite_query) · direct · insufficient"]
        VS["vectorstore.py (dispatcher, P5)<br/>pinecone_retriever · _ContextRetriever"]
        ING["ingestion.py: parse subprocess<br/>(timeout 60s · RLIMIT_AS 1GB · 500 pp ·<br/>2M chars · zip-bomb guard) ·<br/>RecursiveCharacterTextSplitter 900/120"]
        end
    end

    subgraph Data["State"]
        PG[("PostgreSQL 18 + pgvector<br/>pgvector/pgvector:pg18 · named volume<br/>migrations 0001→0008 · RLS on document_chunks<br/>two roles: rag_owner (migrations) / rag_app (runtime)")]
        PC[("Pinecone serverless ← CURRENT default<br/>ns rag-v2 (5 vectors) · ns legacy (27, frozen)<br/>multi-user-test for tests")]
        UP[("uploads/<doc_id>/ stored originals<br/>(server-generated names, host dir)")]
    end

    EXT["OpenAI api.openai.com<br/>gpt-4o-mini (LLM) ·<br/>text-embedding-3-small (1536-d)<br/>⚠ key EXPIRED 2026-12-07"]
    TV["Tavily web search<br/>(ENABLE_WEB_FALLBACK=false, off)"]

    UI -->|"fetch /api/…, cookie sid+csrf"| API
    R3 -->|"TX1: AccessContext(user.id)<br/>commit → graph holds no DB"| WF
    R1 -->|"ORG_ONLY"| WF
    WF -->|"get_retriever(context)"| VS
    VS -->|"Pinecone $in filter<br/>(default until P7 cutover)"| PC
    VS -.->|"PgVectorStore: SQL predicate + RLS<br/>(contract-tested, NOT yet default)"| PG
    WF -->|"ChatOpenAI gpt-4o-mini<br/>(⚠ 401 expired_secret_key)"| EXT
    WF -.->|"off by default"| TV
    R4 -->|"upload → quota lock →<br/>pending row → parse → chunk →<br/>embed → index (synchronous)"| ING
    ING --> VS
    R3 -->|"TX2: persist answer"| PG
    SVC --> PG
    R4 -->|"stored file"| UP
```

Not shown (deliberately): Redis, Qdrant, Ollama, Docling, Langfuse, Celery/queues, reranker, React — **none of these exist in the code**.

---

## C. Technology Stack (actually used)

| Layer | Technology (pinned) | Responsibility | Evidence |
|---|---|---|---|
| Runtime | Python 3.13-slim, uvicorn 0.35.0 | Single ASGI process | `Dockerfile`, `requirements.txt` |
| API | FastAPI 0.147.0, Starlette 1.3.1 | 6 routers under `/api`, Jinja2 UI | `app/main.py` |
| Graph | LangGraph 1.2.13 | 10-node routing/retrieval/grading/generation graph | `app/rag/workflow.py:222-256` |
| LLM | `openai` 3.3.1 via `ChatOpenAI(model="gpt-4o-mini", temperature=0)` | routing, grading, rewriting, generation — one model for all roles | `workflow.py:20-31`, `config.py:40` |
| Embeddings | OpenAI `text-embedding-3-small`, 1536-d | chunk + query embedding | `vectorstore.py:56-59`, `config.py:39` |
| Vectors (default) | Pinecone 7.3.0 serverless, cosine, ns `rag-v2` | dense k-NN k=4, `$in` metadata ACL | `vectorstore.py`, `config.py:24,41` |
| Vectors (staged) | pgvector 0.8.x in Postgres 18 | exact KNN + derived-access SQL + **RLS** (migration 0008) | `migrations/…0006-0008`, `vector_backend.py` |
| RDBMS | PostgreSQL 18, SQLAlchemy 2.1.4, Alembic 1.20.1 | all app data, UUIDv7 PKs, migrations as `rag_owner`, runtime as `rag_app` | `docker-compose.yml`, `app/core/db.py` |
| Auth | argon2-cffi 25.1.0 (argon2id), SHA-256 session token hashes, cookie sid+csrf | session auth, forced-change, throttles | `app/services/passwords.py`, `sessions.py` |
| Parsing | pypdf 6.21.4 (`PyPDFLoader`), python-docx 1.2.0, TextLoader | pdf/txt/md/docx, in a resource-limited subprocess | `ingestion.py:213-225` |
| Chunking | `RecursiveCharacterTextSplitter(chunk_size=900, overlap=120, add_start_index=True)` | fixed, hard-coded | `ingestion.py:251-253` |
| Web search | Tavily 0.2.18 | **off by default** (`ENABLE_WEB_FALLBACK=false`) | `workflow.py:158-163` |
| Tracing | langsmith installed, **OFF by design** (privacy rule) | none active | `.env.example:56-57` |
| UI | Jinja2 template + vanilla ES6 (~630 lines total) | chat page, sidebar, citations-as-titles | `templates/index.html`, `static/js/app.js:79-90` |
| CI | GitHub Actions: pytest on real Postgres 18, pip-audit, Bandit (high), Semgrep (ERROR) | quality/security gates, currently green | `.github/workflows/ci.yml` |

---

## D. Implementation Status

Statuses: **IMPLEMENTED / PARTIALLY IMPLEMENTED / NOT IMPLEMENTED / NEEDS VERIFICATION**.

| Capability | Status | Evidence |
|---|---|---|
| Session auth (argon2id, hashed tokens, csrf, forced-change, throttle) | **IMPLEMENTED** | `app/services/passwords.py`, `sessions.py`, `auth.py`; `tests/test_auth_api.py`, `tests/security/test_authnz_hardening.py` |
| RBAC: `user` / `admin` (+ per-group `editor` via membership rows) | **IMPLEMENTED** (no `super_admin`; design C1 keeps `users.role` CHECK at user/admin) | `app/models/user.py`, `app/api/admin.py:require_admin`, `tests/security/test_last_admin_race.py` |
| Document access enforcement (org/group/private, fail-closed 404s) | **IMPLEMENTED** | `app/services/access.py` (`audiences_for`, `can_read`), resolver recomputed every request |
| Vector-store RLS + least-privilege DB roles | **IMPLEMENTED** (2026-12-07) | migrations 0007/0008; `tests/security/test_document_chunks_rls.py` (33 tests); RED→GREEN probes recorded in `docs/evidence/pgvector-p4b-evidence.md` |
| Vector backend abstraction + contract tests on both backends | **IMPLEMENTED** | `app/rag/vector_backend.py`, `tests/test_vectorstore_contract.py` |
| Seam switch: AccessContext through graph state | **IMPLEMENTED** (P5, 2026-12-07) | `app/rag/state.py`, `workflow.py:82,289`, `vectorstore.py:get_retriever`; evidence `docs/evidence/pgvector-p5-evidence.md` |
| pgvector as *default* store | **NOT IMPLEMENTED** (P6/P7 pending: backfill + ≥20-question golden gate, then flip) | `docs/pgvector-design.md` §8.2 steps 6–7 |
| Upload: validation, quotas, races, symlink safety | **IMPLEMENTED** | `app/api/documents.py` (quota `FOR UPDATE`, 413/409/429), `tests/security/test_upload_quota_race.py`, `tests/test_user_upload_storage_rules.py` |
| Parse isolation (subprocess, caps) | **IMPLEMENTED** (Linux `RLIMIT_AS`; degrades with warning on Windows) | `ingestion.py:64-148`, `tests/security/test_upload_pipeline.py` |
| Chunking strategy | **IMPLEMENTED** (single hard-coded profile, no language awareness) | `ingestion.py:251-253` |
| PDF page metadata stored | **PARTIALLY IMPLEMENTED** — stored per chunk on **pgvector only**; Pinecone path drops it; citations never include page | `vector_backend.py:276,234`; `workflow.py:185-193` |
| Citations | **PARTIALLY IMPLEMENTED** — title-only, no page/doc_id/date, no validation | `workflow.py:185-193`; TX2 date enrichment designed, absent (`backend-design.md:1454` vs `conversations.py:313-333`) |
| Conversation history (list, view, ownership) | **IMPLEMENTED** (owner-only, FK cascades) | `conversations.py`, `tests/test_conversations_api.py` |
| Multi-turn context fed to the model | **NOT IMPLEMENTED** — deliberate (D19; history never enters the graph) | `workflow.py:289-311` |
| Feedback | **PARTIALLY IMPLEMENTED** — table + unique constraint + migration exist; **no endpoint** | `models/message_feedback.py`, migration `0003:61-72`; no route |
| Reranking | **NOT IMPLEMENTED** (zero matches for rerank/BGE/Cohere) | — |
| Hybrid (dense+sparse) retrieval | **NOT IMPLEMENTED** — substrate exists on pgvector (`generated` tsvector column, migration 0006), gated OFF | `pgvector-design.md` §6 |
| Query rewriting | **PARTIALLY IMPLEMENTED** — fires only on the *web* path, max 1 retry | `workflow.py:158-175`, `max_retries=1` |
| Caching (any kind) | **NOT IMPLEMENTED** — `no-store` headers, in-memory rate limiter only; no Redis | `conversations.py:68-69`, `ratelimit.py:6` |
| Background workers/queues | **NOT IMPLEMENTED** — ingest synchronous in-request; sweeps are manual CLIs | `ingestion.py:228-247`; `cli.py:299-328` |
| Document versioning (C6/Part B) | **NOT IMPLEMENTED** (G2 Part B, not started) | `backend-design.md` §A14.5 |
| Audit logging (admin ops, content-free) | **IMPLEMENTED** | `audit_events` + `record_event` |
| Prompt-injection defenses | **PARTIALLY IMPLEMENTED** — web content fenced (`<<<UNTRUSTED WEB CONTENT>>>` + data-not-instructions); **KB context not fenced** | `workflow.py:145-155` vs `:179-184` |
| Observability (metrics, tracing UI) | **NOT IMPLEMENTED** — logs only (class-only per privacy rule) | `backend-design.md` D13 |
| Backup/restore as an operational process | **NOT IMPLEMENTED** (only the one-time image-swap runbook + design intent "pg_dump as rag_owner") | `pgvector-design.md:692-693` |
| Admin UI | **NOT IMPLEMENTED** — admin surface is REST + CLI only | `templates/` holds one chat page |
| Document download / PDF page viewer endpoint | **NEEDS VERIFICATION** | citations are titles only; no download route found in `documents.py` — requires a targeted check |
| Evaluation framework for retrieval quality | **NOT IMPLEMENTED** (golden-question gate designed, not built) | `pgvector-design.md` §8.2 P6 |
| Frontend: conversation history, feedback UI, admin | **PARTIALLY IMPLEMENTED** — chat + citations-as-titles + sidebar; no feedback UI, no admin UI | `static/js/app.js` |

---

## E. RAG Pipeline Assessment (actual end-to-end flow)

**Ingestion** (synchronous, in-request):

1. **Validation** — extension allow-list {pdf, txt, md, docx} + **content-vs-extension magic check** (415), UTF-8/NUL streaming validation for text, per-file 25 MB mid-stream cap (413), hourly upload rate (10/h → 429), quotas under `FOR UPDATE` row locks (409), staging-file rename, all rows `pending` first. (`documents.py:145-190`, `ingestion.py:20-60`) — *strong; races tested red-first.*
2. **Parsing** — subprocess with Pipe; 60 s deadline poll-kill; `RLIMIT_AS` 1 GB (Linux); caps 500 pages / 2 M chars / 200 MB uncompressed docx (zip-bomb guard checked *before* extraction). PyPDFLoader keeps `page` metadata; docx flattened to one document. Failure = 422 generic, class-only logs. (`ingestion.py:64-225`) — *strong.*
3. **Cleaning** — **none**. Raw extracted text goes to the splitter.
4. **Chunking** — `RecursiveCharacterTextSplitter(900/120, add_start_index)`, default (English-oriented) separators, hard-coded. No heading/layout awareness, no table handling, no German sentence logic. — *weakest link for PKM content.*
5. **Embedding** — OpenAI `text-embedding-3-small`, batched per document, 1536-d.
6. **Indexing** — Pinecone (default): sha256 doc-scoped chunk ids, `read_access` tokens stamped, replace = delete-by-doc_id-then-add. pgvector: same semantics in **one transaction**, `page` column persisted, RLS-checked. — *correct and tested on both.*

**Query** (per message send):

7. **TX1** — conversation/message row written, `AccessContext(user.id)` built, commit (no DB held across the graph — pool-discipline tested).
8. **Route** — LLM #1 (json mode): kb vs direct.
9. **Retrieve** — top_k=4 dense k-NN, ACL-filtered server-side (Pinecone `$in` from live memberships, or pgvector SQL predicate **+ RLS**).
10. **Grade** — LLM #2: good/weak. Weak + web-off → **insufficient** (honest refusal). Weak + web-on → Tavily → grade → maybe rewrite (LLM) → loop once.
11. **Generate** — LLM #3, grounded to the KB context ("Answer ONLY from…"), temperature 0.
12. **Citations** — built from retrieved docs' `source` metadata: **title only**, deduped. No page, no doc_id, no validation against the answer, no dates. TX2 persists message + citations + trace + tokens + duration.

**Bottlenecks & quality risks, in order of impact for PKM content:**

- **Dense-only + k=4 + no rerank + 900-char chunks**: product model numbers (exact alphanumeric tokens) and tables are notoriously weak under pure dense retrieval; hybrid (sparse+dense) or at minimum a keyword path is the standard fix. The pgvector substrate already exists (`generated` tsvector, design §6) but is OFF.
- **Page references missing end-to-end on the current default** (Pinecone drops `page`; the citation builder ignores it anyway). Two concrete fixes land with P7: pgvector keeps the column, and the citation builder needs a small change to include it.
- **No evaluation harness** — nothing measures whether retrieval is *good*. The designed golden-question gate (≥20 questions with known source documents) is the cheapest possible start and is a precondition for cutover.
- **Latency**: 2–3 sequential LLM round-trips per question (router, grader, generator) with gpt-4o-mini — acceptable at this scale, but every question costs 3 calls, which matters for cost and for the local-inference goal.
- **Multilingual**: no language awareness anywhere. text-embedding-3-small handles German adequately; the chunk splitter's default separators are English-centric (acceptable for German prose, weak on §-numbered policies and compound headings). The design reserves a 'german' tsvector experiment — nothing built.

---

## F. Security Assessment

**Protections present (verified, tested):**

- **Auth**: argon2id password hashing with optional pepper; sessions stored as SHA-256 **token hashes** (DB theft ≠ session replay); HttpOnly cookies `sid`+`csrf` (double-submit), `COOKIE_SECURE` configurable; forced password change gate on every authed route; login throttling + per-user chat and upload rate limits; last-admin guard with `FOR UPDATE` row locks on every demote/disable/delete path (race-tested 20/20 and 60/60). (`app/services/passwords.py`, `sessions.py`, `ratelimit.py`, `test_last_admin_race.py`)
- **Authorization**: server-side `AccessResolver` recomputed per request; strict prefixed tokens; outside-audience → 404 never 403; admins have **no implicit group/private access** (proven by full-chat-path tests); group writes editor-only; sharing a private doc = approved COPY flow (design, Part B pending).
- **Defense in depth on chunks**: since migration 0008, even a forgotten `WHERE` in SQL cannot cross audiences — RLS policies with active-user checks; the admin-overreach hole found by review was fixed (migrations 0007→0008, RED→GREEN probes recorded).
- **Privacy**: question/answer text never in logs/audit (class-only logging, `hide_parameters=True` on the engine — behaviorally tested); admins never see private filenames/content (listings + k≥5 aggregate suppression tested); deletion is GDPR-shaped (owner delete, purge, anonymized audit rows, org docs ownerless).
- **Upload hardening**: content-based type checks, NUL/control-char filename rejection, server-generated storage names, symlink refusal, single-file deletes only, zip-bomb guard, parser sandbox. A past destructive incident led to a hard "no recursive deletes" rule enforced across scripts (`CLAUDE.md`, mutation-harness `_lib.sh`).
- **Audit trail**: every admin operation + chat failures recorded content-free.
- **SAST/SCA in CI**: Bandit (high), Semgrep (ERROR), pip-audit — green.

**Gaps / vulnerabilities (ordered):**

1. **P0 — operational**: expired OpenAI key = the assistant is down for real use. Also: the key sits in a repo-mounted `.env` that the Docker bind mount places inside the container — keep `.env` out of any archive/backup of the tree.
2. **P1 — in-process rate limiter**: restart wipes rate-limit/throttle state; more than one app process would silently split limiter state. Fine for one container, wrong for two.
3. **P1 — no TLS story in-repo**: `COOKIE_SECURE=false` default for local dev; production must terminate TLS at a proxy and set `COOKIE_SECURE=true` — convention, not enforced anywhere.
4. **P2 — KB content is not injection-fenced** in the generation prompt (only web content is). A malicious internal document could try to steer the generator. Cheap fix: reuse the existing fence pattern for retrieved KB context.
5. **P2 — no account-level lockout** (window throttle exists), no SSO. Acceptable for 35–40 employees behind VPN; revisit if exposed wider.
6. **P2 — legacy routes** (`/api/chat`, `/api/ingest`) remain open (key-gated, org-only). Scheduled for removal (B9/P7-era); should not face the internet until removed.
7. **P3 — audit_events table grows unbounded**; no retention job (the need is real but unbuilt — a decorative retention setting was deliberately removed in H7).

**Cache permission isolation**: N/A — no cache exists to isolate (`no-store` on all conversation responses is the *correct* default until a cache exists). **Qdrant filtering**: N/A — Qdrant is not used; its analog (Pinecone `$in` now, pgvector SQL+RLS after P7) is enforced and tested. **Conversation isolation**: verified — owner-only reads (FK-scoped queries + tests), cascade deletes, feedback table keyed `(message_id, user_id)` unique.

---

## G. Performance & Infrastructure Assessment

For **5–10 concurrent users / 35–40 employees**, the current footprint is *adequate with headroom*, with three caveats:

- **CPU/RAM**: the app is a single small container (LLM/embeddings remote; parse subprocess capped at 1 GB); Postgres with pgvector at this corpus scale (even 100 k chunks ≈ 0.6 GB embeddings per design §9 sizing) is trivial. **No GPU is needed** while inference stays API-based. Moving inference local (Ollama) changes the hardware conversation — see J.
- **Concurrency**: single uvicorn process; `IngestGate` = 2 concurrent parses (a 25 MB PDF parse is seconds, inside the request). Fine at this scale; worst case is several simultaneous large uploads queuing behind the gate.
- **Pool**: SQLAlchemy defaults (5 + overflow 10) with pool-discipline tests (zero connections held across LLM calls) — proven sufficient.
- **Pinecone**: serverless, scales trivially; the argument for pgvector is control/locality, not performance. Exact KNN on pgvector at this scale is single-digit-to-tens of milliseconds; the design's HNSW decision rule (~150 ms p95 budget) is far away.
- **No Redis needed today.** The only Redis candidates are the rate limiter (single process → in-memory is correct) and background jobs (none exist). Adding Redis now would be an unjustified microservice.
- **Missing operations, not capacity**: no backup automation, no monitoring/metrics, no log aggregation. Minimum honest set: nightly `pg_dump` + `uploads/` rsync + restore drill, uptime probe on `/api/health`, disk watch on the pgvector volume.

---

## H. Comparison with Target Architecture

| Component | Current Implementation | Target Recommendation | Gap | Priority |
|---|---|---|---|---|
| Frontend | Jinja2 + vanilla JS single page | React SPA | Functional gap: no feedback, admin, page viewer | **P2** (build only after APIs exist) |
| Backend | FastAPI modular monolith, layered api/services/rag/core | FastAPI modular monolith | **None — already the target shape** | — |
| App data DB | Postgres 18 + Alembic, RLS, two-role split | PostgreSQL | **None** | — |
| Vector store | Pinecone (default) + pgvector (staged, contract-tested, RLS) | Qdrant *or* local vector engine | Different engine, same role; **pgvector path already built and superior for PKM goals** (no second stateful system, SQL ACL + RLS) | **P1** — finish P6/P7 instead of introducing Qdrant |
| Sparse/hybrid | tsvector column exists, OFF; no BM25/sparse engine | Hybrid dense+sparse | Substrate present; hybrid query path unbuilt | **P2** (after cutover) |
| Caching | None (no-store) | Redis caching | No measurable need at 5–10 users yet; rate-limit store is the only real candidate | **P3** |
| Background jobs | None; synchronous ingest + gate + manual sweeps | Ingestion workers | Real gap as corpus grows; parse subprocess already isolated → worker extraction is mechanical | **P2** |
| LLM serving | OpenAI gpt-4o-mini, no `base_url` | Ollama local | `base_url` passthrough (~2 lines) + model choice + eval | **P1** (cost control; decide model first) |
| Embeddings | OpenAI text-embedding-3-small (1536), dimension-locked column | BGE-M3 (1024-d, dense+sparse, strong DE) | `embedding_base_url` designed but absent; model change needs the §7 dual-column procedure; golden gate first | **P2** (after cutover + eval) |
| Reranker | None | BGE Reranker V2 M3 *if appropriate* | Absent; justify by measurement on the golden set — at k=4 with good hybrid, often unnecessary | **P3** (measure first) |
| Parsing | pypdf/python-docx, no layout awareness, no OCR | Docling + OCR | Real gap for scanned/table-heavy PDFs; Docling also gives layout-aware chunking | **P2** (when corpus contains scans/tables) |
| Query rewriting | Web-path only, 1 retry | "Where beneficial" | Rewrite-on-weak-KB is a cheap experiment behind the existing node | **P3** |
| Grounded generation + validated citations | Grounded prompt exists; citations title-only, unvalidated, no pages | Validated citations with page refs | Citation builder must include doc_id+page (pgvector stores page); validate cited ids ⊆ retrieved | **P1** |
| Document versioning | Not implemented (replace semantics exist at chunk level) | Versioning + reindex | G2 Part B scope | **P2** |
| RBAC | user/admin (+group editors), enforced server-side + RLS | employee/admin(/super_admin) | **Ahead of target**; super_admin adds nothing at 35–40 people | — |
| Doc access scopes | org / group / private | company-wide / admin-only | Ahead of target; org+admin-only emerge by not creating private/group docs | — |
| Prompt injection | Web fenced; KB not fenced; graders json-mode | Grounded generation | KB fence + citation validation | **P2** |
| LLM observability | LangSmith off by privacy rule; logs class-only | Langfuse | Self-hostable, metadata-only config possible — needs a privacy-policy decision | **P3** (decide policy first) |
| Evaluation | None | Automated RAG eval | The designed golden-question gate *is* this, at minimum cost | **P1** (gates the cutover anyway) |
| Backups | None operational | Backup/recovery strategy | pg_dump cron + uploads rsync + one restore drill | **P1** |
| Monitoring | Health endpoint + logs | Infra monitoring "when appropriate" | Uptime probe + disk/volume watch suffices initially | **P2** |
| Future integrations (PIM/SAGE/Product API) | Nothing built | Eventual | Clean seam exists (`app/services/`); nothing to undo | **P3** |

---

## I. Recommended Implementation Roadmap (incremental, preserves what works)

**Stage 0 — unblock operations (days)**

1. Replace the expired `OPENAI_API_KEY` in `.env`; re-run `bash scripts/verify/b2.sh` and `bash scripts/verify/g1.sh` (expected 0 FAIL; LLM spend disclosed). This closes P5.6.
2. Minimum ops floor: nightly `pg_dump -U rag_owner` of `rag`, rsync of `uploads/`, one restore drill, uptime probe on `/api/health`, disk watch on the pgvector volume. (P1, ~1 day, no new services.)

**Stage 1 — finish the vector migration already paid for (≈1–2 weeks of the existing plan)**

3. P6: backfill (`uploads/` → re-chunk → re-embed into `document_chunks`) + build the **golden-question gate** (≥20 questions, known expected source, recorded in `docs/evidence/pgvector-golden.md`). First retrieval evaluation; precondition for cutover.
4. P7: flip `vector_store: "pgvector"`; keep Pinecone code as rollback; then P10 removal of the Pinecone adapter/dependencies/namespaces. This resolves the Qdrant-vs-Pinecone fork with the option already owned.
5. **Citations with pages + validation** (small, rides on P7): citation builder reads `doc_id`+`page` from pgvector chunk rows; validate cited ids ⊆ retrieved set; optionally add the designed TX2 date enrichment. Delivers the "relevant PDF pages" requirement at the API level; a page-viewer endpoint (serve stored file bytes) is the frontend follow-up.

**Stage 2 — retrieval quality for German product content (2–3 weeks)**

6. Hybrid retrieval on pgvector: dense KNN + `tsvector` 'simple' vs 'german' evaluation on the golden set (design §6 fusion formula already specified); enable behind the OFF flag only if nDCG@4 improves. Also the correct answer for model-number queries.
7. **Local inference path**: add `openai_base_url` to the LLM client + the designed `embedding_base_url` setting; evaluate Ollama-hosted models against gpt-4o-mini on the golden set; evaluate BGE-M3 embeddings via the §7 dual-column procedure (M > 2000 dims → halfvec note already in the design). Adopt only what wins on the eval.
8. **Docling pilot** for scanned/table-heavy documents, replacing loaders per-type behind the existing `load_file` seam; OCR only where the corpus demands it. Keep pypdf for clean digital PDFs if faster.

**Stage 3 — production reliability (parallel with Stage 2)**

9. Feedback endpoint (`POST /api/messages/{id}/feedback`) — table and constraints already exist; wire up/down + comment; surface counts to admins (content-free).
10. Ingest worker extraction: move parse+embed out of the request into a single background worker (parse subprocess + `IngestGate` + status machine already implement ~80% of the semantics; a simple worker polling `pending` rows is enough — no Celery at this size). UI then gets true async status.
11. KB-context injection fence in the generation prompt (reuse the web fence); then remove the legacy `/api/chat`+`/api/ingest` routes (the scheduled B9 commit).
12. Frontend second iteration (only after 9–10): feedback buttons, ingestion status, admin screens against the existing REST/CLI surface, page-viewer for cited PDFs.

**Stage 4 — only with measured justification**: reranker, semantic/response caching, Redis rate-limit store (if ever >1 app process), Langfuse (after a privacy decision), SSO, PKM Product API/PIM/SAGE integrations via a new `app/services/integrations/` module.

---

## J. Final Architecture Recommendation (post-improvements, still lightweight)

```mermaid
flowchart LR
    subgraph Host["One Docker host (PKM server), docker compose"]
        UI2["React SPA (built)<br/>served by FastAPI or nginx"]
        API2["FastAPI modular monolith<br/>api / services / rag / integrations"]
        WK["ingest worker (loop, same image)<br/>pending → parse(Docling/pypdf) → chunk → embed"]
        PG2[("PostgreSQL 18 + pgvector<br/>app data · document_chunks (vector+tsvector)<br/>RLS · nightly pg_dump")]
        OL["Ollama container (GPU or CPU)<br/>instruct model · BGE-M3 embeddings<br/>(only if eval wins)"]
        UP2[("uploads/ originals")]
        BAK["nightly pg_dump + uploads rsync"]
    end
    UI2 --> API2
    API2 -->|"TX1 context → graph"| API2
    API2 --> WK
    WK --> PG2
    API2 -->|"dense + sparse hybrid (measured)"| PG2
    API2 -.->|base_url| OL
    WK -.-> OL
    PG2 --> BAK
```

Deliberately **not** in the picture: Redis, Qdrant, Celery, microservices, a second vector vendor, Langfuse (until the privacy policy decision), semantic caching. Each has a concrete re-entry criterion in §I/§H.

---

## Closing Assessments

### 1. Overall project maturity: **7 / 10**

- **Security & correctness (9/10)**: argon2id, hashed session tokens, fail-closed ACL at *two* layers (app resolver + Postgres RLS), race conditions actually tested red-first, content-free audit trail, SAST/SCA in CI, ~500 tests with an evidence culture unusual for a project this size. Deductions: expired operational key, TLS/proxy conventions unenforced, legacy routes still exposed.
- **RAG quality (5/10)**: works end-to-end but first-generation — dense-only, no eval, title-only citations without pages, single chunking profile, no language awareness. The mid-flight migration fixes the substrate; quality work starts after.
- **Operations (4/10)**: single container + compose is right-sized, but no backups, no monitoring, no worker separation, no eval harness in CI.
- **Frontend (3/10)**: functional chat demo; no admin, no feedback, no page viewer — but all the APIs behind those either exist or are small.
- **Engineering discipline (10/10)**: pinned deps, hermetic tests on real Postgres, migration discipline, evidence files for every security change, runbooks. This is the strongest dimension and the reason the 7 is trustworthy.

### 2. Top 5 issues to address first

1. **Expired OpenAI API key** — the assistant cannot answer anything until replaced; then re-run `b2.sh`/`g1.sh` to close P5.6.
2. **No backup/recovery process** — the entire knowledge base lives in one volume + `uploads/` with no dumps. One day of work removes a company-knowledge loss risk.
3. **Finish the pgvector cutover (P6 golden gate → P7 flip)** — unblocks citations-with-pages, hybrid retrieval, local embeddings, and removes a paid external dependency; all prerequisite code is already merged and tested.
4. **Citations lack pages/doc validation** — a stated product requirement, currently title-only; small fix riding on (3).
5. **Synchronous in-request ingestion** — a large PDF upload occupies a request thread behind a 2-slot gate; extract to one background worker before the corpus grows.

### 3. Top 5 things already implemented well

1. **Permission enforcement with genuine defense in depth** — server-derived audiences recomputed per request, fail-closed 404s, plus Postgres RLS on chunks with active-user checks and the admin-overreach hole *found and fixed through review* (migrations 0007→0008).
2. **The test and evidence culture** — 497 tests on a real Postgres 18 service (both compose and CI modes), red-first race/concurrency tests, mutation testing with zero survivors, live verify scripts with exact-vector-id Pinecone guards.
3. **Upload/parse hardening** — content-based type checks, zip-bomb and resource-limited parse subprocess, quota row locks proven by concurrent-thread tests, symlink-safe deletes.
4. **Privacy engineering** — no Q/A text in logs/audit/exceptions (behaviorally tested, `hide_parameters`), admin never sees private filenames/content, token-hash sessions, GDPR-shaped deletion.
5. **The backend-agnostic vector seam (P5)** — one `VectorStore` protocol, two fully contract-tested implementations, AccessContext as the only thing crossing the seam; this makes the Qdrant-vs-pgvector question a non-event and future engine swaps cheap.

### 4. Next 3 implementation milestones

1. **M1 — Operations floor** (days): new OpenAI key + verify-script closure; nightly `pg_dump` + `uploads/` backup + restore drill; uptime probe.
2. **M2 — pgvector cutover with the golden gate** (per the existing P6→P7→P10 plan): first real retrieval evaluation, citations gain `doc_id`+`page`+validation, Pinecone removed. Exit criterion: ≥20/20 golden questions hit their expected document in top-4.
3. **M3 — Retrieval quality for PKM content**: hybrid dense+sparse ('simple' vs 'german' measured), local-inference switch (`base_url` → Ollama + BGE-M3 candidates) adopted only where the golden set shows parity or better, Docling pilot for tables/scans, feedback endpoint shipped.

### 5. Questions requiring architectural decisions

1. **Inference locality**: Is local LLM inference a hard requirement (sovereignty/cost) or a preference? If hard: which Ollama model class is acceptable for German+English grounded Q&A, and is there a GPU on the PKM server? (Decides Stage-2 sizing; the code change is trivial — the eval is not.)
2. **Embeddings switch**: keep `text-embedding-3-small` for the cutover (dimension 1536 already locked in the column) and evaluate BGE-M3 afterwards via the dual-column procedure — or evaluate before cutover? (Recommendation: cut over at 1536, evaluate after; the §7 procedure makes the second migration cheap.)
3. **Langfuse vs privacy rule**: the project rule forbids Q/A text in third-party systems and logs. Langfuse self-hosted can comply if configured to metadata-only — is LLM observability wanted at that configuration level, or is class-only logging acceptable for now?
4. **Legacy routes**: remove `/api/chat` + `/api/ingest` at the P7 cutover commit (earlier than the planned B9), or keep them until a client migrates? (Org-only and key-gated, but every remaining route is attack surface.)
5. **Super_admin**: recommended **not** to add it at 35–40 employees — `admin` + the existing last-admin guard covers recovery. Break-glass anyway?
6. **Qdrant or pgvector?** Recommendation: pgvector (already built, RLS-integrated, one fewer stateful system, scale far below where Qdrant's overhead pays off) — but the target document lists Qdrant, so this should be an explicit decision, not a default.
7. **Corpus composition**: what fraction of PKM documents are scanned PDFs or table-heavy technical sheets? (Decides whether Docling/OCR enters Stage 2 or stays deferred, and whether the 900/120 chunk profile needs a layout-aware replacement first.)

**Verification gaps (couldn't confirm from source)**: whether a document-download/page-serving endpoint exists for authorized users (affects the page-viewer milestone); the production TLS/proxy arrangement (outside the repo); the exact contents of `uploads/` (operator data — reported, never inspected, per project rules).
