# Progress log

Rule (CLAUDE.md, added 2026-11-09): after every finished step, append date,
step, commit hash, proving tests/evidence, and the exact next step. A new
session must be able to resume from this file and `git log`.

---

## 2026-11-09 — security-review fixes F1–F8 (Part 1 of the fix mandate)

| Step | Commit | Proven by |
|---|---|---|
| F1 complete_delete symlink refusal + server-generated storage names | `a7d3201` | `tests/security/test_destructive_paths.py` green (acceptance: symlink test); suite 200 passed / 5 failed (remaining = F2–F6 acceptance) |
| F2 delete-during-send → clean 502 (delete wins; both orders tested) | `41b96f4` | `tests/security/test_chat_concurrency.py` 20/20 green incl. new second-order test; suite 202/4 |
| F3 422 on NUL/control/reserved/overlong filenames + titles | `92c9a69` | `tests/security/test_input_validation.py` + NUL acceptance green; suite 208/3 |
| F4 legacy chat/ingest log exception CLASS only | `c11fd53` | `test_legacy_chat_exception_text_must_not_reach_logs` green; suite 210/1 |
| F5 Tavily error class+status only | `ee1701c` | `test_tavily_error_text_must_be_reduced_to_class` green; suite 210/1 |
| F6 content-based upload type check | `45e1aac` | `tests/security/test_upload_pipeline.py` 8/8 green; **full suite 215 passed / 0 failed** |
| F7 verify-script guards (b2 ckc empty-guard, b4 tautology) | `3dc3a6b` | `bash -n` clean; live re-runs below |
| F8 review tests promoted to permanent `tests/security/` | `d4d0324` | suite 215/0 from new paths; route-inventory negative test now permanent |
| SAST: Bandit + Semgrep in CI (fail high only) | `1d12574` | bandit `--severity-level high` exit 0 (zero findings at ANY severity after deleting dead `PASSWORD_ROUTE`); semgrep `p/default --severity ERROR --error` exit 0 (2 JUSTIFIED suppressions in legacy audit writer); suite 215/0 |
| Fixes evidence (raw live records) | `8201cc5` | `docs/review/fixes-evidence.md`: **b2.sh 72 PASS / 0 FAIL / 0 SKIP** (the previously-skipped legacy-chat REAL call ran and passed), **b3.sh 53/0/0**, **b4.sh 26/0/0** (Pinecone test namespace; legacy namespace untouched) |

All pushed to `origin/backend/multi-user` through `8201cc5`.

## 2026-11-09 — Part 2: department/group design amendment (docs only)

- Commit: (this commit) — `docs/backend-design.md` gains §A14 (audiences
  org/group/private with `group:<id>`/`user:<id>` tokens, `group_editor`
  role, AccessResolver interface, M1–M3 Alembic plan from `0004_documents`,
  share flow with D11 preserved, quotas, permission matrix, 10
  backend-agnostic behavior tests, code-impact table, abuse cases, 10
  DECISIONS FOR FARHAD); D4/D6/D10/D11 rows amended; D6 web-fallback
  default flips to `false` (decided).

## 2026-11-09 — Part 1 corrections + S1/S2/S3 + B5 (phase-b5-b6 task)

- Part 1 design corrections: `f6b27cd` (§A14 v2 + A8/A12/A13 aligned).
- S1 delete-during-send 409 conversation_deleted + chat_failed audit: `dee4e09`
  (acceptance window test unchanged; two new exact-semantics tests).
- S2 corrupt upload 422 generic / infra 500 boundary: `ac18d9e`.
- S3 mutation re-test F1/F2/F6: `1aea641` + docs/review/s3-mutation-report.md
  (6 mutants: 4 killed outright, M-B equivalent mutant documented, M-E killed
  by the new pre-row 415 pin). Zero survivors.
- B5 legacy audit writer REMOVED (C8): app/services/audit.py deleted,
  write_audit/init_db/AUDIT_DB_PATH gone, tests/test_audit_log.py removed with
  its subject, Semgrep suppressions removed with the file (both SAST gates
  exit 0), README claims fixed. New pins: legacy chat/ingest create NO audit
  db; mandated log-content test (DBAPIError with marker → absent from logs +
  body). NOTE: data/audit.db still EXISTS on disk (4 rows, latest
  2026-11-09T08:42Z — recreated by the verify-run app containers) — preserved
  per instructions, never deleted.
- What failed first during B5: the mandated DB-error marker test exposed that
  the S1 handlers caught the PARENT DBAPIError and misreported any DB failure
  as conversation_deleted — split into IntegrityError/StaleDataError (409)
  vs DBAPIError (502, status db_error).

## 2026-11-09 — PART 4: B6 admin surface (continued)

- B6 commit (this one): app/api/admin.py (users create/list/patch/
  reset-password/delete + purge-private-documents C4; documents org-only
  metadata listing C4, org upload, delete-ANY C3), DELETE /api/me (auth),
  require_admin dependency (403/401), last-admin guard on EVERY path incl.
  self (409), forced-change gate probed over the LIVE route table (route
  inventory extended consciously with the 9 admin routes), audit events
  without content, §A9.1 vectors-first on every delete, C2 (org docs
  survive user deletion; self-deletion audit row anonymized — the FK
  cannot reference the deleted actor on INSERT).
- TEST INFRASTRUCTURE FIX (found by B6, documented in conftest): the
  savepoint-rollback fixture was unsafe under SQLAlchemy 2.1.4 — after
  session.commit() the session's root transaction could end and the next
  autobegin took over the connection's real transaction, so any later
  db.rollback() (every 4xx handler!) wiped the whole outer transaction
  (revoked-sessions went invisibly empty; B5's audit.db rows came from
  the same class of surprise). db_session now TRUNCATEs all tables per
  test and runs REAL commits — production semantics, statement-type
  agnostic. joined_session_factory simplified accordingly.
- TWO REAL BUGS the B6 tests caught in EXISTING code:
  (1) revoke_user_sessions: `id != keep_id` with keep_id=None is
  `id != NULL` in SQL — password resets/disables revoked ZERO sessions;
  (2) login_throttle reset/clear used Core DELETE (same fixture poison);
  both rewritten ORM-style, semantics preserved (tests pass).
- What failed first: create/list 403 (shared cookie jar — per-identity
  clients), FK violation on self-delete audit (actor must be NULL),
  login limiter exhaustion (autouse fresh-limiter fixture), then the two
  real bugs above.

## 2026-11-12 — B5 + B6 LIVE VERIFICATION (the mandated final step of phase-b5-b6)

- Scripts first committed: `scripts/verify/b5.sh` (B5, disposable app
  container + scratch db `rag_verify_b5`, loopback :8086) and
  `scripts/verify/b6.sh` (B6, `rag_verify_b6`, :8087, Pinecone namespace
  pinned to `multi-user-test`).
- **b5.sh: PASS=11 FAIL=0 SKIP=0** (2026-11-12 06:53:41Z). Legacy writer
  unimportable, AUDIT_DB_PATH setting gone, startup+chat+ingest write
  nothing to data/audit.db (host-side sqlite check: 4 rows before AND
  after, mtime unchanged — file preserved per C8), real legacy-chat marker
  absent from trace AND logs, legacy ingest still 200. ONE real LLM call.
- **b6.sh: PASS=33 FAIL=0 SKIP=0** (final run 06:57:57Z). ZERO real LLM
  calls. All six CHECK groups green: forced-change gate, 401/403 authz
  matrix, last-admin guard on every path incl. /api/me, disable/reset-
  password, admin documents (org upload, metadata listing, delete-ANY,
  vectors-first §A9.1, legacy namespace untouched 27=27), purge-private
  403/200, /api/me 422/200 + login dead + anonymized audit row.
- Script fix found by the first b6 run (30/1): "temp password logs in"
  expected 200 but the app rightly refuses login on the still-DISABLED
  account — reset-password (§A5) does not reactivate; enable is a separate
  explicit PATCH. Script strengthened to pin 401-while-disabled → PATCH
  is_active:true → 200 + must_change_password (a reset can never silently
  un-suspend). No app change; permanent test already pins the right thing.
- Pinecone hygiene: rag-v2 (default namespace) was holding 4 test-artifact
  vectors (3× b5-note.txt from two 2026-11-09 b5.sh attempts + today, 1×
  bad%00name.txt from F3 live testing — scratch DBs died, vectors
  persisted). Deleted BY ID on 2026-11-12; rag-v2 now 0 (pristine for the
  §A7 operator re-ingest), legacy namespace untouched (27).
- Post-run cleanup verified: multi-user-test 0 vectors, no rag-verify-*
  containers, no rag_verify_* databases.
- Evidence (raw live records): docs/evidence/b5-evidence.md,
  docs/evidence/b6-evidence.md (commit: this one).

## 2026-11-12 — G1 PART 0 started (task file committed; H1–H6 follow)

- Farhad reviewed the B5/B6 summary and issued docs/tasks/g1.md (committed
  in this commit). PART 0 = housekeeping H1–H6, one commit each, tests
  first. PART 1 = G1 access control — NOT started until PART 0 is done and
  reported.

## 2026-11-12 — G1 PART 0: H1 DONE (b5.sh namespace violation fixed)

- Commit (this one): scripts/verify/b5.sh now pins
  `PINECONE_NAMESPACE=multi-user-test` on the throwaway container and its
  cleanup trap deletes the script's vectors BY ID (this run's document_id
  + prior crashed runs' b5-note.txt leftovers; list → fetch → metadata
  match → delete(ids=…), never delete_all) BEFORE removing the container.
  Ingest response now parsed for document_id (new PASS pin).
- Live re-run (07:31Z): **PASS=12 FAIL=0 SKIP=0**; trap printed
  `cleanup: deleted 1 vectors by id`. External read-only probe:
  rag-v2 ids 0 before → 0 after (UNTOUCHED), multi-user-test 0 after
  (trap cleaned), legacy namespace 27 unchanged. 1 real LLM call.
- Evidence: docs/evidence/g1-part0-evidence.md (H1 section).

## 2026-11-12 — G1 PART 0: H2 DONE (B6 private-doc live gaps closed)

- Commit (this one): b6.sh now ingests a REAL private document per
  scenario via the ingest-private CLI (test namespace; docker cp with a
  native-Windows host path), proves deletion by EXACT vector ids
  (list → fetch → doc_id match → fetch(ids=…) after → absent; never
  stats), pins doc/user row removal, and its trap deletes tracked docs'
  vectors BY ID (delete_all removed). CHECK 5's org delete-ANY proof
  upgraded to exact ids too.
- First run failed 8 checks, ONE root cause (script-side, reported by the
  EMPTY guards): MSYS_NO_PATHCONV=1 docker cp broke the HOST path
  (C:\tmp\... not found). Fix: cygpath -w for the host side. No app code.
- Final run (07:41Z): **PASS=44 FAIL=0 SKIP=0** — admin bulk-purge of a
  real private doc → exact ids absent + row gone; DELETE /api/me for a
  user owning a real private doc → exact ids absent + doc/user rows gone
  + anonymized audit. rag-v2 untouched (0), multi-user-test empty after
  trap, legacy 27=27. ZERO LLM calls, 3 small embeddings.
- Evidence: docs/evidence/g1-part0-evidence.md (H2 section).

## 2026-11-12 — G1 PART 0: H3 DONE (last-admin guard race fixed with row locking)

- Commit (this one): tests/security/test_last_admin_race.py (20 attempts:
  two barrier-synced admins demote or disable EACH OTHER, fresh per-
  request DB sessions on the test engine, semantics-free widened guard
  window, alternating demote/disable) + the fix: active_admin_count now
  selects active-admin ids FOR UPDATE and counts in Python (an aggregate
  can't take row locks).
- What failed first (test before fix, as mandated): **20/20 attempts RED
  against the unlocked COUNT** — both racing requests answered 200 and
  the result was ZERO active admins (codes=[200, 200], both role=user).
  After the fix: 20/20 green — the second guard blocks until the first
  commit, re-reads, answers 409.
- Full offline suite: **253 passed / 0 failed** (67.5s, compose test
  profile; was 233 before H3 — grew exactly by the 20 race tests).
- Evidence: docs/evidence/g1-part0-evidence.md (H3 section incl. the
  exact red assertion and the reproduce-red recipe).

## 2026-11-12 — G1 PART 0: H4 DONE (web-fallback default flipped AND the switch made functional)

- Commit (this one): config default `enable_web_fallback` True → **False**
  (D6 amended §A14/CLAUDE.md — the flip had never landed), AND the
  previously DECORATIVE kill switch now actually gates: after_kb routes
  KB-weak → insufficient when off (no rewrite, Tavily never invoked);
  conditional-edge map gains the existing insufficient target. README row
  corrected; .env untouched (explicit operator opt-in stays valid).
- Explicit CONTRACT CHANGES to existing tests (declared, not weakened):
  settings pin True → False; the 3 web-path graph tests now opt in with
  enable_web_fallback=True (same assertions under the opt-in flag).
- New test: exploding-Tavily fake proves the question text NEVER reaches
  Tavily under the default (retry_count 0, query never rewritten).
- Full offline suite: **254 passed / 0 failed** (63.9s; 253 + 1).
- Evidence: docs/evidence/g1-part0-evidence.md (H4 section).

## 2026-11-12 — G1 PART 0: H5 DONE (data/audit.db reported, NOT deleted)

- Report (also in docs/evidence/g1-part0-evidence.md): path
  `C:\Users\mtanveer\Desktop\Work\PKM RAG\Enterprise-Agentic-RAG\data\audit.db`,
  12,288 bytes, git-ignored, **4 rows** in query_audit, latest
  2026-11-09T08:42Z (written by verify-run containers during the 2026-11-09
  b-runs, i.e. BEFORE the B5 writer removal). Nothing reads or writes it
  since B5 (re-proven live 2026-11-12). **Farhad deletes it when he
  chooses — not deleted here.**

## 2026-11-12 — G1 PART 0: H6 DONE (sample KB re-ingested into rag-v2) — **PART 0 COMPLETE**

- Commit (this one): `docker compose exec app python -m app.cli ingest-org
  /app/data/sample_kb` (operator action). company_it_handbook.md →
  01a1cecd-6389… (3 chunks), service_desk_runbook.md → 01a1cecd-7f02…
  (2 chunks). Verified by document listing + per-document EXACT vector
  ids (list → fetch → doc_id match; NO stats): 3 + 2 ids enumerated in
  docs/evidence/g1-part0-evidence.md, all scope=org / read_access=["org"],
  zero foreign vectors in rag-v2, legacy namespace 27 ids (untouched).
  Retrieval smoke with the org filter (1 real embedding, 0 LLM): VPN
  question → 4 hits from both KB docs. ~6 embeddings spent, 0 LLM calls.
- Orphan REPORTED (not mutated): dev-DB documents row bad%00name.txt
  (01a1ac27-7635…, status=indexed, 0 vectors since the junk cleanup) —
  operator may delete via the admin API.
- rag-v2 pre-state 0 ids → now exactly the 5 KB vectors. Real-LLM spend
  across PART 0: ONE call (H1 legacy chat); embeddings ~10 (all small,
  disclosed per step).

## 2026-11-12 — H4 follow-up: CI-caused fix (one more env-dependent test)

- CI `test` job went red at 1d458fe while compose was green: CI has no
  `.env`, so the amended default (fallback OFF) applied and
  test_prompt_injection.py (web-path, no explicit flag) short-circuited.
  Reproduced locally with `-e ENABLE_WEB_FALLBACK=false`. Fix: the M5
  test opts in explicitly (declared contract change; fencing assertions
  unchanged). Commit (this one).
- Full suite now green in BOTH modes: CI-mode (-e ENABLE_WEB_FALLBACK=
  false) **254 passed / 0 failed** AND compose-mode (.env opt-in true)
  **254 passed / 0 failed**. Lesson recorded in evidence: after
  env-default changes, run the FULL suite in CI-mode.

## 2026-11-12 — G1 PART 1 started (Farhad's go received): G1.1 DONE

- Commit (this one): Alembic 0005 — groups (name unique among ACTIVE via
  partial unique index, kind CHECK department|project_team, contact,
  is_active) + group_memberships (composite PK, both FKs CASCADE, role
  CHECK member|editor per C1, added_by SET NULL, added_at) + documents
  (scope CHECK org|group|private; group_id FK ON DELETE RESTRICT;
  uploaded_by FK ON DELETE SET NULL backfilled from owner_id;
  ck_documents_scope_owner_group enforcing D16/C2 shapes; dedupe unique
  extended with group_id). users.role untouched (DB rejects group_editor).
- Tests FIRST: tests/test_groups_schema.py — red before (module absent),
  then green: CHECK combos (3 valid + 8 rejected), kind CHECK, name
  unique-among-active-only, membership role/unique, users.role pin, group
  delete RESTRICTed + memberships CASCADE, user delete C2 (private dies,
  group/org survive, uploaded_by → NULL).
- Full offline suite: **272 passed / 0 failed**. Evidence:
  docs/evidence/g1-evidence.md (G1.1 section, incl. the two test-quality
  failures encountered: varchar(8) vs 'department' probe; stale identity
  map vs DB-side cascades).

## 2026-11-12 — G1.2 DONE (AccessResolver + prefixed tokens; §A8 regression caught + fixed)

- Commit (this one): app/services/access.py — AccessResolver Protocol
  (§A14.3) + DbAccessResolver (audiences_for org + ACTIVE groups +
  user:<self>, recomputed EVERY call; filter_for single $in; can_read
  mirrors + fail closed; is_editor per-group C1). conversations chat wired
  to it. add_documents emits strictly prefixed tokens (org / group:<id> /
  user:<id>), takes group_id, rejects group-without-group / private-without-
  owner. Legacy chat keeps ORG_ONLY_FILTER.
- DECISION #9 precondition verified live first: rag-v2 = 5 vectors, ZERO
  bare-UUID tokens → no migration.
- What failed first (the mandate working): my first wiring built the filter
  AFTER TX1's commit — the B3 pool test caught a §A8 violation (connection
  held across the graph run). Fix: resolver SELECT inside TX1, before the
  commit. Also: a "dangling group" row cannot even be STORED (FK RESTRICT =
  schema-level fail-closed); can_read probes for it go in-memory.
- DECLARED CONTRACT CHANGES: test_retrieval_acl.py + test_documents_b4.py
  bare-UUID pins → prefixed grammar (negative proofs unchanged in strength).
- New tests: audiences 0/1/2 groups + pinned order; revoke-on-next-call
  (same live user); role flip ≠ audience change (C1); archived group in NO
  audience; FULL-chat-path G1-vs-G2 isolation with positive controls;
  admin no-implicit-access until self-join.
- Full offline suite: **279 passed / 0 failed**. Evidence:
  docs/evidence/g1-evidence.md (G1.2 section).

## 2026-11-12 — G1.3 DONE (operator group CLIs + groups service)

- Commit (this one): app/services/groups.py (create/update/delete_group —
  delete refuses while documents reference the group; add/remove_member;
  set_member_role; groups_for_user ACTIVE-only mirroring the resolver;
  members_of; every change audited, ids/roles only, actor None for CLI)
  + app/cli.py create-group / add-member --role / remove-member /
  ingest-group <group> <file> (ownerless group doc per C2, vectors carry
  the prefixed group:<id> token). create_document grew group_id/uploaded_by.
- Tests FIRST: tests/test_groups_cli.py red (6 failed, no module) → green;
  full offline suite **285 passed / 0 failed**. Evidence:
  docs/evidence/g1-evidence.md (G1.3 section).

## 2026-11-12 — G1.4 DONE (admin group endpoints + member-facing routes)

- Commit (this one): 9 routes — admin: GET/POST/PATCH/DELETE
  /api/admin/groups (+members add/patch/delete; archive = is_active
  false; delete confirm-gated, 409 while documents exist, FK RESTRICT
  backstop; missing membership → 404; self-join audited actor==target
  per DECISION #4); member-facing: GET /api/me/groups (ACTIVE only) and
  GET /api/groups/{id}/members (editor 200 / member 403 / outsider-or-
  admin-non-member 404 per DECISION #4). Route inventory +9 consciously;
  the forced-change gate covered all 9 automatically (walks the live
  table). Groups router registered in main.py.
- Tests FIRST: tests/test_groups_api.py (11 red before routes) → green.
  What failed first: removed-membership probes mapped to 422 instead of
  404 (endpoints now check the membership row first); two test-side
  issues (shared cookie jar; identity-map + UUID-vs-string compare).
- Full suite: **296 passed / 0 failed in BOTH compose mode and CI-mode**
  (-e ENABLE_WEB_FALLBACK=false). Evidence: docs/evidence/g1-evidence.md
  (G1.4 section).

## 2026-11-12 — G1 LIVE VERIFICATION DONE (g1.sh 30/0/0 on the final run)

- Commit (this one): scripts/verify/g1.sh — throwaway container + scratch
  db rag_verify_g1 (:8088), namespace pinned multi-user-test AND
  ENABLE_WEB_FALLBACK=false (the amended default; a verify script must not
  ride the operator's .env opt-in). All scenario setup via the operator
  CLIs (ingest-org, create-group ×2, ingest-group ×2, add-member ×2,
  remove-member). Every doc verified by exact vector ids; the alpha
  vectors' read_access probed to be EXACTLY ['group:<alpha-id>'].
- Final green run (10:22:15Z): **PASS=30 FAIL=0 SKIP=0** — A cites
  [g1-note, org-note]; B [org-note, g2-note] with ZERO alpha; admin
  [org-note] only (no implicit access); remove-member alpha alice →
  A's SAME-cookie next question cites [org-note] with retrieval 2→1
  chunks; membership_removed audited; legacy namespace 27=27 (read-only);
  trap deleted 3 vectors by id; rag-v2 externally verified untouched (5).
- Honest disclosure in evidence: THREE runs to green (docker cp dir
  path-class bug → Tavily-detour via the operator's web-fallback opt-in →
  grader ambiguity from the alpha note reading like a competing answer);
  NO app code changed — scenario/script hardening only. Model budget:
  the four mandated conversations (A, B, admin, A-after-revoke) exceed
  the "≤3 real LLM calls" line; deviation DISCLOSED, not silently
  skipped (16 conversations total across all runs, ~3 LLM API requests
  each). Evidence: docs/evidence/g1-evidence.md.

## 2026-11-12 — G1 MUTATION RE-TEST DONE (10/10 killed, zero survivors) — **G1 COMPLETE**

- Commit (this one): scripts/mutation/run-g1-mutations.sh (harness; final
  run below) + docs/review/g1-mutation-report.md. Ten hand-written mutants
  over the four mandated targets, all KILLED: audience (M-A1 archived-in-
  audience, M-A2 self-token-drop, M-A3 org-token-drop), membership
  (M-B1 can_read inverted, M-B2 member-as-editor, M-B3 any-member-matches),
  last-admin lock (M-C1 FOR UPDATE removed → the exact 20/20 H3 red state;
  M-C2 disabled-admins-count → B6 pins), group filter (M-D1 static
  org-only, M-D2 chat-wiring regression). Baseline selection 76/0.
- What failed first: the first harness execution called M-C1/M-C2
  "survived" — a HARNESS bug (empty extra-test argument → the race suite
  never ran for the lock mutants; the 42-test count exposed it). Fixed;
  zero survivors in the final run.
- Full offline suite stands at **296 passed / 0 failed** (both compose and
  CI-mode); live verification 30/0/0 (see the previous entry).

## EXACT NEXT STEP

**G1 (docs/tasks/g1.md PART 1) COMPLETE — STOP and report to Farhad.**
Wait for his review of G1 before ANY further work. Do NOT start G2
(user-facing uploads, quotas, share flow, citations — his explicit rule).

## 2026-11-16 — G2 PART 0 COMPLETE (H7–H13; docs/tasks/g2.md)

| Step | Commit | Proven by |
|---|---|---|
| H7 settings audit — 4 decorative fields REMOVED (sample_kb_dir + dead ingest_sample_kb.py, pinecone_test_namespace, conversation_retention_days, test_database_url); reference test w/ empty allowlist + effect tests for app_name / chat_rate_limit / tavily_key | `9e2d0c9` | RED first (audit names exactly the 4); suite 301 compose AND CI-mode |
| H8 hermetic suite — conftest pins every relied-on setting incl. DATABASE_URL sentinel + 4 caps; poisoned-env + empty-env + .env-present proof trio | `f721439` | Poisoned run found 20 real .env deps (MAX_MESSAGE_LENGTH=7 etc.) → pinned, never test-weakened; 302/302/302 |
| H9 verify scripts pin WEB_FALLBACK=false + test namespace (b2/b3 previously NONE — chat read rag-v2!); rag-v2 compared by EXACT ids before/after in all six | `f238a71` | b5.sh 13/0/0, b2.sh 73/0/0 live (2 LLM calls disclosed); b2 run 1 exposed stale host-env OPENAI guard → fixed |
| H10 operator CLI delete-document <id> (§A9.1, idempotent, audited) — NOT run on real data | `b430da2` | 7 tests red-first; ordering spy proves row-in-'deleting' at vector-delete time |
| H11 last-admin race on DELETE paths (admin delete-user, DELETE /api/me) + production-hook grep | `42f1652` | 40/40 RED on unlocked mutant, 60/60 green locked; suite 349; grep: 1 production-legitimate sleep, 0 test hooks |
| H12 members surface exposes added_by (DECISION #4 visibility) | `eec8e60` | red KeyError → one-line route fix; suite 350 |
| H13 archived-group semantics pinned in §A14.3 (nobody until re-activation; RESTRICT unchanged) | `dc1c90b` | docs-only; behavior already in G1.2 code + tests |

Evidence: docs/evidence/g2-part0-evidence.md. Suite now **350 passed / 0 failed**.

## EXACT NEXT STEP

G2 PART A (user-facing uploads): A1 documents API → A2 race-safe quotas →
A3 parser subprocess + ingest concurrency → A4 storage-rule inheritance →
A5 admin listing (C4 + near-quota) → A6 route gates → live g2a.sh →
mutation re-test → STOP and report to Farhad.

## 2026-11-16 — G2 PART A COMPLETE (docs/tasks/g2.md PART A)

| Step | Commit | Proven by |
|---|---|---|
| A1 user documents API (5 routes: GET/POST /api/documents, GET/PATCH/DELETE /api/documents/{id}) | `c79e40c` | 12 tests red-first; two real catches (SQLAlchemy and/or leak of foreign private docs into listings — fixed with sa_or/sa_and; multipart NUL quirk); inventory +5; suite 362 both modes |
| A2 race-safe quotas (413/409/409/429+Retry-After, admin exempt, USER_UPLOAD_* settings) | `458b19f` + `6b355ec` | locked user-row FOR UPDATE in the row-insert TX; 4-thread race test RED on the unlocked mutant; staging-file flow leaves no rows on rejection |
| A3 parser subprocess (timeout, RLIMIT_AS, page/char caps, zip-bomb guard) + IngestGate | `a1f757c` | 10 tests red-first (spawn machinery, caps via env-crossed settings, gate serialization); Pipe not Queue (feeder thread refused under RLIMIT_AS — found live); wiring pins |
| A4 F1/F3/F6 inheritance on the user route | `f0f8c60` | stored-name/server-generation, no files after rejection, symlink refusals with row removal |
| A5 admin listing: org+group per-document, private aggregates k≥5, near-quota users | `1f57f6b` | red-first vs org-only listing; zero private filenames asserted against 6 owners; B6-era leak test unchanged |
| A6 route gates + 404 sweep | `2f878c8` | inventory+gate landed with A1; unknown-id 404 on every verb |
| behavior pins (no-move service surface, archived-group upload 404) | `64caba1` | A14.8 #5 + H13 write-path |
| mutation re-test (quota/can_read/editor/subprocess) | `a2b7f92` | 13/13 KILLED final run; first-run M-P5 survivor was a harness-selection gap (wiring pin missing) — selection fixed, no product change |
| **live g2a.sh** | `c90836a` + `da0731b` | **45 PASS / 0 FAIL / 0 SKIP**; 2 conversations (budget 4); rag-v2 unchanged by exact ids; legacy 27=27; found+fixed the REAL A3 pipe deadlock (>64KB verdicts, regression test added, suite 395 both modes) |

Suite: **395 passed / 0 failed** in compose mode AND CI-mode.
Evidence: docs/evidence/g2a-evidence.md, docs/review/g2a-mutation-report.md.
Process lessons recorded: commit BEFORE mutation runs; concurrent >> appends
under MSYS are unreliable (per-curl files); namespace-wide list+fetch does
not scale (per-doc probes recompute exact chunk ids from the stored file).

## EXACT NEXT STEP

**G2 PART A COMPLETE — STOP and report to Farhad.** Wait for his review of
Part A (quotas race-safety, parser subprocess limits, admin private-doc
leak check) before ANY further work. PART B (share flow, versions,
governance, citations) is his explicit go/no-go per docs/tasks/g2.md
session 2.

## 2026-11-19 — G2 PART A5 started (Farhad's go received; runs BEFORE Part B)

| Step | Commit | Proven by |
|---|---|---|
| A5.1 upload connection discipline — admin org upload restructured to TX1 (staging → pending row → commit) → ingest with no DB held → TX2; user route already complied, test pins it | `d4dccc9` | pool probe RED first (admin route held its TX across parse/embed: `assert 1 == 0`), then green; admin contract tests unmodified; suite **397 passed / 0 failed** in compose AND CI-mode. Disclosed: legacy /api/ingest (dies at B9) + operator CLI still hold a TX across ingest. |
| A5.2 quota accounting — QUOTA_COUNTED_STATUSES (pending+indexed): failed docs stop consuming quota (bytes+count), admin near-quota view uses the same accounting; deleted-frees-bytes + pending-still-counts pinned; stale-pending sweep (`user_upload_pending_stale_minutes=30`) + `uploads-sweep-stale` CLI | `2c3c9ac` | 7 RED first (failed rows consumed quota; near-quota view listed them; no sweep) → 35 green incl. existing quota/race/CLI suites; suite **406 passed / 0 failed** both modes. What failed first in GREEN: my own test arithmetic (failing upload breached the gate before parse — scenario fixed, no product change). |
| A5.3 mutation-harness safety — `_lib.sh` (refuse dirty tree incl. untracked; per-run mktemp backup; restore from THAT copy with cmp byte-identical assert, never git; crash-safe EXIT trap), both harnesses rewired, source-safe main guard; `selftest.sh` 25 checks | `3815274` | selftest RED 10/15 first (sourcing the old g2a harness STARTED a mutant run — harmless in sandbox, exactly why the guard is mandated) → **25/0 green** offline (no docker). |
| A5.3 addendum: live integration runs of the hardened harness | `8d1996b` + `4a55afd` | RUN 1: 12/13 killed, **M-P1 PATCH-FAILED = real anchor drift** (pre-A3 `proc.join(timeout=...)` died with da0731b) → P1 retargeted to the poll-loop deadline; RUN 2: **13/13 KILLED**, zero RESTORE-FAILED through 14+ real patch/run cycles. |
| A5.4 per-run verify namespaces (b4/b5/b6/g1/g2a, prefix-guarded delete_all cleanup); CHECK 0 rejection-before-embedding proofs; MSYS_NO_PATHCONV guard on all 7 scripts; purge-multi-user-test.sh | `3c45ab3` | **55,598 investigation closed**: multi-user-test held 55,597 (the 2026-11-16 by-id cleanup never completed; killed g2a runs' traps can't survive SIGKILL; census 61 distinct test doc_ids; 414-on-large-fetch reproduced live) → purged 55,597→0 by id in 100-chunks, rag-v2 5 / legacy 27 untouched. Live g2a.sh: **42 PASS / 5 FAIL — all 5 = the Pinecone egress cap (1GB/month) now EXHAUSTED account-wide** (429 on every read; writes+stats work) — reads recover 2026-12-01 or on plan upgrade (Farhad's call). My purge's full-metadata fetch disclosed as a contributor. |
| A5.5 no root-owned files — compose test service now `user: "1000:1000"` + `-p no:cacheprovider` (repo-write-FREE); `no-root-files.sh` check (root+non-world-writable discriminator, source-tree scope, uploads/data INFO-only) | `cf78999` | check RED first (873 historical root-owned cache artifacts, growing 565→873 across today's root-era suites) → writer fix proven by BOTH-mode suites 406/406 with count UNCHANGED 873→873 → purge executed with Farhad's explicit approval (one-shot `--user root`, three passes; git tracked files unharmed) → check **GREEN** (source tree 0). REPORTED not touched: 800 root-owned `uploads/` entries (pre-appuser-era stored files — operator decides). |
| A5.6 RLIMIT_AS explicit degradation — silent `pass` → platform-naming WARNING; AttributeError (resource-without-RLIMIT_AS) now caught; import-safety pinned by a real subprocess test | `443c8a2` | stub-module tests RED first (silent degrade + uncaught AttributeError) → green; parser suite unchanged; suite **409 passed / 0 failed** both modes. |
| A5.7 the four H7 decorative settings confirmed (sample_kb_dir, pinecone_test_namespace, conversation_retention_days, test_database_url) + docs sweep: README's dead `ingest_sample_kb.py` ×2 → operator CLI; PINECONE_NAMESPACE default → rag-v2; .env.example web-fallback template → false (amended D6); dev-testing live-Pinecone section rewritten (machinery gone) | (this commit) | grep sweep CLEAN (only intentional removal notes + design-history rows remain); settings-audit 8/8 (ALLOWLIST still empty); suite 409 both modes. |

Evidence: docs/evidence/g2a5-evidence.md (A5.1–A5.7). **PART A5 COMPLETE —
STOP and report to Farhad.** Pinecone reads capped until 2026-12-01 (or a
plan upgrade): g2a's 5 blocked checks + b4/b5/b6/g1 live re-runs recorded
as PENDING in the evidence. PART B (share flow, versions, governance,
citations) is his explicit go/no-go.

## 2026-11-23 — A5.8 CVE fix (resume session; audit job was red on 76–78)

| Step | Commit | Proven by |
|---|---|---|
| A5.8 opentelemetry-api 1.45.1 → 1.45.2 (CVE-2026-126360 / GHSA-mf5v-w3w3-f6cg; ONE advisory, fix exists on PyPI, no ignore flags) | (this commit) | pip-audit in the rebuilt image: "No known vulnerabilities found"; suite 409/0 compose AND CI-mode; no-root-files.sh PASS; CI run on this commit green (audit+test+sast). Evidence: docs/evidence/g2a5-evidence.md §A5.8. |

CI confirmed: run 45130905445 on ad7adc7 — **audit success, test success,
sast success**. First green audit since run 75.

A5 is now fully closed including CI. Final report: **docs/review/a5-final-report.md**
(A5.1–A5.8 deliverables + evidence paths + the four open items for Farhad).

## EXACT NEXT STEP

**PART A5 COMPLETE and CI green — STOP and report to Farhad.** Wait for his
review of A5 and his PART B go/no-go (docs/tasks/g2.md session 2). Pinecone
read-side checks stay PENDING until 2026-12-01 or a plan upgrade (his call).

## 2026-11-23 — pgvector DESIGN complete (docs/tasks/pgvector-a.md; design only)

| Step | Commit | Proven by |
|---|---|---|
| docs/pgvector-design.md — all 12 mandated sections: inventory (13 production files / ~20 test files / 8 verify scripts / 6 infra items, with file:line refs), VectorStore Protocol + dual-impl period, document_chunks schema (derived access — recommended), exact-first search + HNSW/iterative-scan measurement plan, resolver-as-SQL + RLS second layer (roles, SET LOCAL, fail-closed, bypass tests), hybrid OFF-by-default, embedding provider abstraction (base_url/dim settings; model-change procedure), migration plan (re-embed from uploads/, parity gate BLOCKED on Pinecone reads until 2026-12-01, rollback, 27 legacy vectors + rag-v2 listed for the operator), operations, G2 Part B effect (+ g2.md edits incl. 0006→0007 renumber), test plan, risks/Qdrant-rejected, phased P1–P10 with review checkpoints, 10 DECISIONS FOR FARHAD | (this commit) | Design-only task: NO code, NO migrations, NO data changes; ZERO Pinecone calls (code reading only — the egress cap constraint honored). Settings-audit discipline respected for every new setting named in the design. |

## EXACT NEXT STEP

**pgvector design COMPLETE — STOP and report to Farhad.** Implementation
starts at P1 only on his go, one phase per commit with the §12.3 review
checkpoints (schema P2, RLS P4, parity P6, cutover P7). The parity gate
(P6) additionally needs Pinecone READS — blocked until the A5.4 cap
recovers (2026-12-01) or a plan upgrade; P1–P5 are fully local.

## 2026-11-23 — pgvector PART 0: design amendments (Farhad's DECISIONS #1–#10)

| Step | Commit | Proven by |
|---|---|---|
| docs/pgvector-design.md amended per docs/tasks/pgvector-p1.md PART 0: 0.1 RLS function distinct `p_` params (the column-shadowing bug that would let any group member read ALL group documents), STABLE (not IMMUTABLE), SECURITY INVOKER explicit, NULLIF unwrapping; 0.2 fail-closed corrected to ORG-ONLY + the MANDATED group-A/B bypass test; 0.3 RLS scoped to document_chunks with explicit INSERT/UPDATE/DELETE policies (manage matrix) + cross-audience-write tests; 0.4 AccessContext (user_id | ORG_ONLY) replaces both the token list and the $in dict across Protocol/state/legacy chat; 0.5 orphan-files REPORT-ONLY CLI added (§9, lands with P8); 0.6 the 2000-dim HNSW ceiling of `vector` (halfvec beyond) + DECISION #10 golden-question gate (pgvector ALONE, ≥20 questions, docs/evidence/pgvector-golden.md; Pinecone parity optional — P6 UNBLOCKED from the egress cap) | (this commit) | Design-doc-only diff; §12.4 records all ten decisions as CLOSED/CHANGED; §11.4 mutation M-V6 pins the shadowing regression class. |

## EXACT NEXT STEP

pgvector PART 1 (docs/tasks/pgvector-p1.md): P1 image swap + initdb roles +
runbook + extension test + evidence, one commit, no app behavior change,
no volume deletes, zero Pinecone.

## 2026-11-23 — pgvector P1 complete (docs/tasks/pgvector-p1.md PART 1)

| Step | Commit | Proven by |
|---|---|---|
| P1 image swap: compose db + CI test service → **pgvector/pgvector:pg18** (digest sha256:38681dc6…39782); NEW named volume `pgdata_pgvector` (old `pgdata` unreferenced, NEVER deleted — rollback = revert compose); docker/initdb gains 02-pgvector.sql (extension, fresh volumes) + 03-roles.sh (rag_owner/rag_app, passwords from env, empty-tolerant, baseline grants only); scripts/sql/bootstrap-existing.sql (idempotent, operator+CI path for an EXISTING cluster); docs/db-image-swap.md runbook (dump→new volume→restore→collation check→REINDEX fallback→rollback, operator performs the move); .env.example role-password rows; tests/test_pgvector_extension.py (extension exists + ≥0.8.0) | (this commit) | Fresh-volume path proven LIVE on a tmpfs throwaway over the compose network (operator's pgdata untouched): extension **0.8.7** in rag AND rag_test, both roles LOGIN, PostgreSQL 18.7 (Debian), collation en_US.utf8; suite **411 passed / 0 failed** compose-mode AND CI-mode (409 + 2 new); no-root-files.sh PASS; throwaway removed (`docker rm -f`, zero volumes touched). Evidence: docs/evidence/pgvector-p1-evidence.md; runbook: docs/db-image-swap.md. CI run green (recorded below on confirmation). |

## EXACT NEXT STEP

pgvector P2 (migration 0006 document_chunks) ONLY on Farhad's review of P1
+ the PART 0 amendments. STOP now — the task says STOP after PART 1.

CI confirmed: run 45141247806 on ffe04e8 — **test success, sast success,
audit success** (test job on the pgvector/pgvector:pg18 service with the
bootstrap-existing.sql step; evidence §CI updated).

## 2026-11-23 — pgvector P2 complete (migration 0006 document_chunks) + runbook fix

| Step | Commit | Proven by |
|---|---|---|
| P2: migration 0006 `document_chunks` (PK (document_id, chunk_index); FK documents ON DELETE CASCADE; embedding VECTOR(1536) dimension-LOCKED; embedding_model/embedding_version(1); generated tsvector GENERATED ALWAYS to_tsvector('simple') STORED; page nullable; created_at now()) + app/models/document_chunk.py (Vector UserDefinedType — NO pgvector-python; Computed column) + 12 schema tests RED-first + docs/db-image-swap.md amended per the operator's real run (dump from the OLD volume via a temporary pg-old container — the old db container may already be replaced; pg_dump -f INSIDE + docker cp, restore via docker cp + pg_restore, bootstrap via docker cp + psql -f; PowerShell variants alongside bash; no shell redirection for data files anywhere) | (this commit) | RED: 11/11 failed (table+module absent) → GREEN: 22/22 (12 schema + 10 migration-chain incl. downgrade-to-base through 0006). GREEN-phase failure was test-side (3-dim fixtures vs the locked 1536 column — the lock WORKED) and became the explicit pin test_embedding_dimension_is_locked_at_1536. Full suite **423/0 compose AND CI-mode**; no-root-files.sh PASS. NO new Settings (embedding_dimensions lands at P3 with its first reader — no decorative settings). Evidence: docs/evidence/pgvector-p2-evidence.md. Dev DB note: 0006 applies at the operator's next app start, not applied by the session. |

## EXACT NEXT STEP

pgvector P3 (VectorStore Protocol + PgVectorStore exact-search + contract
tests on BOTH backends, Pinecone still default) ONLY on Farhad's review of
P2. STOP now — checkpoint: "Farhad reviews schema".

CI confirmed on the P2 commit: **test success, sast success, audit success**
(evidence §CI updated).

## 2026-11-23 — pgvector P3 complete (VectorStore Protocol + PgVectorStore, both-backend contract)

| Step | Commit | Proven by |
|---|---|---|
| P3: app/rag/vector_backend.py (runtime_checkable VectorStore Protocol; PineconeVectorStoreAdapter wrapping the existing functions verbatim, tokens via the resolver, copy/count = DECLARED NotImplementedError — no Pinecone primitive, reads cap-blocked; PgVectorStore exact KNN with the derived access predicate, own short session per op, injectable lazy embedder, ONE-transaction replace, INSERT…SELECT copy; get_vector_store_backend factory) + AccessContext/ORG_ONLY in access.py (DECISION #3) + vector_store/embedding_dimensions settings with production readers + conftest H8 pins + 27-test both-backend contract suite (RED first: 26 collection errors; GREEN-phase failures were test-side: split-session commit in the copy test, count-based assertions impossible on the Pinecone leg → search-based + declared gaps) | (this commit) | Contract suite **27 passed / 3 declared skips** — SAME fixtures + resolver on BOTH legs = the first Python-vs-SQL parity matrix: ORG_ONLY⇒org-only, 1-group⇒org+own+that group, archived-group⇒nobody (H13), membership-revoke⇒next-search (parity), replace/delete idempotence, missing-context refusal, k truncation, copy carries embeddings (pg), FK refusal (pg), metadata contract (pg: page+created_at). Settings effects proven (factory selection + dimension gate). Full suite **450 passed / 3 skipped** compose AND CI-mode; no-root PASS. Pinecone stays the default; NO caller rewired (P5). Evidence: docs/evidence/pgvector-p3-evidence.md. |

## EXACT NEXT STEP

pgvector P4 (RLS on document_chunks: policies + rag_app switch preparation +
bypass/write-policy suites) ONLY on Farhad's review of P3. STOP now.

CI confirmed on the P3 commit (4fcda8d): **test success, sast success,
audit success** (evidence §CI updated).

## 2026-12-07 — pgvector P4 complete (RLS on document_chunks) — resumed from the interrupted session

| Step | Commit | Proven by |
|---|---|---|
| P4: migration 0007 (app_can_read_chunk/app_can_manage_chunk — STABLE, SECURITY INVOKER, distinct p_ params per PART 0 0.1; ENABLE RLS without FORCE per DECISION #2; SELECT+INSERT/UPDATE/DELETE policies TO rag_app) + scripts/sql/rls-bootstrap.sql (default privileges + ownership handover + grants; TRUNCATE deliberately ungranted) + 03-roles.sh fresh-volume parity + compose/CI two-role switch (DATABASE_URL→rag_app, ALEMBIC→rag_owner, TEST_ADMIN_URL→bootstrap) + conftest three-URL split (migrate as owner, truncate via bootstrap, tests run AS rag_app under real RLS) + vector_backend: write/copy/count methods take AccessContext, PgVectorStore._begin sets app.user_id transaction-LOCAL as first statement (§5.3) | (this commit) | RED first: the four §5.5 core assertions executed directly at 0006 — no-context read saw ALL rows, alice saw GB's chunk (the mandated shadowing-class leak), no-context INSERT succeeded, bob saw alice's secret — then rebuilt through the REAL 0007 upgrade and the identical probe returned org-only. Full suite **474 passed / 3 skipped** compose AND CI-mode (450 + 24 RLS tests); no-root-files.sh PASS. Zero Pinecone calls, zero LLM/embedding calls. |
| Session's own gaps closed before the green run (found by cross-checking the design, not by failing tests): §5.5 #2 RESET-app.user_id-mid-transaction test and §5.5 #7 exact cross-user visible-set test ADDED to the RLS suite (24 total); count_chunks gained context (a context-less count under RLS sees only org rows — the copy test's assertion had degenerated to vacuous 0==0; DECLARED); test_pgvector_schema behavioral tests moved to the new privileged admin_session fixture (they pin DDL semantics, not access — DECLARED); FK-refusal contract test widened to the RLS-first refusal (DECLARED); contract-suite seeding names the actor the write policy expects (org=admin, group=editor). | (same commit) | Declared contract changes enumerated in docs/evidence/pgvector-p4-evidence.md §"Declared contract changes" — none weakened; the count fix makes the assertion STRICTER (== 1 pinned). |
| Evidence | (same commit) | docs/evidence/pgvector-p4-evidence.md: deliverables table, the RED probe record (commands/expected/actual), GREEN table, §5.5 coverage map, contract-change declarations, environment disclosures (Docker started; rag_test truncate incl. alembic_version re-stamp; dev `rag` DB and Pinecone untouched). |

Operator handoff (docs/db-image-swap.md §"P4 upgrade note", NOT executed by
the session): run scripts/sql/rls-bootstrap.sql on `rag` AND `rag_test`
before the first `docker compose up -d app` with this code — the app
connects as rag_app and startup migration 0007 needs rag_owner to own the
tables. rag_test is ALREADY bootstrapped (roles from the 2026-11-23 swap,
rls-bootstrap + 0007 applied this session).

CI confirmed on the P4 commit (00d80d4): run 47785957583 — **test success,
sast success, audit success** (evidence §CI updated; the CI job exercised
the fresh-cluster path with BOTH bootstrap SQL files before the suite).

## 2026-12-07 — pgvector P4b complete (the 0007 admin-overreach hole fixed by 0008; docs/tasks/pgvector-p4b.md)

| Step | Commit | Proven by |
|---|---|---|
| P4b tests FIRST: the 9 mandated hole-proving tests + the org-manage guard (10 new/rewritten in tests/security/test_document_chunks_rls.py; world grows eve=disabled owner, gina=disabled member, ga2=archived group + frank=its editor); contract-suite `_seed` seeds the archived group's chunk through the PRIVILEGED engine on the pgvector leg (no app actor may write it after the fix) | (this commit) | RED executed at 0007: **9 failed / 52 passed / 3 skipped — exactly the nine mandated tests**, carol (active admin) saw `alice secret`/`bob secret`/`eve secret` + all group chunks (trace in evidence). |
| Migration 0008 (NEW; 0007 never edited): app_can_manage_chunk rewritten (every branch ACTIVE; private=owner, group=ACTIVE-group editor — also closing the missed g.is_active write hole, org=active admin; NO admin branch for private/group) + ACTIVE-user checks in app_can_read_chunk's user branches (the (a)7 read half — interpretation DECLARED) + p_chunks_read = app_can_read_chunk ONLY; downgrade restores the EXACT 0007 bodies | (same commit) | GREEN: 61/3 on the two suites, then **484 passed / 3 skipped compose AND CI-mode** (474 + 10). Declared contract change (d): the C3 chunk-level pin rewritten to the documents-row CASCADE (strength-preserving — admin chunk-row powers gone, delete-any capability preserved through the sanctioned path). |
| P4b (e): the (SELECT current_setting …) wrapper benchmarked and REJECTED | (same commit) | scripts/sql/p4b-current-setting-bench.sql (rule fixed pre-run, self-cleaning, policy DDL inside a ROLLBACKed transaction): 10k synthetic chunks, rag_app under a group-member identity — Q1 count median 2.468 ms bare vs 2.442 ms wrapped (~1.1% ≪ the 10% bar); Q2 kNN ~1030 ms both (noise). KEEP BARE; post-run probes: policy = bare form, 0 bench rows. |
| Evidence + design refresh | (same commit) | docs/evidence/pgvector-p4b-evidence.md (RED table + trace, GREEN table, benchmark numbers, declarations, disclosures); docs/pgvector-design.md §5.2 SQL blocks amended to the 0008 shapes per the review; runbook note now says migrations 0007+0008. no-root-files.sh PASS. Zero Pinecone/LLM calls. |

## EXACT NEXT STEP

**P4b COMPLETE — STOP and report to Farhad.** His RLS review reopened and
closed the admin-overreach hole; the §12.3 checkpoint remains HIS: P5
(seam switch — AccessContext into graph state, A14.8 suite green with the
declared pin changes) starts only on his go. Mutation targets
M-V5/M-V6/M-V7 still queued for a consolidated pass. Watch CI on the P4b
commit; update evidence §CI on confirmation.

CI confirmed on the P4b commit (c826a30): run 47792570035 — **test
success, sast success, audit success** (evidence §CI updated).

## 2026-12-07 — pgvector P5 started: P5.1+P5.2 DONE (merged — atomic contract change)

Task: docs/tasks/pgvector-p5.md (approved). The task file's P5.1 and P5.2
landed as ONE commit: get_retriever's context refusal cannot go green
while workflow.py still passes the old dict — dispatch + refusal + graph/
route wiring are one contract change. Both RED sets were recorded BEFORE
the implementation; per-step commits continue at P5.3.

| Step | Commit | Proven by |
|---|---|---|
| P5.1+P5.2: vectorstore.py dispatchers (get_retriever(context) refuses None/{}/old-dict, dispatches pinecone→pinecone_retriever(adapter.filter_for) / pgvector→_ContextRetriever ≡ store.search; add_documents/delete_document_vectors dispatch with context — TRANSITIONAL default None until P5.3, declared; legacy bodies renamed _pinecone_*; the dead ids-list return → chunk count) + adapter.filter_for public (the ONLY $in builder) + state access_context (retrieval_filter GONE) + ask(question, access_context) + conversations TX1 = AccessContext(user.id) NO DB read (audiences at search time; revoke ⇒ next search) + legacy chat ORG_ONLY | (this commit) | RED first: P5.1 gates 4/4 (context-as-filter crash; the old dict HONORED — the hole; setting ignored; TypeError on context kwarg), P5.2 gates 10/10 (state shape, the two b4 route pins, all six graph_routing ask calls, M5 fencing). GREEN: full suite **489 passed / 3 skipped** compose AND CI-mode (484 + 5 seam/state gates); the ACL spy pins the CONTEXT and, via the real adapter, the exact audience set. Declared changes 1–5 + the get_sessionmaker test binding are in docs/evidence/pgvector-p5-evidence.md. No new settings/deps; Pinecone still default. |

## EXACT NEXT STEP

**P5.3** — every add/delete caller names its actor (the 10-site table in
docs/tasks/pgvector-p5.md): fake-store context pins RED first, then wire
the callers, make the context kwarg REQUIRED (transitional default
removed — declared), C6/A9.1 ordering pins unchanged green, full suite
both modes, commit+push+CI, PROGRESS entry. Then P5.4 (pool discipline),
P5.5 (resolver filter_for deletion + $in-pin rewrites), P5.6 (Pinecone
quota preflight → live b2.sh + g1.sh).

## 2026-12-07 — pgvector P5.3 DONE (every add/delete caller names its actor)

| Step | Commit | Proven by |
|---|---|---|
| P5.3: the 10-site context wiring (user routes → owner context; admin routes → acting-admin context; /api/me → the user's own; CLI ingest/delete/sweep + legacy ingest → ORG_ONLY with the functools.partial binding into retry_stuck_deletes; service signature unchanged) + the TRANSITIONAL context=None default REMOVED (add/delete now REQUIRED keyword — declared) + 5 new actor pins (upload/delete contexts, admin upload, CLI sweep ORG_ONLY, legacy ingest ORG_ONLY) + the me-delete pin's dead admin_module patch replaced by the seam module path (declared) | (this commit) | RED first: **10/10 actor pins failed** against the unwired callers (KeyError/None/missing-context — recorded per test in evidence). GREEN: full suite **494 passed / 3 skipped** compose AND CI-mode (489 + 5); C6 call-order and §A9.1 row-in-'deleting' pins untouched and green; no-root-files.sh PASS. The P7 ledger (actorless/admin-delete-any on pgvector) unchanged and recorded in the task file. |

## EXACT NEXT STEP

**P5.4** — pool discipline extended to the search path: counting
session_factory in the adapter (RED: sessions_opened must be 1 per
user-context search, closed before the retriever returns, checkedout()==0
after ask() incl. a slow fake search; ORG_ONLY opens zero), A5.1 probes
unchanged, full suite both modes, commit+push+CI, PROGRESS entry. Then
P5.5, then P5.6.

## 2026-12-07 — pgvector P5.4 DONE (pool discipline gates at the seam)

| Step | Commit | Proven by |
|---|---|---|
| P5.4: two regression pins in tests/test_retrieval_seam.py — a counting session factory over the REAL test engine proves a user-context search opens EXACTLY ONE short session, closed BEFORE the retriever runs, peak 1 concurrent, nothing held after ask() (with a 0.05s slow fake search); ORG_ONLY opens ZERO sessions (D8). DEVIATION DISCLOSED: the task file's RED expectation was invalidated by the merged P5.1+P5.2 step (session-per-search was implemented there) — the gates are regression pins and passed on arrival; recorded in the evidence, nothing weakened. | (this commit) | Full suite **496 passed / 3 skipped** compose AND CI-mode (494 + 2 gates); A5.1 upload pool probes unchanged and green. |

## 2026-12-07 — pgvector P5.5 DONE (the $in dict is adapter-owned)

| Step | Commit | Proven by |
|---|---|---|
| P5.5: resolver filter_for DELETED (Protocol + DbAccessResolver — dead after P5.1/P5.2; ORG_ONLY_FILTER stays adapter-internal until P10) + the new seam gate (not hasattr(DbAccessResolver, "filter_for") AND hasattr(PineconeVectorStoreAdapter, "filter_for") — RED while the method existed) + the pin re-targets (access_resolver audiences pins, admin-no-implicit via audiences_for, ACL admin pin asserting audience list AND the adapter's exact $in rendering, fail-closed loop on token lists, b4 resolver pins) — all same-set, same-strength, declared | (this commit) | Full suite **497 passed / 3 skipped** compose AND CI-mode (496 + 1 gate); no-root-files.sh PASS. |

## 2026-12-07 — pgvector P5.6 PARTIAL (Pinecone healthy; OpenAI key EXPIRED — operator action)

| Step | Commit | Proven by |
|---|---|---|
| P5.6 preflight: Pinecone READS RECOVERED (rag-v2=5, legacy=27, multi-user-test=0, total 32 — pristine). b2.sh run 1: 15/58 — script gap (scratch DB lacked CREATE EXTENSION vector → migration 0006 failed at startup; predated pgvector); FIXED in b2.sh + g1.sh (script-side, bash -n clean). b2.sh runs 2+3: **72 PASS / 1 FAIL** — the FAIL is the legacy-chat REAL LLM call: OpenAI 401 `expired_secret_key` (verified via the free /v1/models probe with the same .env key; the key worked 2026-11-16). rag-v2 exact-id guard PASSED both runs. g1.sh NOT RUN (4 real conversations — same blocker). | (this commit) | docs/evidence/pgvector-p5-evidence.md §P5.6 (preflight counts, the script fix, the OpenAI response, the clean F4-style failure). OPERATOR: replace OPENAI_API_KEY in .env, then re-run `bash scripts/verify/b2.sh` + `bash scripts/verify/g1.sh`. Dev note recorded: the operator already executed the P4 upgrade note (rag at 0008, chunks owned by rag_owner, app healthy on the two-role split, /api/health 200). Offline suite fully green (497/3 both modes) — the stop rule's satisfied fallback. |

## 2026-12-07 — pgvector P5 HOTFIX: default session factory yielded sessionmakers (g1.sh live find)

| Step | Commit | Proven by |
|---|---|---|
| P5.6 closure context: OPENAI key replaced by the operator — b2.sh **73/0/0** (legacy chat real LLM 200). g1.sh **26/5**: all four authenticated conversations errored (source_used=None) while ORG_ONLY worked. ROOT CAUSE (reproduced in a throwaway): the adapters bound the DEFAULT factory as `get_sessionmaker` — a factory OF session factories — so `self.session_factory()` returned the SESSIONMAKER and every user-context search raised `'sessionmaker' object has no attribute 'execute'` (ORG_ONLY is session-free, hence green). Latent since P3; live only after P5.2 wired authenticated chat through the adapter; offline tests all inject per-call-Session factories, so the default shape was never exercised. FIX: both adapters normalize the default (`get_sessionmaker()`) to the call→Session contract; PgVectorStore's identical latent bug fixed too. Two RED-first gates faking db.py's two-level shape; the three tests that patched get_sessionmaker with the old shape re-shaped to the real contract (declared). | (this commit) | RED 2/2 → GREEN; full suite **499 passed / 3 skipped** compose AND CI-mode; LIVE proof in a disposable container: `filter_for(user)` renders the correct $in on the DEFAULT factory and an end-to-end authenticated chat returns `source_used=private_kb, citations=['note.txt']` (1 LLM call + ~4 embeddings, disclosed; container/scratch DB removed). Evidence: docs/evidence/pgvector-p5-evidence.md §"P5 hotfix". |

## EXACT NEXT STEP (updated)

P5.6 CLOSED 2026-12-07: the operator replaced the OpenAI key and re-ran
both scripts after the hotfix — **b2.sh 73/0/0 (12:28:57Z), g1.sh
31/0/0 (13:08:51Z)** — A cited org+alpha, B org+beta, admin org-only,
remove-member revocation proven live, rag-v2 and legacy namespaces
untouched. **P5 (P5.1–P5.6) COMPLETE.** Evidence: §P5.6 + §"P5 hotfix"
in docs/evidence/pgvector-p5-evidence.md.

## 2026-12-07 — pgvector P6 started (Farhad's decisions recorded; next: P6.1)

DECISIONS (docs/tasks/pgvector-p6.md header, amended this commit): (1)
synthetic/sample golden corpus ONLY — the 2 sample-KB docs + ~10–12
committed synthetic documents, gated in an ISOLATED SCRATCH database
(rag_verify_golden pattern, dropped by the wrapper's trap); dev `rag`
stays clean (no backfill run, no eval rows); (2) ZERO Pinecone — no
namespace, no calls; enforced structurally by blanking PINECONE_API_KEY
in every P6 container; (3) dev-DB dead rows untouched — the backfill's
skip rules prove the disposition offline.

## EXACT NEXT STEP

**P6.1** — the backfill CLI (tests/test_backfill_chunks.py RED first):
same-pipeline re-parse (load_file + chunk_documents), owner-engine
writes (ALEMBIC_DATABASE_URL; RLS fail-closed control as rag_app + owner
bypass proof on rag_test), idempotent replace-per-document, skip rules
(failed/missing-file rows — the dev dead-row dispositions), audit
events, --dry-run. Full suite both modes, commit+push+CI, PROGRESS.
Then P6.2 (corpus+questions), P6.3 (seeder+gate runner), P6.4 (live
wrapper run → docs/evidence/pgvector-golden.md → STOP).

## 2026-12-07 — pgvector P6.1 DONE (backfill-chunks CLI)

| Step | Commit | Proven by |
|---|---|---|
| P6.1: app/services/backfill.py + `python -m app.cli backfill-chunks [--dry-run]` — source = stored files + documents rows (NEVER Pinecone, DECISION #5); re-parse via the SAME pipeline (load_file + chunk_documents); owner-role writes (CLI resolves ALEMBIC_DATABASE_URL, §5.3 bypass) with replace-per-document in ONE transaction (idempotent); skip rules status:*/file_missing/parse_failed:<class> reported, never raised (the dev dead-row shapes); content-free chunks_backfilled audit (actor NULL); --dry-run writes nothing. The RLS fail-closed CONTROL pins that the identical rag_app/no-actor write is DENIED — the owner path is required, not theater. | (this commit) | RED first: 9/9 tests failed (module absent). GREEN: **9/9**; full suite **508 passed / 3 skipped** compose AND CI-mode (499 + 9). No live run on dev (DECISION 1 — dev stays clean); the live exercise happens in P6.4's scratch-DB gate. |

## EXACT NEXT STEP

**P6.2** — the committed golden corpus + questions:
scripts/eval/pgvector_golden/corpus/*.md|txt (~10–12 synthetic docs:
product specs with model numbers + near-collisions, German/English
technical notes, a markdown table, cross-doc overlapping vocabulary, ≥2
GROUP-scope docs) + questions.json (≥20 entries: ≥6 de, ≥3
model_number, ≥2 table, ≥3 on the two sample-KB docs, org+group
contexts) + a manifest-validation test (RED first: files absent).
Then P6.3, P6.4.

## 2026-12-07 — pgvector P6.2 DONE (golden corpus + question set committed)

| Step | Commit | Proven by |
|---|---|---|
| P6.2: scripts/eval/pgvector_golden/ — 12 synthetic documents (PKM-4711/-4811 datasheets with deliberate near-collisions, EN spare-parts with a table, DE Wartungsanleitung, EN maintenance-plan TABLE, EN error codes vs DE Fehlercodes, DE VPN-Token guide vs the sample handbook's VPN, onboarding checklist, DE Versand, 2 GROUP-scope team docs) + manifest.json (golden-team group, golden-member, the 2 sample-KB docs referenced BY PATH into uploads/ — read-only) + questions.json (23 questions: 10 de, 5 model_number, 2 table, 5 sample-doc, 2 group-context). Manifest-validation gates pin the shape: ≥10 small docs (≤6000 chars), ≥20 questions with the dimension minimums, every expected doc resolves, group-context questions expect group docs and org questions expect NON-group docs (RLS-visibility consistency), sample paths stay under uploads/ and exist. | (this commit) | RED first: 4/4 gates failed (files absent). GREEN: 4/4. |

## EXACT NEXT STEP

**P6.3** — the seeder + gate runner (offline tests RED first):
scripts/eval/pgvector_golden/seed.py (privileged-engine row writer:
documents/groups/memberships from manifest+corpus, storage_path →
committed files/uploads paths) and scripts/eval/run_golden_gate.py
(loads questions.json, ORG_ONLY / group-member AccessContexts,
PgVectorStore.search top_k=4, expected-doc-in-top-k pass rule, markdown
table + verdict; a deliberately seeded MISS must produce FAIL — the
gate's own red-run). Full suite both modes, commit+push+CI. Then P6.4.

## EXACT NEXT STEP

**Operator: replace the expired OPENAI_API_KEY in .env, then re-run
`bash scripts/verify/b2.sh` and `bash scripts/verify/g1.sh`** (expect
PASS/0 FAIL both; LLM spend disclosed). With those green, P5 is COMPLETE
— STOP and report; Farhad reviews the seam before P6 (backfill + the
golden-question gate). No further session work until then.

CI: every P5 push green — 47801215379 (87fa1cb), 47805613004 (b3de468),
47807915232 (e2fb3a7), 47810582937 (0676309), 47815878416 (bdfb7c5) —
test/sast/audit success each (evidence §CI updated).

## 2026-12-10 — P6 COMPLETE (resumed session: hermetic fix + P6.3 + P6.4 live gate PASS)

The 2026-12-07 session hit its limit mid-P6.3-prep. Resumed cleanly from
PROGRESS + git log: no leftover containers or scratch DBs (rag_verify_*
absent; dev `rag` 0 chunks / 4 docs exactly as P6.0 recorded). What the
interrupted session left uncommitted was the ROOT-CAUSE fix for CI runs
47837111533/47836038491 (cdd5ff7/b451d37 test-job failures: on CI,
uploads/ existed only because earlier tests polluted it, un-skipping the
golden-corpus sample-path check):

| Step | Commit | Proven by |
|---|---|---|
| Hermetic upload_dir (finish the interrupted fix): autouse fixture pins settings.upload_dir into tmp_path for EVERY test | `af85377` | Full suite **512 passed / 3 skipped** BOTH modes; CI run 48512832259 **success** (first green since 0c2f0f1); no-root PASS |
| P6.3 seeder + gate runner + live wrapper (RED→GREEN) | `455ef69` | RED executed first: **12/12 failed** (FileNotFoundError on all three absent files). GREEN: gate+corpus 16/16; full suite **524 passed / 3 skipped** (512+12) BOTH modes; no-root PASS. seed.py (privileged-engine world writer, idempotent, REFUSES dev `rag` — DECISION 1), run_golden_gate.py (DECISION #10 runner: context-shaped searches, expected∈top-k, markdown verdict, exit-code gated), pgvector-golden.sh (scratch rag_verify_golden: bootstrap via the CI-parity two-role path, PINECONE_API_KEY blanked with printed proof, sample-file preflight, trap drops the DB), conftest TOP_K=4 pin (H8 discipline) |
| P6.4 LIVE gate (this commit) | (this commit) | `bash scripts/verify/pgvector-golden.sh` — **GATE PASS 23/23, every expected document rank 1** (top_k=4, pgvector ALONE). Scratch DB created → bootstrapped → seeded (14 docs: 12 synthetic org, 2 group, 2 sample-KB BY REFERENCE) → backfilled by the owner role (14/0 skipped, 17 chunks) → gated → DROPPED by the trap (post-run probes: no scratch DB, no container). Dev `rag` guard 0/4 BEFORE==AFTER (DECISION 1). PINECONE blanked 0 bytes (DECISION 2). ZERO LLM; **40 embeddings disclosed** (17 corpus + 23 queries; the two failed wrapper runs billed nothing — both were wrapper-side: a host-python \r artifact in the preflight, then the quoted-OPENAI_API_KEY compose-dotenv gap; role passwords unquoted → no cluster drift). Evidence: docs/evidence/pgvector-golden.md + docs/evidence/pgvector-p6-evidence.md (P6.0–P6.4) |

## EXACT NEXT STEP

**P6 COMPLETE — the golden-question gate PASSED live (23/23, all rank 1).
STOP and report to Farhad.** He reviews docs/evidence/pgvector-golden.md
(the §12.3 parity-phase checkpoint). P7 (the cutover flip: VECTOR_STORE
default → pgvector, the §A9.1 machinery removal, the operator-CLI
reconciliation) starts ONLY on his go — one phase per commit with the
§12.3 checkpoints. The P6/P7 reconciliation ledger in
docs/evidence/pgvector-p6-evidence.md lists exactly what stays open.
Watch CI on the P6.4 commit; update the evidence §CI on confirmation.

## 2026-12-10 — P7 STARTED: Farhad's go + task file draft (docs only)

- Farhad reviewed the P6 golden report and issued his P7 decisions
  (recorded in the task file header): (1) P7 approved — flip the
  `vector_store` default to pgvector (pinecone selectable until P10),
  remove the §A9.1 two-system machinery for the ON DELETE CASCADE, and
  reconcile the P5/P6 ledger paths; (2) the 800 root-owned uploads/
  entries + the 2 dev dead rows stay untouched during P7 (separate
  operator session). Golden gate PASS 23/23 accepted as meeting
  DECISION #10 in full.
- Commit (this one): docs/tasks/pgvector-p7.md — P7.0 reality probes,
  P7.1 the flip (declared contract changes + mandatory CI-mode suite
  run, H4 lesson), P7.2 the §A9.1 collapse (tests-first CASCADE proofs,
  migration 0009 drops 'deleting' from ck_documents_status, one-
  transaction delete_document, the five caller sites enumerated,
  backend-design §A9.1 rewrite), P7.3 actorless write reconciliation
  (owner-factory operator CLIs per §5.3/DECISION #2; legacy /api/ingest
  actor per DECISION FOR FARHAD #2), P7.4 verify-script reconciliation
  + live runs (7 scripts; per-script LLM/embedding budget disclosed),
  P7.5 the consolidated RLS mutation pass (M-V1–V7 in P7 with a
  per-mutant throwaway DB for the SQL mutants; M-V8/M-V9 explicitly P8;
  M-V10 already killed in P6), P7.6 evidence + ledger-closure table +
  STOP for the "Farhad approves cutover" checkpoint. FIVE DECISIONS FOR
  FARHAD require answers before code: 0009 approval, legacy-ingest
  actor, mutation placement confirmation, script breadth, P10
  sequencing.

## EXACT NEXT STEP

**STOP — present the P7 plan to Farhad for review.** NO application
code until he answers the five decisions in docs/tasks/pgvector-p7.md.
Then P7.0 probes → P7.1 flip → P7.2 §A9.1 collapse → P7.3 actorless
reconciliation → P7.4 scripts+live → P7.5 mutations → P7.6 evidence,
one commit per step, STOP again at the "Farhad approves cutover"
checkpoint.

## 2026-12-10 — P7.1 DONE (the cutover flip: vector_store default → pgvector)

| Step | Commit | Proven by |
|---|---|---|
| P7.0 reality probes (read-only): dev rag at 0008, document_chunks 0 / documents 4, **status='deleting' rows 0** (0009 precondition met), rag-v2 = 5 / legacy = 27 by EXACT ids (read-only list+fetch; snapshot saved for the post-P7.4 compare), .env has NO VECTOR_STORE override | (this commit) | probe outputs in the P7 evidence (written at P7.6) |
| P7.1 the flip: config.py default "pinecone" → **"pgvector"**; conftest H8 pin VECTOR_STORE=pgvector (the suite runs what production runs); contract-suite default-selection pin flipped (both branches + unknown-value refusal kept); the five default-path tests that flow through the fake Pinecone index OPT IN to `vector_store="pinecone"` (DECLARED, strength-preserving — they pin the §8.3 rollback adapter's ACL/pool discipline until P10, each docstring says why); NEW default-path pool gate `test_pgvector_default_ask_opens_one_short_session_and_holds_nothing` (§A8 on the PRODUCT path: user AND ORG_ONLY context, one short session per ask, nothing held across the slow embed or after, positive control cites the org chunk); docs sweep (README + .env.example + dev-testing.md — each rollback-window-marked) | (this commit) | The H4-mandated CI-mode-first run exposed EXACTLY the 5 enumerated RED (two seam pool gates, two ACL chat-path gates, one delete-scope gate — all patched `vs.get_vectorstore` fakes) → declared opt-ins + the new default gate → full suite **525 passed / 3 skipped** (524 + 1) in compose AND CI-mode. What the new gate caught in its own first run: a phantom-document doc_id is RLS-DENIED at chunk INSERT (the manage policy JOINs documents — fail-closed) → the test seeds a real documents row first, like the contract suite. |

## 2026-12-10 — P7.2 DONE (the §A9.1 collapse + migration 0009)

| Step | Commit | Proven by |
|---|---|---|
| RED first (14 failed): new tests/test_a91_cascade.py (absence pins for begin/complete_delete + retry_stuck_deletes + list_stuck_deletes + the documents-retry-deleting CLI; 0009 refusal probe; CASCADE proofs for the user route, admin org AND the LEDGER CASE admin-GROUP delete, purge via the existing admin tests, the user-row CASCADE with exact chunk counts; the service-level file/audit pins) + rewritten machinery pins (cli delete tests, b4 file-safety pins re-targeted to delete_document, documents-api actor→audit rewrite, quota/storage-rules spy removal, the sweep-outage test REMOVED as DECLARED — its subject, the two-system ordering + restartability, is removed by design §8.4; kept as a named placeholder) | (this commit) | the RED run recorded before implementation |
| Migration 0009 (NEW; 0008 never edited): ck_documents_status loses 'deleting' (ADD CONSTRAINT validates loudly — a lingering row fails the upgrade, never silently rewritten); downgrade restores the EXACT 0008 four-value CHECK (probe: at 0008 'deleting' inserts, at head refused — tests/test_migrations.py, placed BEFORE the base-downgrade test per that module's finalizer invariant); model CHECK updated in the same commit | (same commit) | chain probe green |
| The collapse: documents_service.delete_document (ONE transaction: row + content-free audit + F1 file rules; complete_delete/begin_delete/list_stuck_deletes/retry_stuck_deletes DELETED); five caller sites reconciled (user route, admin delete-ANY, the delete-user + purge + me per-doc VECTOR loops removed — file removals kept, storage_path known only while rows live); cli delete-document simplified; documents-retry-deleting removed; backend-design.md §A9.1 rewritten (history preserved) | (same commit) | full suite **531 passed / 3 skipped** (525 + 6 net) compose AND CI-mode; no-root PASS |
| GREEN-phase findings (test-side, disclosed): the chunk COUNT probe must be PRIVILEGED (the P4 lesson again — a context-less count under RLS reads 0 for private/group even when present, making post-delete asserts vacuous); the identity-map rule (capture ids BEFORE expire_all on deleted rows); the migration probe's module position (after the base-downgrade test = run at base); + the stale vector-spy patches in 4 more files found by the full-suite CI-mode run | (same commit) | enumerated here + in the P7 evidence |

## 2026-12-10 — P7.3 DONE (the actorless write reconciliation — the last P5/P6 ledger items)

| Step | Commit | Proven by |
|---|---|---|
| RED first (4/4): the operator-CLI owner-backend pins (the ingest-group write crosses `app.cli._operator_backend`; `_operator_backend()` resolves ALEMBIC_DATABASE_URL with the DATABASE_URL fallback) + the legacy-ingest actor rewrite (writes as ONE designated ACTIVE ADMIN — Farhad's decision (a) — never ORG_ONLY) + the 503 fail-closed probe (no active admin → 503 BEFORE any row or file); the fail-closed CONTROL (the identical ORG_ONLY chunk write as rag_app is RLS-denied) passed on arrival — a regression pin, disclosed | (this commit) | RED run recorded |
| Implementation: cli.py `_operator_backend()` (owner URL via ALEMBIC_DATABASE_URL → the §5.3/DECISION #2 sanctioned bypass; identical behavior on the Pinecone rollback adapter, whose factory is resolver-only) wired into `_ingest_one` (ingest-org/ingest-group/ingest-private); routes.py `_legacy_ingest_actor(db)` (earliest-created ACTIVE ADMIN, 503 fail-closed) placed AFTER every cheap client-error gate (client errors never depend on server state) and BEFORE any row or file | (same commit) | GREEN: full suite **534 passed / 3 skipped** (531 + 3 net) compose AND CI-mode |
| GREEN-phase disclosures (test-side): the flow tests that reach the actor gate need a seeded active admin (the pipeline module got an autouse admin fixture; the privacy/traversal/admin-key/legacy-flow tests seeded one each; the actor gate's position was corrected once — before it, client-error tests answered 503 instead of 413/415); one wrong patch target in the owner-URL pin (vector_backend.get_sessionmaker is never called when a factory is passed — the impl resolves via app.core.db, the test now patches the right module) | (same commit) | enumerated here + the P7 evidence |

## 2026-12-10 — P7.4 DONE (verify scripts reconciled + all seven live runs green)

| Step | Commit | Proven by |
|---|---|---|
| All seven verify scripts reconciled for the pgvector default (Farhad's decision 4): two-role scratch-DB bootstrap (extension + bootstrap-existing + rls-bootstrap, the CI-parity path — b3/b4/b5/b6/g2a LACKED even the extension), containers run as rag_app + ALEMBIC as rag_owner (RLS exactly as production — the B-era scripts ran the bootstrap SUPERUSER, which RLS never binds: post-flip they would have verified a non-production shape), Pinecone namespace machinery/traps/stats guards REMOVED (dead code — no Pinecone write path), vector proofs → exact document_chunks row probes (privileged) + store-level audience-set probes, rag-v2/legacy guards at BATCH level | (this commit) | bash -n × 7; the live runs below |
| LIVE RUNS (sequential; per-script spend disclosed): **b5 12/0/0** (1 real LLM call), **b6 43/0/0** (0 LLM), **b2 72/0/0** (1 real LLM), **b3 54/0/0** (2 real LLM calls), **b4 22/0/0** (1 real LLM + real embeddings via the owner backend), **g1 29/0/0** (4 conversations), **g2a 45/0/0** (2 conversations, budget 4) | (this commit) | script outputs transcribed in the P7 evidence |
| TWO REAL APP BUGS found by the live runs (invisible offline — fakes patch add_documents): (1) the legacy ingest route + the operator CLIs created the documents row in an UNCOMMITTED transaction while the chunk write ran on the STORE'S OWN connection — the RLS chunk policy JOINs `documents` and could not see it (InsufficientPrivilege), and the owner-backend CLI write hit the FK for the same reason → BOTH converted to the A5.1 TX1/TX2 shape (row durable before the chunk write; failure paths commit their 'failed' transitions; S2 semantics unchanged); (2) the legacy ingest response still called `len(ids)` on the P5 chunk-COUNT return → TypeError | (this commit) | b5/b6 re-runs green after each fix; full suite **534 passed / 3 skipped** BOTH modes |
| Script-side fixes along the way (harness honesty): the D19 pin re-targeted (P5 renamed the seam param — access_context is NOT follow-up history); the b4 re-ingest probe now uses a REAL documents row (the FK/RLS both refuse phantom docs — fail-closed, twice confirmed); the g1/g2a audience probes run the hash embedder INLINE (the runtime image has NO pytest — b2's own CHECK) and their expected audience sets corrected to the REAL world (g1: bob=org+beta; g2a: bob=his private+CHECK 2's own copy+org; carol=org+her own copy) with k=50000 (hash ranking is arbitrary — top-k truncation made sets incomplete) | (this commit) | the runs above |
| BATCH-level Pinecone guard: rag-v2 (5) + legacy (27) exact-id snapshots BYTE-IDENTICAL before/after the whole run batch — ZERO Pinecone writes across all seven runs | (this commit) | the diff of the two snapshots |

## 2026-12-10 — P7.5 + P7.6 DONE (mutation pass 7/7 killed; evidence committed) — P7 COMPLETE

| Step | Commit | Proven by |
|---|---|---|
| P7.5 the consolidated RLS mutation pass: scripts/mutation/run-pgvector-mutations.sh (A5.3 _lib.sh safety rules; every mutant — SQL ones included — runs against a THROWAWAY bootstrapped DB migrated from the MUTATED files; kill-proof selection = the RLS bypass/write-policy suite + the contract suite) | (this commit) | **7/7 KILLED, zero survivors, zero product changes** (every kill by an EXISTING test): M-V1 org branch, M-V2 owner-compare inverted, M-V3 is_active, M-V4 status gate, M-V5 identity skip, M-V6 the p_group_id shadowing reintroduced in the LIVE 0008 read-fn body (the PART 0 0.1 bug class — killed by the mandated group-A/B test), M-V7 the 0007 INSERT policy check neutralized (killed by the cross-audience write tests). Tree restored byte-identical; scratch dropped. M-V8/M-V9 explicitly P8; M-V10 killed in P6 (cited). Report: docs/review/pgvector-p7-mutation-report.md |
| P7.6 evidence + ledger closure | (this commit) | docs/evidence/pgvector-p7-evidence.md: P7.0 probes, the flip (the five DECLARED opt-ins + the new default-path pool gate), 0009, the §A9.1 collapse, P7.3's actor reconciliation, the seven live runs (b5 12/0, b6 43/0, b2 72/0, b3 54/0, b4 22/0, g1 29/0, g2a 45/0), the TWO live-found app bugs (the uncommitted-row RLS/FK denial → A5.1 TX1/TX2 everywhere; the stale len(ids)), THE LEDGER CLOSURE TABLE (every P5/P6 item → its P7 resolution), the batch-level Pinecone guard (rag-v2 5 / legacy 27 byte-identical), the mutation report pointer, operator notes. Suite **534 passed / 3 skipped** BOTH modes |

## EXACT NEXT STEP

**P7 COMPLETE — STOP at the §12.3 checkpoint "Farhad approves cutover".**
He reviews docs/evidence/pgvector-p7-evidence.md (the live-run table, the
ledger closure, the mutation report). **P10 (Pinecone removal — DECISION
#4: immediately after P7) starts ONLY on his go**; P8 (copy/replace +
orphan CLI, M-V8/M-V9) and P9 (hybrid) follow per his sequencing. The
rollback window (flip the default back) closes at P10 by design.

## 2026-12-10 — P7 CUTOVER APPROVED by Farhad; P10 STARTED (task file draft — docs only)

- Farhad passed the §12.3 checkpoint (534/3 green, all 7 verify scripts
  live green on pgvector, 7/7 RLS mutations killed, zero Pinecone
  writes) and ordered **P10 (complete Pinecone removal)** per DECISION
  #4, with an explicit instruction: the EXTERNAL Pinecone index disposal
  (rag-v2 / enterprise-agentic-rag) is OPERATOR-OWNED — he deletes or
  ignores the project himself; the repo must end with ZERO Pinecone
  code/keys/API calls.
- Commit (this one): docs/tasks/pgvector-p10.md — the removal surface
  surveyed by grep (app: vector_backend adapter + factory,
  vectorstore's Pinecone bodies, retrieval.py WHOLE (ORG_ONLY_FILTER),
  five settings; deps: pinecone + 2 plugins + langchain-pinecone;
  tests: the fake-index scheme tests + Pinecone contract leg + the
  P7.1 opt-ins DIE WITH THEIR SUBJECTS — the pgvector contract/RLS
  suite untouched; scripts: b3's read-only rag-v2 probe + the golden
  wrapper's vestigial blank-guard; docs + CLAUDE.md Pinecone rules).
  Four sub-steps P10.1–P10.4, suite green after every commit, removals
  DECLARED not weakened. ONE DECISION FOR FARHAD: keep `add_documents`
  as a thin PgVectorStore forwarder (3 route callers + ~15 offline
  patch points — zero churn), delete `delete_document_vectors` (no
  production callers). Plus a NEW permanent guard: tests/test_no_pinecone.py.

## EXACT NEXT STEP

**STOP — present the P10 plan to Farhad for review.** NO application
code until he approves docs/tasks/pgvector-p10.md (and answers the
forwarder DECISION). Then P10.0 probes → P10.1 adapter/dispatcher death
→ P10.2 retrieval.py + dependencies + audit re-run → P10.3 docs/scripts
sweep + the no-pinecone grep gate → P10.4 evidence + PROGRESS + STOP.
