# pgvector P7 mutation report — the consolidated RLS/store pass (P7.5)

Date: 2026-12-10. Harness: `scripts/mutation/run-pgvector-mutations.sh`
(A5.3 `_lib.sh` safety rules: clean-tree preflight, per-run backup,
byte-identical restore asserts). Run: single execution, final state
below. Zero product changes during the pass — every mutant was killed by
the EXISTING suites (no new kill tests needed).

## Method

Every mutant — including the SQL mutants — runs against a THROWAWAY
database (`rag_verify_mut`): created, bootstrapped (extension +
two-role), and migrated from the MUTATED files by the suite's own
conftest (`alembic upgrade head`). A mutated migration file can only be
exercised on a fresh schema; a uniform scratch shape keeps every mutant
on the same path. Kill-proof selection: `tests/security/
test_document_chunks_rls.py` + `tests/test_vectorstore_contract.py`
(the §5.5 bypass/write-policy suite + the both-backend audience matrix).

## Result: 7/7 KILLED, zero survivors

| Mutant | File | Mutation | Killed by |
|---|---|---|---|
| M-V1 org branch dropped | app/rag/vector_backend.py (`_SEARCH_SQL`) | `d.scope = 'org'` → `'never-matches'` | the contract suite's ORG_ONLY/org-user audience tests (org rows vanished from every set) |
| M-V2 owner compare inverted | app/rag/vector_backend.py | `d.owner_id = :uid` → `!=` | the contract suite's private-doc audience tests (A saw B's private and lost their own) |
| M-V3 `g.is_active` dropped | app/rag/vector_backend.py | `AND g.is_active)))` → `AND true)))` | the archived-group test (H13) — the archived group's doc became visible |
| M-V4 `status='indexed'` dropped | app/rag/vector_backend.py | `WHERE d.status = 'indexed'` → `WHERE true` | the contract suite (non-indexed fixture docs' chunks appeared in results) |
| M-V5 identity never set | app/rag/vector_backend.py `_begin` | `if context is not None and context.user is not None:` → `if False:` | the §5.5 bypass tests (user contexts silently degraded to org-only/no-visibility) |
| M-V6 `p_group_id` shadowing reintroduced | migration 0008 SQL (live read-fn body — the PART 0 0.1 bug class) | `m.group_id = p_group_id` → `m.group_id = group_id` (self-compare → every active-group member sees ALL group chunks) | the MANDATED group-A/group-B test (A saw B's group chunk) |
| M-V7 chunk INSERT check neutralized | migration 0007 SQL | INSERT policy `WITH CHECK (app_can_manage_chunk(...))` → `(true OR ...)` | the cross-audience write tests (unauthorized rag_app inserts succeeded) |

Patch integrity: every mutant applied through `patch_file` (unique-anchor
assertion) and every file restored byte-identically (cmp) from the
harness's own backup copy; the working tree ended clean. Scratch
databases dropped (post-run probe: no `rag_verify_mut*` remains).

## Scope notes

- M-V1–M-V5 mutate `app/rag/vector_backend.py` (the derived access
  predicate + the identity setter); M-V6/M-V7 mutate the LIVE migration
  bodies (0008's `app_can_read_chunk` rewrite, 0007's INSERT policy) —
  the constants that quote older bodies verbatim are untouched by the
  anchors (verified by the anchor-uniqueness pre-check).
- M-V8 (copy_chunks loses columns) / M-V9 (replace delete-before-insert):
  explicitly P8 — their subjects and killer tests land there.
- M-V10 (gate threshold weakened): killed in P6 by the gate's own
  deliberate-MISS red-run (tests/test_golden_gate.py::
  test_deliberate_miss_fails_the_gate pins rank=null + gate FAIL);
  cited, not re-run.
- Environment: zero external calls; the suite's hash embedder keeps the
  kill proofs deterministic (audience SETS, never semantic order).
