# pgvector P7 evidence — the cutover: default → pgvector, §A9.1 collapse, ledger closed

Task: docs/tasks/pgvector-p7.md (approved in full by Farhad, 2026-12-10,
with all five decisions). Design: docs/pgvector-design.md §8.2 step 7,
§8.3, §8.4, §10, §11.6–§11.7. Checkpoint: "Farhad approves cutover" —
**this file is that review's input.** Dates: 2026-12-10.

Commits: P7.0+P7.1 `0250f75`, P7.2 `5ce0be8`, P7.3 `cff06d8`, P7.4
`d4969d0`, P7.5+P7.6 (this commit).

## P7.0 — reality probes (read-only, 2026-12-10)

| Probe | Expected | Actual |
|---|---|---|
| dev `rag` alembic_version | 0008 | 0008 |
| dev `rag` document_chunks / documents | 0 / 4 | 0 / 4 |
| dev `rag` documents with status='deleting' | 0 (0009's precondition) | **0** |
| rag-v2 / legacy namespace | 5 / 27 (exact ids) | 5 / 27 (list+fetch by exact id; snapshot saved) |
| `.env` VECTOR_STORE override | none (the flip acts via the code default) | none |

## P7.1 — the flip (commit `0250f75`)

`vector_store: str = "pgvector"` (config.py) + the conftest H8 pin + the
contract-suite default-selection pin (DECLARED — both selection branches
and the unknown-value refusal kept). The H4 lesson executed: CI-mode run
FIRST exposed EXACTLY the five default-path tests that flow through the
fake Pinecone index; each DECLARED as an explicit `pinecone` opt-in
(they pin the §8.3 rollback adapter's ACL/pool discipline until P10,
docstrings updated) + ONE new default-path pool gate
(`test_pgvector_default_ask_opens_one_short_session_and_holds_nothing`
— §A8 on the product path; its own first run caught the fail-closed
phantom-document rule: a chunk write without a documents row is
RLS-denied because the manage policy JOINs documents). Docs sweep
(README/.env.example/dev-testing.md), each rollback-window-marked.
Full suite 525 passed / 3 skipped BOTH modes.

## P7.2 — the §A9.1 collapse + migration 0009 (commit `5ce0be8`)

- RED first: 14/14 failed against the standing machinery
  (tests/test_a91_cascade.py: absence pins for begin/complete_delete,
  retry_stuck_deletes, list_stuck_deletes, the documents-retry-deleting
  CLI; the 0009 refusal probe; CASCADE proofs for the user route, admin
  org delete, admin GROUP delete (the LEDGER CASE — the old vectors-first
  step was RLS-denied there; the CASCADE needs no actor at all), purge,
  the user-row cascade with C2 survivors) + rewritten machinery pins.
- Migration 0009 (NEW; 0008 untouched): `ck_documents_status` drops
  `'deleting'`; ADD validates loudly (a lingering row fails the upgrade,
  never silently rewritten); the downgrade restores the EXACT 0008
  four-value CHECK — probed BOTH directions (at 0008 'deleting' inserts;
  at head refused) in tests/test_migrations.py.
- `documents_service.delete_document`: ONE transaction (row +
  content-free audit + the F1 file rules); five caller sites reconciled;
  `documents-retry-deleting` removed; backend-design.md §A9.1 rewritten
  (the "vectors first, rows last" principle recorded as history).
- GREEN-phase disclosures (all test-side): the chunk-count probe must be
  PRIVILEGED (the P4 lesson — a context-less count under RLS reads 0 for
  private/group even when present, making post-delete asserts vacuous);
  the identity-map id-capture rule; the migration probe's module
  position (it ran after the base-downgrade test, i.e. at base); 4 stale
  vector-spy patches in files the focused runs missed, found by the
  full CI-mode run.
- Full suite 531 passed / 3 skipped BOTH modes.

## P7.3 — the actorless write reconciliation (commit `cff06d8`)

- RED first: 4/4 (the operator-CLI owner-backend pins; the owner-URL
  resolution pin — ALEMBIC_DATABASE_URL → DATABASE_URL fallback; the
  legacy-ingest actor rewrite; the 503 fail-closed probe). The fail-
  closed CONTROL (the identical ORG_ONLY chunk write as rag_app is
  RLS-denied) passed on arrival — a regression pin, disclosed.
- `app/cli.py _operator_backend()`: the operator ingest CLIs
  (ingest-org/ingest-group/ingest-private) build the backend on the
  OWNER credential (§5.3/DECISION #2 — the backfill pattern; on the
  Pinecone rollback adapter the factory is resolver-only, context
  ignored — identical behavior).
- `routes.py _legacy_ingest_actor()`: legacy /api/ingest (admin-key
  gated) writes as ONE designated ACTIVE ADMIN (earliest created — the
  P4b org branch), 503 fail-closed when none exists, gated AFTER every
  cheap client-error validation and BEFORE any row or file (decision (a);
  CLAUDE.md unchanged).
- Flow tests seeded the admin the actor gate requires (autouse in the
  pipeline module, inline elsewhere). Full suite 534 passed / 3 skipped
  BOTH modes.

## P7.4 — verify scripts reconciled + live runs (commit `d4969d0`)

All seven scripts (Farhad's decision 4): two-role scratch bootstrap
(extension + bootstrap-existing + rls-bootstrap — b3/b4/b5/b6/g2a lacked
even CREATE EXTENSION); containers as rag_app / migrations as rag_owner
(the B-era scripts ran the bootstrap SUPERUSER — RLS never binds it:
post-flip they would have verified a non-production shape); Pinecone
namespace machinery/traps/stats guards REMOVED; proofs re-targeted to
exact document_chunks row probes + store-level audience-set probes.

### Live runs (sequential; every real call disclosed)

| Script | Result | Real spend |
|---|---|---|
| b5.sh (audit-writer absence) | **12 PASS / 0 FAIL** | 1 LLM call (legacy chat) + ingest embeddings |
| b6.sh (admin surface, CASCADE delete proofs) | **43 PASS / 0 FAIL** | 0 LLM; ingest embeddings via the owner backend |
| b2.sh (auth surface, legacy chat) | **72 PASS / 0 FAIL** | 1 LLM call |
| b3.sh (conversations, failure paths) | **54 PASS / 0 FAIL** | 2 LLM calls |
| b4.sh (ACL matrix, re-ingest idempotency, delete) | **22 PASS / 0 FAIL** | 1 LLM call + real embeddings (owner backend) |
| g1.sh (A14.8 chat authz matrix) | **29 PASS / 0 FAIL** | 4 conversations (the mandated set) |
| g2a.sh (uploads, quotas, race, private isolation) | **45 PASS / 0 FAIL** | 2 conversations (budget 4) |

### TWO REAL APP BUGS the live runs found (invisible offline — fakes patch add_documents)

1. **The uncommitted-row RLS/FK denial**: legacy /api/ingest and the
   operator CLIs created the documents row in an UNCOMMITTED transaction
   while the chunk write ran on the store's OWN connection — the RLS
   chunk policy JOINs `documents` (InsufficientPrivilege) and the
   owner-backend CLI write hit the document_chunks FK for the same
   reason. Fix: BOTH converted to the A5.1 TX1/TX2 shape (the pending
   row durable before the chunk write; the failure paths commit their
   'failed' transitions; S2 semantics unchanged). This closes A5.1's
   standing disclosure ("legacy /api/ingest + operator CLI still hold a
   TX across ingest").
2. **`len(ids)` on the P5 chunk-count return** (legacy ingest response)
   → TypeError. Fixed to use the count; the legacy field name unchanged.

Both fixes verified by re-runs (b5 12/0, b6 43/0 after each). Offline
suite re-run after the fixes: **534 passed / 3 skipped BOTH modes.**

### Script-side fixes along the way (all harness-side, disclosed)

- b3's D19 pin re-targeted: the P5 seam renamed the parameter to
  `access_context` — that is the ACCESS seam, NOT follow-up history; the
  pin now demands exactly (question, access_context) and forbids any
  history-shaped parameter.
- b4's re-ingest probe uses a REAL documents row (the FK and the RLS
  policy both refuse phantom documents — the fail-closed rule, hit twice).
- g1/g2a audience probes: hash embedder INLINED (the runtime image has
  no pytest — b2's own CHECK 14); expected audience sets corrected to
  the REAL script worlds (g1: bob = {org, beta}; g2a: bob = {his
  private, CHECK 2's own per-owner copy, org}; carol = {org, her own
  copy}) and k raised to 50000 — hash ranking is arbitrary and g2a's
  race/quota world has thousands of chunks, so top-k truncation had made
  the sets incomplete (the g2a DIAG line proved the chunk was
  SQL-visible while rank-missing).

### BATCH-level Pinecone guard

rag-v2 (5) + legacy (27) exact-id snapshots BYTE-IDENTICAL
(`diff` clean) before/after the whole P7.4 run batch — **ZERO Pinecone
writes across all seven live runs.** Scratch databases dropped by every
trap (post-run probe: no rag_verify_* remains except the golden
wrapper's own, which P6 dropped).

## P7.5 — the consolidated RLS mutation pass (this commit)

`scripts/mutation/run-pgvector-mutations.sh` — **7/7 KILLED, zero
survivors** (M-V1 org branch; M-V2 owner compare inverted; M-V3
is_active dropped; M-V4 status gate; M-V5 identity skip; M-V6 the p_
shadowing reintroduced in the LIVE 0008 read-fn body; M-V7 the 0007
INSERT policy check neutralized). Every mutant (SQL ones included) ran
against a THROWAWAY bootstrapped database migrated from the MUTATED
files; kill-proof selection = the RLS bypass/write-policy suite + the
contract suite; zero product changes needed — every kill by an EXISTING
test. Full report: docs/review/pgvector-p7-mutation-report.md.
(M-V8/M-V9 explicitly P8; M-V10 killed in P6 — cited.)

## THE P5/P6 → P7 LEDGER CLOSURE TABLE

| Ledger item (P5/P6) | P7 resolution |
|---|---|
| Operator CLIs (ingest-org/ingest-group/delete-document) pass ORG_ONLY — RLS-denied writes on pgvector | ingest CLIs → the OWNER backend (P7.3, §5.3); delete-document's vector step CEASED to exist (P7.2) — the CLI deletes the row (no RLS on documents), chunks cascade |
| retry_stuck_deletes + documents-retry-deleting | REMOVED (P7.2, absence-pinned); the status they resumed is gone (0009) |
| Admin delete-ANY of GROUP docs + purge-PRIVATE RLS-denied at the vector step | the documents-row CASCADE completes (P7.2, proven live by b6 43/0 + offline by test_a91_cascade) |
| Legacy /api/ingest ORG_ONLY | decision (a): designated ACTIVE ADMIN actor, 503 fail-closed (P7.3), proven live by b2/b5 |
| Admin SEARCH on pgvector sees org + own private only | unchanged; pinned by the A14.8 suite + g1's live matrix |
| The CLI reusable at P7 for anything ingested between gate and flip | CONFIRMED — b4/b6 used the owner-backend CLIs live; the operator dev-backfill note below stands |

## Final state

- Full offline suite: **534 passed / 3 skipped** in compose AND CI-mode
  (525 → 531 → 534 across P7.1–P7.3; the live-run app fixes re-verified).
- Mutation pass: 7/7 KILLED, zero survivors.
- ZERO Pinecone writes across P7 (batch-level exact-id proof); the
  rollback mirror (rag-v2 5 / legacy 27) untouched.
- Real LLM spend: b5 1 + b2 1 + b3 2 + b4 1 + g1 4 + g2a 2 = **11
  conversations/calls**, every one disclosed above; embeddings per
  script-run disclosed in each script's output; P7.0–P7.3 spent ZERO.

## OPERATOR NOTES (NOT executed by the session)

- The dev app now retrieves via pgvector; dev `rag` has ZERO
  document_chunks. Chat degrades to insufficient-evidence (no crash)
  until `docker compose run --rm app python -m app.cli backfill-chunks`
  (2 docs, 5 chunks, ~5 embeddings). Timing is the operator's.
- rag-v2 (5 vectors) + legacy namespace (27) remain the rollback mirror
  until P10 (DECISION #5's disposition executes there).
- The 800 root-owned uploads/ entries + the two dead rows: untouched
  during P7 (Farhad's decision 2 — separate operator session).

## CI record (GitHub Actions, backend/multi-user — test/sast/audit success each)

| Commit | Run | Result |
|---|---|---|
| `0250f75` (P7.1 the flip) | 48523217974 | success |
| `5ce0be8` (P7.2 the collapse + 0009) | 48529444763 | success |
| `cff06d8` (P7.3 actor reconciliation) | 48536806995 | success |
| `d4969d0` (P7.4 scripts + live-found fixes) | 48567160666 | success |
| `bc071e2` (P7.5 mutation pass + P7.6 evidence) | 48568610925 | success (test/sast/audit verified per-job) |
