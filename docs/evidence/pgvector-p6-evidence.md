# pgvector P6 evidence — the backfill job + the golden-question gate

Task: docs/tasks/pgvector-p6.md. Design: docs/pgvector-design.md §8.1–§8.2,
§5.3, §11 items 1/5, DECISION #10. Dates: P6.0–P6.2 executed 2026-12-07,
P6.3–P6.4 executed 2026-12-10 (session resumed after the 2026-12-07
session hit its limit mid-P6.3-prep; the hermetic-upload_dir fix it left
uncommitted was verified and landed as `af85377`).

Farhad's P6 decisions in force (docs/tasks/pgvector-p6.md header):

1. **Synthetic/sample golden corpus ONLY, in an isolated scratch database**
   (rag_verify_golden — created, bootstrapped, seeded, gated, DROPPED by
   the wrapper's trap). The dev `rag` database stays clean: no backfill
   run, no corpus rows, no eval data.
2. **ZERO Pinecone** — no namespace, no calls; enforced structurally by
   blanking PINECONE_API_KEY in every P6 container (proof printed by the
   wrapper). The corpus therefore does NOT go through the ingest CLI; it
   enters the scratch DB via the seeder + the backfill CLI.
3. **Dev-DB dead rows untouched** — `notes.txt` (failed) and
   `bad%00name.txt` (orphan) keep their rows; their disposition is proven
   by the backfill's skip rules offline.

Budget: ZERO LLM calls in all of P6. Real spend is EMBEDDINGS ONLY,
disclosed per step below and in docs/evidence/pgvector-golden.md.

## P6.0 — corpus reality check (read-only probes, 2026-12-07)

Recorded from the 2026-12-07 session (also in the task file):

- dev `rag` at migration 0008; `document_chunks` **0 rows**; `documents`
  **4 rows** (all org). rag-v2 = 5 vectors (the 2 real sample-KB docs),
  legacy namespace = 27 (frozen; NOT a migration source per DECISION #5).
- Backfillable: `company_it_handbook.md` (3 chunks) and
  `service_desk_runbook.md` (2 chunks) — uploads/ files PRESENT.
- Not backfillable (stay operator-owned dispositions): `notes.txt`
  (status=failed, file missing), `bad%00name.txt` (status=indexed, file
  missing, zero vectors anywhere).

Re-probed 2026-12-10 at session resume (identical): scratch databases
present = `rag_test` ONLY (no leftover rag_verify_golden from the
interrupted session); dev `rag` document_chunks = 0, documents = 4.

## P6.1 — the backfill-chunks CLI (commit `0c2f0f1`, 2026-12-07)

Deliverables: `app/services/backfill.py` (`backfill_all`) +
`python -m app.cli backfill-chunks [--dry-run]` (app/cli.py:300-325).

| Gate | Proof |
|---|---|
| Same pipeline | chunks come from `ingestion.load_file` + `chunk_documents` of the STORED FILE — byte-identical to the store's chunking, asserted against it in `test_backfills_indexed_docs_through_the_same_pipeline` |
| Owner bypass, not actor theater (§5.3, DECISION #2) | the CLI resolves the writer from `ALEMBIC_DATABASE_URL` (`app/cli.py:311`) — `test_cli_run_uses_the_owner_url` fails if it used the app role; `test_rls_fail_closed_control_app_role_write_is_denied` pins that the IDENTICAL write as rag_app/no-actor is REFUSED ("row-level security") |
| Idempotency | replace-per-document in ONE transaction (`DELETE` + inserts, then commit); `test_idempotent_rerun_produces_identical_rows` pins byte-equal re-runs |
| Skip rules (the dev dead-row shapes) | `status:<status>` / `file_missing` / `parse_failed:<class>` — reported, never raised; `test_skips_failed_and_missing_file_rows_without_error` is exactly the notes.txt / bad%00name.txt shapes |
| Audit | one content-free `chunks_backfilled` event per document (actor NULL); `test_audit_events_are_content_free` |
| --dry-run | plan printed, nothing written, zero audit rows (`test_dry_run_writes_nothing`, `test_cli_dry_run_prints_plan_writes_nothing`) |
| No new Settings | the owner URL reader lives in the CLI (os.environ, mirroring migrations/env.py); ALEMBIC_DATABASE_URL keeps its existing reader |

RED first (2026-12-07, module absent): `docker compose --profile test run
--rm test python -m pytest tests/test_backfill_chunks.py -q` → **9/9
failed**. GREEN: 9/9; full suite **508 passed / 3 skipped** in compose AND
CI-mode (499 + 9). NO live run on dev `rag` (DECISION 1) — the live
exercise is P6.4's scratch-DB gate.

## P6.2 — the committed golden corpus + question set (commits `cdd5ff7`,
## `b451d37`, `af85377`; 2026-12-07 → 2026-12-10)

Files: `scripts/eval/pgvector_golden/corpus/*.md` (12 synthetic docs:
PKM-4711/-4811 datasheets with deliberate near-collisions, EN spare-parts
with a table, DE Wartungsanleitung, EN maintenance-plan TABLE, EN error
codes vs DE Fehlercodes, DE VPN-Token guide vs the sample handbook's VPN,
onboarding checklist, DE Versand, 2 GROUP-scope team docs) +
`manifest.json` (golden-team group, golden-member editor, the 2 sample-KB
docs by PATH into uploads/) + `questions.json` (23 questions: 10 de,
5 model_number, 2 table, 5 sample-doc, 2 group-context — DECISION #10's
≥20/≥6de/≥3mn/≥2table/≥3sample/≥2group minimums exceeded on every axis).

Manifest-validation gates (`tests/test_golden_corpus.py`): ≥10 small docs
(≤6000 chars), ≥20 questions with the dimension minimums, every expected
doc resolves, group-context questions expect group docs and org questions
expect NON-group docs (RLS-visibility consistency), sample paths stay
under uploads/.

RED first (2026-12-07, files absent): **4/4 gates failed**. GREEN: 4/4.

Follow-up commits, in order:

- `b451d37` — the sample-FILE-existence proof is a LIVE-WRAPPER preflight,
  not a hermetic assert (uploads/ is git-ignored operator data, absent
  from CI checkouts): `test_manifest_pins_sample_doc_paths` now pins the
  manifest SHAPE (under uploads/, both docs present) and SKIPS the
  existence probe when `uploads/` is absent — the wrapper owns the live
  check (see P6.4 preflight record).
- `af85377` — the root-cause fix for the CI-replica problem that motivated
  b451d37: an autouse `_hermetic_upload_dir` fixture pins
  `settings.upload_dir` into tmp_path for EVERY test, so the suite can
  never pollute the repo-relative uploads/ whose ABSENCE on CI the skip
  depends on. Full suite **512 passed / 3 skipped** in BOTH modes.

CI record for the P6.2 sequence (GitHub Actions runs): `0c2f0f1` (P6.1)
success; **`cdd5ff7` and `b451d37` test-job FAILURES** — on CI, uploads/
existed only because EARLIER tests had polluted it (compose-mode runs
never saw this: the operator's real uploads/ always exists), which
un-skipped b451d37's sample-path check and failed it against a checkout
without the sample files; `af85377` root-caused it (the hermetic
upload_dir fixture) — run 48512832259 **success** (test/sast/audit).

## P6.3 — the seeder + the gate runner (this commit, 2026-12-10)

Deliverables:

| Piece | File(s) | Notes |
|---|---|---|
| Seeder | `scripts/eval/pgvector_golden/seed.py` | writes the manifest world via the session the caller hands in (wrapper: the OWNER engine — §5.3; tests: the app-role session is honest, documents/groups/users carry no RLS): golden-team (project_team), golden-member (EDITOR — the P4b write policy's group-chunk actor), 12 org docs (storage_path = ABSOLUTE resolved corpus path), 2 group docs, 2 sample docs BY REFERENCE (the manifest string VERBATIM — never re-rendered through Path(), which would flip slashes on Windows). Rows are status='indexed' — the shape BOTH consumers need (backfill only re-embeds indexed; search only returns indexed). Idempotent (previous seeded rows deleted first). `assert_target_ok` REFUSES the dev `rag` database outright (DECISION 1). |
| Gate runner | `scripts/eval/run_golden_gate.py` | loads questions.json, resolves expected display names → seeded doc ids, searches PgVectorStore (real embedder, real store — the shape P7 would cut over to) under the question's context (org → ORG_ONLY, group → the golden member; NO admin, NO unfiltered read), pass iff expected ∈ top-k (settings.top_k), markdown table + verdict, exit 0 iff PASS. Refuses dev `rag` (DECISION 1). ZERO LLM, ZERO Pinecone (query embeddings disclosed at P6.4). |
| Live wrapper | `scripts/verify/pgvector-golden.sh` | scratch DB create + bootstrap (bootstrap-existing.sql + rls-bootstrap.sql, the CI-parity two-role path) + throwaway container (repo bind-mount, NO port publish, PINECONE_API_KEY BLANKED — proof printed) + migrations → seed → backfill → gate → scratch DROP (trap). Preflights the two sample uploads/ files (the live check b451d37 moved out of the hermetic suite) and probes dev `rag` BEFORE/AFTER (must be unchanged). |
| Tests FIRST | `tests/test_golden_gate.py` | 12 tests, fully offline (hash embedder, fake store for the runner's logic; real pgvector only for the store-wiring leg with ≤ top_k visible docs per context). The deliberate-MISS red-run (§11.4 M-V10) is pinned: rank=null + gate FAIL. A wrapper pin guards the DECISION 1/2 structural markers (rag_verify_golden named, PINECONE_API_KEY blanked, dropdb in the trap). |
| conftest pin | `tests/conftest.py` | `TOP_K=4` env pin (H8 discipline — the gate tests' deterministic worlds need ≤ top_k visible docs; a developer .env with TOP_K=2 would break them). |

### RED (executed 2026-12-10, before any implementation existed)

Command: `docker compose --profile test run --rm test python -m pytest
tests/test_golden_gate.py -q -p no:cacheprovider`

Expected: all 12 RED (scripts absent). Actual: **12 failed in 2.64s** —
every failure `FileNotFoundError: /app/scripts/eval/pgvector_golden/seed.py`
(or run_golden_gate.py / pgvector-golden.sh) at the module loader:

```
FAILED tests/test_golden_gate.py::test_seed_module_exists - FileNotFoundError...
FAILED tests/test_golden_gate.py::test_gate_runner_module_exists - FileNotFou...
FAILED tests/test_golden_gate.py::test_wrapper_script_pins_the_structural_guards
FAILED tests/test_golden_gate.py::test_seed_refuses_the_dev_rag_database - Fi...
FAILED tests/test_golden_gate.py::test_seed_corpus_writes_the_manifest_world
FAILED tests/test_golden_gate.py::test_seed_corpus_is_idempotent - FileNotFou...
FAILED tests/test_golden_gate.py::test_load_questions_reads_the_committed_set
FAILED tests/test_golden_gate.py::test_run_gate_all_hits_pass_with_ranked_table
FAILED tests/test_golden_gate.py::test_deliberate_miss_fails_the_gate - FileN...
FAILED tests/test_golden_gate.py::test_group_questions_run_under_the_member_context
FAILED tests/test_golden_gate.py::test_missing_expected_document_fails_its_row
FAILED tests/test_golden_gate.py::test_gate_on_real_pgvector_world - FileNotF...
12 failed in 2.64s
```

### GREEN

| Check | Command | Expected | Actual | Verdict |
|---|---|---|---|---|
| Gate + corpus suites | `docker compose --profile test run --rm test python -m pytest tests/test_golden_gate.py tests/test_golden_corpus.py -q` | 16 passed | **16 passed** (12 gate + 4 corpus). Two GREEN-phase failures were TEST-side (the refusal test's positive control still saw the monkeypatched probe; the expected-name list wasn't sorted before compare) — fixed in the tests, no product change | PASS |
| Full suite, compose mode | `docker compose --profile test run --rm test` | 524 passed (512 + 12) | **524 passed / 3 skipped** (219.24s) | PASS |
| Full suite, CI-mode | `docker compose --profile test run --rm -e ENABLE_WEB_FALLBACK=false test` | 524 passed | **524 passed / 3 skipped** (217.98s) | PASS |
| Root-owned files | `bash scripts/verify/no-root-files.sh` | PASS | PASS | PASS |

(P6.3 test count: 512 + 12 new golden-gate tests = 524 expected.)

## P6.4 — the live golden-gate run (2026-12-10)

Command: `bash scripts/verify/pgvector-golden.sh` (final of THREE runs —
the two failures were wrapper-script-side only, disclosed in
docs/evidence/pgvector-golden.md §"Honesty record": a host-side \r
artifact in the preflight's path extraction, then the quoted-OPENAI_API_KEY
dotenv-semantics gap; NO app code changed; zero embeddings billed by
either failed run).

| Check | Expected | Actual | Verdict |
|---|---|---|---|
| Sample-file preflight (the live check b451d37 owns) | both uploads/ files exist | ok / ok | PASS |
| DECISION 2 structural proof | PINECONE_API_KEY blanked in the container | 0 byte(s) of content | PASS |
| Migrations on the scratch DB | head (owner role) | alembic head reached | PASS |
| Seed | golden-team + editor golden-member + 14 docs | 14 documents (2 group-scope), rows only | PASS |
| Backfill (owner role, idempotent replace) | 14 backfilled, 0 skipped | **14 backfilled, 0 skipped**; 17 document_chunks rows | PASS |
| THE GATE (DECISION #10) | 23/23 in top-k | **23/23 HIT — every expected document rank 1** (full table: docs/evidence/pgvector-golden.md) | **PASS** |
| Dev `rag` guard BEFORE/AFTER (DECISION 1) | document_chunks 0 / documents 4, unchanged | 0 / 4 before == 0 / 4 after | PASS |
| Scratch cleanup (trap) | rag_verify_golden dropped, container removed | no such database, no such container (post-run probes) | PASS |
| Root-owned files | PASS | PASS | PASS |

Embedding budget (all of P6): 40 real embeddings total — 17 corpus
(backfill) + 23 queries (gate). ZERO LLM calls. ZERO Pinecone (nothing
was reachable). The offline deliberate-MISS red-run (M-V10) plus this
live PASS together satisfy "a gate that cannot fail is not a gate".

**P6 is COMPLETE: P6.1 backfill CLI, P6.2 corpus+questions, P6.3
seeder+runner+wrapper, P6.4 live PASS. STOP for Farhad's §12.3 review —
P7 (the cutover flip) starts ONLY on his go.**

P6/P7 reconciliation ledger (docs/tasks/pgvector-p6.md, unchanged):
P6 resolved the backfill's actorless-write problem via the §5.3 owner
bypass (DECISION #2) with no new Settings, and the CLI is reusable at P7.
Still P7: the §A9.1 machinery removal (vectors-first → CASCADE proofs),
the operator CLIs' pgvector reconciliation (they pass ORG_ONLY — RLS-
denied for writes on pgvector), admin delete-ANY/purge-private
degenerating to the documents-row CASCADE, legacy /api/chat+/api/ingest
removal at B9. Not in P6 (by the task file): the §4 synthetic 100k
benchmark (only if Farhad wants it before P9), hybrid (P9), any parity
run (optional), ANY Pinecone interaction (DECISION 2).

## CI record (GitHub Actions, backend/multi-user)

| Commit | Run | Result |
|---|---|---|
| `0c2f0f1` (P6.1) | 47834626601 | test/sast/audit success |
| `cdd5ff7` (P6.2) | 47836038491 | test FAILURE (the CI-replica uploads/ problem) |
| `b451d37` (P6.2 fix attempt) | 47837111533 | test FAILURE (same root cause — pollution un-skipped the check) |
| `af85377` (hermetic upload_dir) | 48512832259 | test/sast/audit success |
| `455ef69` (P6.3) | 48515400233 | test/sast/audit success |
| `7c09725` (P6.4) | 48516415250 | test/sast/audit success |
