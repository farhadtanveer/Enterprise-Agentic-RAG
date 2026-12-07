Read CLAUDE.md and docs/PROGRESS.md first and obey them. Scope: P6 ONLY
(docs/pgvector-design.md §8.1, §8.2 step 6, §11 items 1/5, DECISION #10) —
the backfill job + the golden-question gate. NO schema changes (migration
0008 is head), NO graph/LLM work (P6 spends ZERO LLM calls — every
budgeted call is an EMBEDDING, disclosed per step). Pinecone stays the
DEFAULT backend for the PRODUCT; the cutover flip is P7 on Farhad's go.
Never run docker compose down -v or touch volumes; uploads/ is operator
data — never deleted, never inspected beyond file presence.

DECISIONS (Farhad, 2026-12-07 — these override the draft's §P6.2/P6.3
environment choices where they differ):

1. **Synthetic golden corpus only, in an ISOLATED SCRATCH DATABASE.**
   The gate corpus = the two existing sample-KB documents
   (company_it_handbook.md, service_desk_runbook.md — their uploads/ files
   are referenced read-only by the seeded rows) PLUS ~10–12 committed
   synthetic documents (product specs with model numbers + near-collisions,
   German/English technical notes, a markdown table, cross-doc overlapping
   vocabulary, mixed org/GROUP scopes). The gate runs against **pgvector
   ALONE** in a scratch database (rag_verify_golden pattern — created,
   bootstrapped, seeded, gated, DROPPED by the wrapper's trap). **The dev
   `rag` database stays clean: no backfill run, no corpus rows, no eval
   data.**
2. **ZERO Pinecone.** P6 makes NO Pinecone call of any kind and creates NO
   namespace. Enforced structurally: every P6 container runs with
   PINECONE_API_KEY blanked, so an accidental Pinecone touch raises
   loudly instead of silently succeeding. (Consequence: the golden corpus
   does NOT go through the ingest CLI — the CLI dispatches to Pinecone.
   The corpus enters the scratch DB via the seeder + the backfill CLI,
   which never consult Pinecone.)
3. **Dev-DB dead rows stay untouched:** `notes.txt` (failed) and
   `bad%00name.txt` (orphan) are not modified or deleted; their
   disposition is proven by the backfill's skip rules offline (P6.1
   tests: non-indexed and missing-file rows are skipped without error).

DECISIONS in force (docs/tasks/pgvector-p1.md + §12.4): #1 derived access,
#2 ENABLE RLS without FORCE — the owner bypass is the SANCTIONED backfill
mechanism (§5.3 names backfill/re-embed jobs explicitly), #5 migrate
nothing from Pinecone/legacy namespaces (the backfill source is
uploads/<doc_id>/ + the documents rows, §8.1 — NEVER Pinecone), #10 the
cutover gate is a golden-question check against pgvector ALONE: a fixed
set of ≥20 questions, each with its EXPECTED SOURCE DOCUMENT known in
advance, top_k=4, EVERY question must retrieve its expected document
(100%); results in docs/evidence/pgvector-golden.md; Pinecone parity is
optional and NOT a gate.

CORPUS REALITY CHECK (read-only probes, 2026-12-07 — P6.0 records these,
no writes):

- dev `rag` DB is at migration 0008; `document_chunks` has **0 rows**;
  rag-v2 = 5 vectors (2 real sample-KB docs), legacy namespace 27 (frozen,
  NOT a migration source per DECISION #5).
- documents rows (4, all org): `company_it_handbook.md` (3 chunks,
  **uploads/ PRESENT**), `service_desk_runbook.md` (2 chunks,
  **uploads/ PRESENT**) → backfillable (~5 embeddings, §8.2's estimate).
  `notes.txt` (status=failed, uploads/ MISSING) and `bad%00name.txt`
  (status=indexed, chunk_count=1, uploads/ MISSING, zero vectors anywhere
  since the H6-era junk cleanup) → NOT backfillable; both rows stay
  OPERATOR-OWNED dispositions (admin delete route / delete-document CLI —
  reported, never executed without a go).

---

P6.1 — the backfill CLI (`python -m app.cli backfill-chunks [--dry-run]`):

a) Tests FIRST (RED; tests/test_backfill_chunks.py):
   1. the command does not exist (RED trivially), then: for each
      documents row with status='indexed' AND a present stored file, the
      job re-parses with the SAME pipeline (`ingestion.load_file` +
      `chunk_documents` — byte-identical chunking, asserted against
      `PgVectorStore.add_chunks` output for the same input: count,
      content, page, start_index), embeds ONCE, and writes
      `document_chunks` rows with embedding_model/embedding_version
      stamped exactly as the store stamps them.
   2. **Owner bypass, not actor theater** (§5.3, DECISION #2): the write
      goes through the OWNER-role engine — resolved as
      `ALEMBIC_DATABASE_URL` (already a supported, read setting) falling
      back to `database_url`; one transaction per document
      (delete-by-document_id + insert = the store's replace semantics, so
      RE-RUNS are idempotent: same rows, same counts). Pin: the writer
      engine is built from the owner URL, never the app role's. RLS
      proof pair on rag_test: the same insert as rag_app without an
      actor is DENIED (fail-closed control), the owner-engine insert
      SUCCEEDS (owner bypass) — this is why §5.3 names backfill for the
      bypass and why no admin-actor theater is used.
   3. Skip rules: rows with status ≠ 'indexed' are skipped and reported;
      rows whose stored file is MISSING are skipped, reported by id, and
      never raise (the two dead rows above must flow through silently);
      documents already fully backfilled re-run to identical rows
      (idempotency pin: run twice, byte-equal count/content/page).
   4. Audit: one content-free `chunks_backfilled` event per document
      (ids/counts only, actor NULL — CLI actor) + a final summary line.
   5. `--dry-run` prints the plan (docs it WOULD backfill, chunk counts,
      skip reasons) and writes nothing.
   6. Wiring pin: no new Settings (the owner URL reader is production
      code in the CLI; ALEMBIC_DATABASE_URL keeps its existing reader in
      migrations/env.py).
b) LIVE run on the dev `rag` DB (operator-style CLI container; the app
   service may stay up — P6 writes rows only, no schema change):
   `docker compose run --rm app python -m app.cli backfill-chunks`
   → expect exactly 2 documents, 5 chunks (~5 embeddings, DISCLOSED),
   `document_chunks` count 0 → 5, verified by per-document EXACT row
   reads (never stats). rag-v2 untouched (exact-id guard).

P6.2 — the golden corpus + the fixed question set (committed files):

- **Why a dedicated corpus:** the two real docs are ~5 chunks — a
  ≥20-question 100% gate over them would be weak (a broken retriever
  could pass by landing in one of two buckets). The gate must exercise
  the dimensions PKM cares about, so `scripts/eval/pgvector_golden/`
  gains a committed corpus of ~10–12 SMALL org documents, deliberately
  covering: German policy prose (compound nouns, §-numbering), English
  runbook prose, product-model-number strings (distinctive alphanumeric
  tokens in at least 3 docs, with near-collisions across docs to force
  discrimination), one markdown TABLE (rendered as plain text in the
  corpus file), and overlapping vocabulary between docs (shared words,
  different answers) so top-4 must actually rank.
- Files committed: `scripts/eval/pgvector_golden/corpus/*.md|txt`
  (display names prefixed `golden-` on ingest) and
  `scripts/eval/pgvector_golden/questions.json` — ≥20 entries, each
  {id, question, expected_display_name, language (de|en), dimension
  (german|model_number|table|prose|cross_doc)}. At least 6 German
  questions, ≥3 model-number questions, ≥2 table questions; the two real
  sample-KB docs appear as expected documents for ≥3 questions so the
  gate also covers the pre-existing corpus.
- Ingestion (amended per DECISION 2 — zero Pinecone): the corpus does NOT
  go through the ingest CLI (it dispatches to Pinecone). A committed
  seeder writes the `documents`/`groups`/`group_memberships` rows into
  the SCRATCH database via the privileged engine, with `storage_path`
  pointing at the committed corpus files (org docs) — plus the two
  sample-KB rows whose storage_path points at their existing
  `uploads/01a1cecd-*/…` files (read-only use of operator files; nothing
  in uploads/ is created, modified, or deleted). Group-scope docs get a
  seeded `golden-team` group + `golden-member` user for the group-context
  questions.
- Backfill (idempotent per P6.1-3): converts ALL seeded docs →
  `document_chunks` (~25–40 embeddings, DISCLOSED).

P6.3 — the gate runner + `docs/evidence/pgvector-golden.md`:

a) Tests FIRST (RED; tests/test_golden_gate.py, fully offline — hash
   embedder + seeded pgvector world): the runner's UNIT logic — load
   questions.json, resolve expected doc by display name, search via
   `PgVectorStore.search(q, context=ORG_ONLY)` (top_k = settings.top_k =
   4), pass iff the expected doc_id is IN the top-k, emit a markdown
   table (question, language, dimension, expected, hit?, rank-of-expected,
   top titles) and a PASS/FAIL summary. A deliberately seeded MISS must
   produce rank-of-expected=null + gate FAIL (the gate's own red-run —
   §11.4's M-V10 kill).
b) The real run: `docker compose run --rm app python
   scripts/eval/run_golden_gate.py` against the dev DB — REAL embeddings
   for the queries (~20–25, DISCLOSED), zero LLM calls, **pgvector ALONE**
   (DECISION #10 — the Pinecone adapter is not consulted; parity is
   optional and must NOT be run to pass the gate).
c) `docs/evidence/pgvector-golden.md`: the full table, the corpus
   inventory, embedding counts, the 100% verdict. **Any miss = gate FAIL
   → P7 stays closed** and the fix work (chunking/hybrid/§6 experiments)
   happens BEFORE any cutover discussion; a passing gate is the P6 exit
   criterion and the input to Farhad's §12.3 review.

P6.4 — evidence + PROGRESS + STOP:

- docs/evidence/pgvector-p6-evidence.md (RED records, the backfill live
  run, corpus inventory, gate table, embedding budget per step, the
  ledger below), PROGRESS.md entry, one commit per step, push + CI green
  after each. **STOP: Farhad reviews the golden report; P7 (cutover
  flip) starts only on his go.**

THE P6/P7 RECONCILIATION LEDGER (from docs/tasks/pgvector-p5.md, kept
explicit so nothing is silently dropped):

- **P6 resolves:** the backfill's actorless-write problem — via the §5.3
  owner bypass (DECISION #2), NOT via admin-actor theater; no new
  Settings; the CLI is reusable at P7 for anything ingested between the
  gate and the flip.
- **Stays P7 (per §10 "A9.1 ... sweeps/CLI/deleting status REMOVED at
  P7"):** the §A9.1 machinery removal with vectors-first CHECKs becoming
  CASCADE proofs; the operator CLIs' pgvector reconciliation
  (ingest-org/ingest-group/delete-document/documents-retry-deleting pass
  ORG_ONLY today — correct on Pinecone, RLS-denied on pgvector: they
  gain either an explicit admin-actor flag or the owner path as part of
  the §A9.1 rewrite); admin delete-ANY of group docs and purge-private
  (vectors-first degenerates, the documents-row CASCADE completes);
  legacy /api/ingest + /api/chat removal at the B9 commit. (No eval
  namespace exists — DECISION 2 keeps P6 Pinecone-free, so there is no
  namespace disposition either.)
- **NOT in P6:** the §4 synthetic 100k recall/latency benchmark
  (§11.4 item 3 — a separate manual evidence step feeding the HNSW
  decision rule; run it only if Farhad wants the measurement before P9),
  hybrid search (P9), any Pinecone→pgvector parity run (optional, not a
  gate), ANY Pinecone interaction at all (DECISION 2 — keyless
  containers make it structurally impossible).

Privacy/environment invariants: zero LLM calls in all of P6; every
embedding batch disclosed; audit events carry ids/counts only; rag-v2
guarded by exact ids before/after every step that could touch it; no
schema changes; no volume operations; `uploads/` untouched.
