Read CLAUDE.md and docs/PROGRESS.md first and obey them. Scope: P7 ONLY
(docs/pgvector-design.md §8.2 step 7, §8.4, §10, §11.6, §11.7, checkpoint
"Farhad approves cutover" in §12.3) — the cutover flip, the §A9.1
two-system delete machinery removal, the P5/P6 reconciliation-ledger
closure, the verify-script reconciliation, and the consolidated RLS
mutation pass. NO hybrid work (P9), NO copy/replace features (P8 — their
mutations M-V8/M-V9 go with them), NO Pinecone removal (P10 per
DECISION #4), NO Pinecone writes of any kind (the product post-flip has
no Pinecone write path; verify scripts keep read-only external probes
only where they already had them). Chat-path live proofs spend real LLM
calls — disclosed per script, budgeted below. uploads/ and the dev-DB
dead rows are never touched (DECISION 3 below).

DECISIONS (Farhad, 2026-12-10 — in force):

1. **P7 approved**: flip the default `vector_store` to `"pgvector"`;
   `"pinecone"` stays selectable until P10 for rollback safety (§8.3);
   the §A9.1 two-system delete machinery is removed in favor of the
   PostgreSQL `ON DELETE CASCADE` on `document_chunks`; the
   actorless/admin delete paths recorded in the P5/P6 ledger are
   reconciled.
2. **800 root-owned `uploads/` entries + the 2 dev-DB dead rows
   (`notes.txt` failed, `bad%00name.txt` orphan): UNTOUCHED during P7** —
   host/dev cleanup is a separate operator session. P7's code must not
   read/modify them; tests keep tmp_path-only deletes (CLAUDE.md).
3. The golden gate has PASSED (docs/evidence/pgvector-golden.md, 23/23
   at rank 1) — the §8.2 step-7 precondition is met; no gate re-run is
   required at P7 (the gate already exercised PgVectorStore directly;
   the post-flip product-DEFAULT selection is proven by the contract
   suite's declared pin + the P7.4 live script runs through the real
   routes).

THE P5/P6 RECONCILIATION LEDGER (docs/tasks/pgvector-p5.md + P6 task
file — every line closes here or is named in P7.6's closure table):

- Operator CLIs (`ingest-org`, `ingest-group`, `delete-document`) pass
  ORG_ONLY — RLS-DENIED writes on pgvector → P7.2/P7.3.
- `retry_stuck_deletes` sweep + `documents-retry-deleting` CLI — the
  machinery they resume ceases to exist → P7.2 (removed).
- Admin delete-ANY of GROUP docs and purge-PRIVATE: the P4b write policy
  has no admin branch there, so the vectors-first step degenerates →
  the documents-row CASCADE completes the deletion → P7.2 (CASCADE
  proofs replace the vectors-first CHECKs, §10's exact wording).
- Legacy `/api/ingest` (ORG_ONLY write) — dies at B9 but must not break
  at the flip → P7.3 + DECISION FOR FARHAD #2.
- Admin SEARCH on pgvector sees org (+ own private) only — already
  pinned by the A14.8 suite; no P7 work (ledger line cited for
  completeness).

---

P7.0 — reality probes (read-only, recorded in the evidence; NO writes):

- dev `rag` at migration 0008; `document_chunks` 0 rows; `documents`
  4 rows; **`SELECT count(*) FROM documents WHERE status='deleting'` →
  expect 0 — if >0, STOP and report** (operator disposition per
  DECISION 2; migration 0009's precondition).
- rag-v2 = 5 vectors / legacy namespace = 27 (read-only exact-id probe;
  the rollback mirror until P10 — guarded again after P7.4's run batch).
- `.env` must NOT override `VECTOR_STORE` (grep) — the flip must act
  through the code default; an override is reported (operator-owned,
  never edited by the session).

P7.1 — the flip (ONE commit; tests FIRST, budget ZERO):

a) RED/declared contract changes, enumerated by grep BEFORE the commit
   (`VECTOR_STORE`, `get_vector_store_backend`, `vector_store ==` in
   tests/): conftest.py:43 H8 pin `VECTOR_STORE=pinecone` →
   `pgvector`; `test_vectorstore_contract.py::test_vector_store_setting_
   selects_the_adapter` pins `"pgvector"` as the shipped default (both
   selection branches + the unknown-value refusal stay, strength
   unchanged). The H4 lesson applies MANDATORILY: after the env-default
   flip, run the FULL suite in CI-mode — the RED list from the first
   run is declared change-by-change in the commit message, none
   weakened.
b) `app/core/config.py:32` default `"pinecone"` → `"pgvector"`. NOTHING
   else in app/ changes: the Pinecone adapter, `ensure_index`,
   `get_vectorstore`, `pinecone_retriever`, `ORG_ONLY_FILTER` all stay
   verbatim until P10 (rollback = flip this line + the conftest pin
   back, §8.3).
c) Docs sweep (each marked "rollback window — until P10"): README
   backend row, `.env.example` `VECTOR_STORE` comment,
   docs/dev-testing.md; design §2.2/§12.3 status notes amended in the
   P7.6 docs commit, not here.
d) Full suite BOTH modes green; commit+push+CI.

P7.2 — the §A9.1 collapse (ONE commit; tests FIRST, budget ZERO):

a) Tests FIRST (RED against the still-standing machinery):
   1. The §A9.1 ordering pins (test_cli_delete_document.py's
      row-in-'deleting' spy and any begin/complete ordering pin) are
      REWRITTEN as CASCADE proofs: user DELETE route, admin delete-ANY
      (org AND — the ledger item — a GROUP document, which the old
      vectors-first step would have RLS-denied), purge-private,
      DELETE /api/me and admin delete-user (private docs + chunks gone
      via the user-row CASCADE through documents.owner_id →
      document_chunks FK; org/group docs survive — C2 unchanged) —
      each proving: ONE transaction, exact chunk-count probe 0 after,
      files removed under the F1/F3/F6 rules (single regular file,
      realpath inside upload_dir, server-generated names — the
      complete_delete file body is kept verbatim inside the new service
      function), audit events unchanged (actor ids kept, content-free).
   2. `retry_stuck_deletes` / `documents-retry-deleting` /
      `begin_delete` UNIMPORTABLE + route-inventory negative pins
      (B5-style absence proofs; the retry CLI leaves the route/CLI
      inventory).
   3. Migration 0009 RED probes: inserting `status='deleting'` FAILS at
      head; succeeds at 0008 (the probe runs against a fresh DB at
      0008 first — schema tests use the privileged admin_session
      pattern).
b) Migration 0009 (NEW — 0008 never edited): `ck_documents_status`
   rebuilt without `'deleting'` (drop + add + VALIDATE; downgrade
   restores the exact 0008 constraint). app/models/document.py:27
   CheckConstraint updated in the same commit. If the P7.0 probe found
   'deleting' rows, this step does not start (STOP rule above).
c) app/services/documents.py: `begin_delete`/`complete_delete`/
   `retry_stuck_deletes` REMOVED; ONE service function
   (`delete_document(db, doc, *, actor_user_id)`) — row delete + file
   removal + audit in ONE transaction, chunks by CASCADE. Docstring
   records §8.4's history line ("vectors first, rows last" — the
   Pinecone-era ordering principle — is now history).
d) Callers: documents.py:384-387 (user route), admin.py:530-533
   (delete-ANY), admin.py:243-247 (delete-user per-doc loop — REMOVED,
   the CASCADE completes it), admin.py:271 (purge loop — REMOVED),
   auth.py:215-227 (me-delete loop — REMOVED). Route-level
   can_manage/can_read checks UNCHANGED (C3/C4 authorization stays at
   the route layer; nothing moves into graph nodes).
e) CLI: `documents-retry-deleting` REMOVED; `delete-document` calls the
   new service function — its `delete_document_vectors(ORG_ONLY)` step
   ceases to exist with the machinery, and the documents row itself has
   NO RLS (the app-role session suffices; no owner engine needed here —
   only the ingest CLIs in P7.3 need the write-path fix).
f) docs/backend-design.md §A9.1 rewritten (delete = one transaction +
   CASCADE; the ordering principle recorded as history; the
   user-deletion "private docs first" protocol paragraph rewritten to
   the CASCADE reality; the DECISION #9 cross-reference updated).
g) Full suite BOTH modes; commit+push+CI.

P7.3 — the actorless write reconciliation (ONE commit; tests FIRST,
budget ZERO live — the CLIs' real exercise happens in P7.4):

a) RED: operator ingest CLIs on pgvector — the fail-closed CONTROL
   first: the same ingest through the DEFAULT backend (rag_app,
   context=ORG_ONLY) is RLS-DENIED (org writes need an active-admin
   actor; group writes need an ACTIVE-group editor); then the pin: the
   CLIs construct the backend with the OWNER session factory
   (`get_vector_store_backend(get_sessionmaker(ALEMBIC_DATABASE_URL))`
   — the factory parameter has existed since P3) and the write succeeds.
   §5.3/DECISION #2 language applies: operator CLIs are operator-era
   jobs, exactly like the backfill; no admin-actor theater. On the
   Pinecone rollback backend the factory is resolver-only and the
   context is ignored — the CLIs behave identically (rollback-safe).
b) `ingest-group` keeps its EXISTING validation (unknown/inactive group
   refused by the CLI itself); audit rows stay actor-NULL.
c) Legacy `/api/ingest` (admin-key-gated, routes.py:93, writes with
   ORG_ONLY at :181): implemented per DECISION FOR FARHAD #2 BELOW —
   DEFAULT (a): the route resolves ONE designated ACTIVE ADMIN as the
   write context (503 fail-closed when none exists — never a silent
   ORG_ONLY write), b2.sh proves it live; OPTION (b) early-removal
   requires amending the CLAUDE.md §legacy rule and is his explicit
   call.
d) Full suite BOTH modes; commit+push+CI.

P7.4 — verify scripts reconciled + live runs (ONE commit; the §10
"vectors-first CHECKs become CASCADE proofs" step):

a) All seven scripts' vector sections rewritten for the PRODUCT backend:
   Pinecone namespace hygiene/traps REMOVED (post-flip they would be
   dead code lying about coverage — the product has no Pinecone write
   path); exact-id vector proofs become exact `document_chunks` row
   probes against the script's scratch DB; the §A9.1/vectors-first
   CHECKs (g2a CHECK 5, b6's admin/H2 proofs) become CASCADE proofs;
   scratch-DB posture unchanged (rag_verify_* pattern; rag-v2/legacy
   namespace probed read-only before/after the batch — they MUST be
   untouched, guarded by exact ids).
b) Live re-runs, each PASS/FAIL + spend disclosed in the evidence:
   g1.sh (A14.8 chat authz — 4 conversations), g2a.sh (upload/quotas/
   user-delete — 2 conversations), b2.sh (legacy chat + the reconciled
   legacy ingest — 1-2 LLM calls), b6.sh (admin surface, delete-ANY/
   purge CASCADE proofs — 0 LLM), b3.sh/b4.sh/b5.sh (smoke re-runs —
   subjects unchanged, ingest steps now traverse the product backend).
   Expected total: ≤ ~10 conversations + small embeddings per script,
   all disclosed. Pinecone spend: ZERO (read-only id probes only).
c) Commit (script rewrites + evidence) + push + CI.

P7.5 — the consolidated RLS mutation pass (ONE commit; budget ZERO —
hash embedder only):

- Placement (my recommendation, CONFIRM at the plan review): IN P7 —
  the flip makes RLS the production enforcement layer; the kill-proofs
  must exist before the product depends on them. M-V8 (copy_chunks
  loses columns) and M-V9 (replace delete-before-insert) are EXPLICITLY
  P8 — their subjects land there and their killer tests don't exist
  yet. M-V10 is already killed (the P6 gate red-run — cited, not
  re-run).
- scripts/mutation/run-pgvector-mutations.sh (A5.3 `_lib.sh` safety
  rules: clean-tree refusal, per-run backup, byte-identical restore).
  Because M-V6/M-V7 mutate MIGRATION SQL, each SQL mutant runs against
  a THROWAWAY database (rag_verify_mut-<n>: created, bootstrapped,
  migrated from the MUTATED files, suite pointed at it via the three
  URL env vars, dropped in the trap) — the already-migrated rag_test
  would never see the mutant. Code mutants (M-V1–M-V5 in
  app/rag/vector_backend.py) use the same harness shape.
- Mutants (design §11.7): M-V1 org branch dropped from the read
  predicate; M-V2 private owner-compare inverted; M-V3 `g.is_active`
  dropped from the group branch; M-V4 `status='indexed'` dropped;
  M-V5 `set_config('app.user_id')` skipped in `_begin`; M-V6 the
  `p_` parameter shadowing reintroduced in the policy function bodies;
  M-V7 the write policy's WITH CHECK dropped. Expected killer tests:
  the contract-suite audience matrix, the §5.5 bypass suite, the
  group-A/B mandated test, the cross-audience write tests — all
  exist since P3/P4/P4b.
- Mandate: EVERY mutant RED (killed), zero survivors; a harness bug is
  reported as a harness bug (the M-C1 precedent), never as a survivor.
  Report: docs/review/pgvector-p7-mutation-report.md. Commit+push+CI.

P7.6 — evidence + PROGRESS + STOP (final commit):

- docs/evidence/pgvector-p7-evidence.md: the flip record with the
  declared contract-change list; the 0009 record; the removed-symbols
  list + CASCADE-proof table for §A9.1; THE LEDGER CLOSURE TABLE
  (every P5/P6 ledger line → its P7 resolution, nothing silently
  dropped); script re-run results with per-script LLM/embedding spend;
  the mutation report pointer; the rag-v2/legacy exact-id guards;
  OPERATOR NOTES (below).
- PROGRESS.md entry. **STOP: §12.3 checkpoint "Farhad approves
  cutover" — Farhad reviews the P7 evidence; P10 (DECISION #4:
  immediately after P7) starts ONLY on his go.**

OPERATOR NOTES (recorded, NOT executed by the session):

- After P7 lands, the dev app retrieves via pgvector; dev `rag` has
  ZERO `document_chunks` (P6 DECISION 1 kept it clean). Chat degrades
  to the insufficient-evidence path (no crash) until the operator runs
  `docker compose run --rm app python -m app.cli backfill-chunks`
  (2 docs, 5 chunks, ~5 embeddings — the P6.1 CLI's declared P7 reuse
  case). Timing is his; it can fold into the separate cleanup session
  (DECISION 2).
- rag-v2 (5 vectors) + legacy namespace (27) stay untouched as the
  rollback mirror; disposition at P10 (DECISION #5).
- The 800 root-owned uploads/ entries and the two dead rows are NOT
  P7 work (DECISION 2).

DECISIONS FOR FARHAD (answer at the plan review — P7.2/P7.3/P7.5 depend):

1. **Migration 0009** — remove `'deleting'` from `ck_documents_status`
   (schema-tightening; §8.4 says the status is removed and this is the
   mechanism; the P7.0 probe must show 0 such rows first). Approve?
2. **Legacy `/api/ingest` write actor post-flip** — (a) RECOMMENDED:
   the route resolves ONE designated ACTIVE ADMIN as the write context
   (it is admin-key-gated today; 503 fail-closed if none exists; no
   CLAUDE.md change; honest actor semantics); (b) early-remove
   `/api/ingest` at P7 (leaves `/api/chat` until B9 — requires
   amending the CLAUDE.md §legacy rule, his explicit call); (c) leave
   ORG_ONLY — breaks the route at the flip, listed only to be
   rejected.
3. **Mutation-pass placement** — CONFIRM in P7 (rationale above) with
   M-V8/M-V9 explicitly P8; or move the whole pass to P8 for a single
   consolidated run if he prefers one batch.
4. **Verify-script breadth** — all seven rewritten + re-run
   (recommended: post-flip the scripts make zero Pinecone calls, so
   runs are local and cheap; partial re-runs would leave stale
   Pinecone-assertion coverage) vs only the four that exercise changed
   behavior (g1/g2a/b2/b6).
5. **P10 sequencing** — confirm "immediately after P7" (DECISION #4):
   P10 starts on his go after the P7 review, before P8/P9 if he
   prefers, or after them — the rollback window closes at P10 either
   way (§8.3).
