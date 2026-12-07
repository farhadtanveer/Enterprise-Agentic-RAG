# pgvector P4b evidence — the admin-overreach hole in 0007, fixed by 0008

Date: 2026-12-07. Task: docs/tasks/pgvector-p4b.md (B1 CONFIRMED HOLE from
Farhad's review of migration 0007). Phase: still P4's review checkpoint —
"Farhad reviews RLS" produced this fix; no P5 work.

## The hole (as found)

0007's `app_can_manage_chunk` third branch let ANY active admin manage
chunks of ANY scope, and `p_chunks_read` ORed `app_can_manage_chunk` into
SELECT: an active admin could SELECT, INSERT, UPDATE and DELETE private
and foreign-group chunks — violating C4 (admins never see content of
private documents) and the no-implicit-group-access rule AT THE RLS LAYER
itself, the layer that exists to make such violations impossible.

## Deliverables in the P4b commit

| Piece | File(s) | Notes |
|---|---|---|
| Migration 0008 (NEW — 0007 never edited) | `migrations/versions/20261207_0008_chunks_rls_manage_scopes.py` | (b) `app_can_manage_chunk` rewritten: every branch requires an ACTIVE user; private = the owner; group = an editor of an ACTIVE group (this also closes the archived-editor WRITE hole — 0007's group branch missed `g.is_active`); org = an active admin; NO admin branch for private/group. (c) `p_chunks_read` = `app_can_read_chunk` ONLY (the OR dropped). Read function gains ACTIVE-user checks on its user-dependent branches (see "Interpretation declared" below). Downgrade restores the EXACT 0007 bodies (quoted verbatim in the migration), hole included — a downgrade restores what the revision shipped. |
| Tests FIRST (red against 0007) | `tests/security/test_document_chunks_rls.py` | 10 new/rewritten tests (below); `rls_world` grows eve (disabled owner), gina (disabled member), ga2 (archived group) + frank (its editor). |
| Contract-suite seeding | `tests/test_vectorstore_contract.py` | The archived group's chunk has NO app-layer writer after P4b — on the pgvector leg it is seeded through the privileged engine (operator-era row); pinecone leg unchanged (context ignored, metadata stamped from document shape). `_seed` callers pass `admin_session`. |
| (e) benchmark | `scripts/sql/p4b-current-setting-bench.sql` | Reproducible A/B, fixed decision rule in the header; self-cleaning marker rows; the transaction ROLLBACK reverts the policy DDL (post-run probe: policy is the bare form; 0 bench rows remain). |

## What failed first (RED against 0007) — executed

Command: `docker compose --profile test run --rm test python -m pytest
tests/security/test_document_chunks_rls.py tests/test_vectorstore_contract.py -q`
at `alembic_version = 0007`.

Expected: the 9 new hole-proving tests RED (mandated by (a)); everything
else green. Actual: **9 failed, 52 passed, 3 skipped** — exactly the nine:

1. `test_active_admin_cannot_select_private_chunks`
2. `test_active_admin_cannot_select_foreign_group_chunks`
3. `test_active_admin_cannot_select_archived_group_chunks`
4. `test_admin_update_and_delete_returning_touch_nothing`
5. `test_admin_insert_into_private_and_group_documents_refused`
6. `test_archived_group_editor_can_neither_read_nor_write`
7. `test_disabled_owner_can_neither_read_nor_write_own_chunks`
8. `test_disabled_member_cannot_read_group_chunks`
9. `test_admin_delete_any_is_the_documents_row_cascade`

Representative trace (case 1, carol = active admin, owns nothing, no
groups): `assert visible_contents(conn) == {"the org chunk"}` failed with
extra items `'eve secret'`, `'alice secret'`, `'bob secret'`, `'GA chunk'`,
`'GB chunk'`, `'GA2 archived chunk'` — the admin saw EVERY private and
group chunk. `test_active_admin_still_manages_org_chunks` (case 8 guard)
passed at 0007 and stays green — org manage is untouched by the fix.

## GREEN after 0008

| Check | Command | Expected | Actual | Verdict |
|---|---|---|---|---|
| 0007 → 0008 upgrade (conftest, owner role) | suite session start | policy/functions rewritten | done | PASS |
| RLS + contract suites | same command | 62 passed | **61 passed / 3 skipped** (the one failure between was a missing `admin_conn` fixture arg in the NEW test itself — fixed, no product change) | PASS |
| Full suite, compose mode | `docker compose --profile test run --rm test` | 484 | **484 passed / 3 skipped** (167.90s; 474 + 10 P4b tests) | PASS |
| Full suite, CI-mode | `docker compose --profile test run --rm -e ENABLE_WEB_FALLBACK=false test` | 484 | **484 passed / 3 skipped** (186.63s) | PASS |
| Bench cleanup + policy restore | psql probes | 0 bench rows; bare policy | 0 / 0 / 0; `wrapped_form = f` | PASS |
| Root-owned files | `bash scripts/verify/no-root-files.sh` | PASS | PASS (uploads/ INFO 800 unchanged) | PASS |

## (e) — the `(SELECT current_setting ...)` wrapper: MEASURED, REJECTED

Decision rule fixed in the script header BEFORE the run: adopt the
wrapped form only if `median(Q1_wrapped) ≤ 0.9 × median(Q1_bare)` on the
policy-isolating `count(*)` probe AND the suite stays green.

World: 10k synthetic chunks (10 org docs × 500 + 10 bench-group docs ×
500; marker-tagged, deleted after), identity = an active member of the
bench group, `SET LOCAL ROLE rag_app` + transaction-local `app.user_id`,
`\timing` per statement, all inside one transaction whose ROLLBACK reverts
the policy DDL.

| Probe (5 runs each) | bare median | wrapped median | gain |
|---|---|---|---|
| Q1 `SELECT count(*) FROM document_chunks` | 2.468 ms | 2.442 ms | **~1.1%** |
| Q2 kNN shape (`ORDER BY embedding <-> qvec LIMIT 4`) | 1027.8 ms | 1044.6 ms | noise (−1.7%) |

~1% ≪ 10% bar: at 10k rows the policy cost is the documents join and the
function's EXISTS probes, not the `current_setting` unwrap. **DECISION:
keep the bare form** (simpler SQL, no measured benefit; the wrapper
becomes interesting only if a policy profile ever shows
`current_setting` dominating). `current_setting()` is VOLATILE — the
per-row evaluation cannot be hoisted, but at our scale it does not
register. All ten Q1 timings and the script are committed for re-runs.

## Declared contract change (d) and the (a)7 interpretation

- **(d) DECLARED**: the 0007 pin `test_owner_deletes_own_chunks_admin_
  deletes_any` encoded the hole (an admin deleting GA's chunk rows
  directly). It is REWRITTEN as two tests: the owner half unchanged
  (`test_owner_deletes_own_chunks`) and `test_admin_delete_any_is_the_
  documents_row_cascade` — admin cannot SELECT the private chunks, the
  documents-row DELETE (no RLS on documents at P4; app-layer can_manage
  governs it) cascades the chunks away (FK CASCADE runs as the table
  owner), and they are still invisible after. This is a STRENGTHENING:
  the admin's chunk-row powers are gone; the operator capability (C3
  delete-any of a document) is preserved through the sanctioned path.
- **(a)7 interpretation declared**: "a disabled user can neither read nor
  write on any branch" requires the READ half too, so migration 0008
  puts ACTIVE-user checks into `app_can_read_chunk`'s user-dependent
  branches (private owner, group member) — beyond (b)'s literal letter
  (which names only `app_can_manage_chunk`). The org branch stays
  user-independent (fail closed to org-only, PART 0 0.2). The app-layer
  resolver is unchanged (disabled accounts cannot hold sessions; the SQL
  layer being STRICTER than the app layer for stale contexts is the safe
  direction); the §11.4 parity matrix still runs on active users.

## Environment notes (disclosed)

- Docker Desktop was not running at session start; it was launched and
  `docker compose up -d db` started the existing-volume db container. The
  `app` service was NOT started; the dev `rag` DB untouched.
- The benchmark's policy DDL ran inside one transaction and ROLLBACKed;
  post-run probes confirm the live policy is the bare 0008 form and no
  bench rows remain. Zero Pinecone calls; zero LLM/embedding calls.

## §CI

CI run **47792570035** on the P4b commit **c826a30**: **completed success**
(test / sast / audit). The CI job bootstraps a FRESH pgvector service with
both SQL files and runs the suite as rag_app — the fresh-cluster path now
includes migration 0008 (conftest upgrades to head as rag_owner before any
test touches the app-role engine).
