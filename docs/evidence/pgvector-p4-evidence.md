# pgvector P4 evidence — RLS on document_chunks (docs/pgvector-design.md §5)

Date: 2026-12-07. Phase: P4 of §12.3 — "RLS layer (document_chunks) +
bypass/write-policy suites"; checkpoint: **Farhad reviews RLS**.
Zero Pinecone calls (the contract suite's Pinecone leg runs offline through
the in-memory fake, unchanged from P3). Zero real LLM/embedding calls.

## Deliverables in the P4 commit

| Piece | File(s) | What it does |
|---|---|---|
| Migration 0007 | `migrations/versions/20261123_0007_document_chunks_rls.py` | `app_can_read_chunk(p_scope, p_owner_id, p_group_id, p_uid)` + `app_can_manage_chunk(p_document_id, p_uid)` (STABLE, SECURITY INVOKER, distinct `p_` params per PART 0 0.1), `ENABLE ROW LEVEL SECURITY` without FORCE (DECISION #2), policies `p_chunks_read` (SELECT; read-audience OR manage-matrix), `p_chunks_insert/update/delete` (manage matrix) — all TO rag_app. Downgrade drops policies/functions + disables RLS. |
| Bootstrap for EXISTING clusters | `scripts/sql/rls-bootstrap.sql` | Idempotent: ALTER DEFAULT PRIVILEGES for rag_owner (tables + sequences granted to rag_app AT BIRTH), ownership handover (schema/tables/sequences/functions → rag_owner, pk/view/mv-aware, pinned-system-object-aware), explicit grants for what exists NOW. TRUNCATE deliberately NOT granted (bypasses row security). |
| Fresh-volume path | `docker/initdb/03-roles.sh` | Same default privileges + schema ownership as rls-bootstrap, run for `$POSTGRES_DB` and `rag_test` at first init — fresh volumes never need the manual script. |
| Compose role switch | `docker-compose.yml` | app: `DATABASE_URL` → `rag_app` (`RAG_APP_PASSWORD`), `ALEMBIC_DATABASE_URL` → `rag_owner` (`RAG_OWNER_PASSWORD`); test service: same two + `TEST_ADMIN_URL` (bootstrap role; the ONLY truncate writer). |
| CI bootstrap | `.github/workflows/ci.yml` | Runs BOTH SQL files (bootstrap-existing + rls-bootstrap) against the throwaway service; three test URLs (app role / owner role / bootstrap role), throwaway creds. |
| Suite two-role split | `tests/conftest.py` | `ALEMBIC_URL` (owner — migrations), `TEST_ADMIN_URL` (bootstrap — truncates + RLS-suite world seeding); `pg_engine` migrates via the owner URL and hands out the APP-role engine (every DB test runs under row security exactly as production); truncate moved to the privileged `admin_engine`; new `admin_session` fixture for DDL-behavior tests. |
| Identity seam | `app/rag/vector_backend.py` | Protocol write/copy/count methods take `context: AccessContext` (DECLARED — see contract changes); `PgVectorStore._begin` runs `set_config('app.user_id', …, is_local => true)` as the FIRST statement of every session under a user context (§5.3); ORG_ONLY leaves the setting absent (org-only reads, NO writes). Pinecone adapter accepts + ignores context (metadata enforcement unchanged until P5). |
| RLS suite | `tests/security/test_document_chunks_rls.py` | 24 tests — §5.5 bypass attempts + write matrix (below). |
| Runbook | `docs/db-image-swap.md` | §"P4 upgrade note": operator runs `rls-bootstrap.sql` on `rag` AND `rag_test` BEFORE the first `up` with this code (compose `DATABASE_URL` on `rag` as rag_app + startup migration 0007 as rag_owner both require it). NOT executed by this session on `rag` — operator step. |

## What failed first (RED at migration 0006, executed probes)

`rag_test` was already at 0007 with policies from the earlier (interrupted)
session. The RED state was reproduced honestly: 0007's exact `downgrade()`
SQL applied by hand (policies dropped, `DISABLE ROW LEVEL SECURITY`,
functions dropped), `alembic_version` stamped `0006` (a cleanup TRUNCATE had
wiped the version row; noted here, not hidden). Then the world of
`rls_world` was seeded (org + alice-private + GA-group + GB-group chunks;
alice member of GA, bob of GB; passwords/ids non-secret) and the suite's
assertions executed directly as rag_app:

| Probe (suite test it mirrors) | Expected (red) | Actual at 0006 | Verdict |
|---|---|---|---|
| A `test_no_user_context_reads_only_org` | ONLY org row | **4 rows**: `alice secret`, `GA chunk`, `GB chunk`, `the org chunk` | RED (fail-open) |
| B `test_member_of_group_a_cannot_read_group_b_chunks` (MANDATED, PART 0 0.2) | 0 | **alice sees GB chunk: 1** | RED (the 0.1 shadowing-bug class wide open) |
| C `test_no_context_write_denied` | error, RLS | **INSERT 0 1** (succeeds) | RED (write fail-open) |
| D `test_second_users_context_cannot_read_first_users_rows` | 0 | **bob sees alice secret: 1** | RED |

Rebuild through the REAL migration (the single source of truth): `docker
compose --profile test run --rm test python -m alembic upgrade head` →
"Running upgrade 0006 -> 0007, document_chunks RLS"; policies back, flags
`t | f`; the IDENTICAL probe A now returns exactly `the org chunk` (GREEN).

pytest cannot itself run red-against-0006: the `pg_engine` fixture upgrades
to head at session start (a deliberate pin — no suite can silently run
against a stale schema). The probes above ARE the suite's assertions
executed in the red state; both probes and rebuild are in this file.

## GREEN — suite and live checks

| Check | Command | Expected | Actual | Verdict |
|---|---|---|---|---|
| Migration forward path (real code, owner role) | `docker compose --profile test run --rm test python -m alembic upgrade head` | 0006→0007, policies+flags | as expected (above) | PASS |
| Full offline suite, compose mode | `docker compose --profile test run --rm test` | 474 passed | **474 passed / 3 skipped** (143.03s; 450 from P3 + 24 RLS tests) | PASS |
| Full offline suite, CI-mode | `docker compose --profile test run --rm -e ENABLE_WEB_FALLBACK=false test` | same | **474 passed / 3 skipped** (139.07s) | PASS |
| Root-owned files check | `bash scripts/verify/no-root-files.sh` | PASS | PASS (uploads/ INFO 800 — operator data, unchanged) | PASS |
| RLS flags (DECISION #2) | psql `pg_class` probe | `t \| f` | `t \| f` | PASS |
| Policies TO rag_app only | psql `pg_policies` probe | 4 policies, roles `{rag_app}` | as expected | PASS |
| Functions SECURITY INVOKER | psql `pg_proc.prosecdef` probe | `f` for both | `f`, `f` | PASS |

## The RLS suite (24 tests) — §5.5 coverage

- Reads: no-context → org-only (0.2); user context → org + own + active
  groups; **mandated group-A/B test** (alice ¬GA-B, bob ¬GA-A); identity
  transaction-local (commit kills it; fresh checkout inherits nothing);
  **RESET app.user_id mid-transaction → org-only** (§5.5 #2); empty-string
  setting → org-only, never a cast error (0.1); disabled admin reads as a
  normal user (§5.5 #7 exact visible set: bob never sees `alice secret`).
- Escalation (all must fail): `SET ROLE rag_owner` denied; DDL denied;
  TRUNCATE denied (not granted — bypasses row security);
  `SET row_security = off` → the query ERRORS rather than leaking
  ("new row violates"/permission semantics of RLS with row_security off:
  PG refuses to run a query that would bypass); flags pin `ENABLE` without
  `FORCE` (DECISION #2) + owner-role bypass proven through `ALEMBIC_URL`.
- Write matrix (PART 0 0.3): owner inserts own private chunks (verified by
  privileged count OUTSIDE the identity); cross-user private INSERT raises
  ("row-level security" match); plain member CANNOT write their group's
  chunks while able to READ them (C1 editor-ness per membership role);
  editor insert works (promoted, proven, reverted); active admin writes
  org chunks; disabled admin writes NOTHING; no context writes NOTHING
  (not even org — the manage matrix needs an actor); owner delete + C3
  admin delete-any (rowcounts pinned); cross-audience UPDATE/DELETE
  silently affect 0 rows and tamper provably does not stick; replace =
  delete+insert cycle works as the app role under the owner's context.

## Declared contract changes (no test weakened; all in the commit message)

1. **`count_chunks` gains `context: AccessContext`** (Protocol + both
   adapters). Under RLS a context-less count sees ONLY org rows — the
   copy test's assertion had degenerated to a vacuous `0 == 0`; with the
   actor it is an exact probe again (`== 1` pinned). Strength-preserving:
   the count becomes MORE honest, not less.
2. **`test_pgvector_schema.py` behavioral tests use `admin_session`** for
   CHUNK writes: they pin DDL semantics (defaults, the 1536 dimension
   lock, FK refusal, cascade), not access control — as rag_app with no
   actor identity the write policy refused them for the wrong reason.
   Catalog probes stay on the app-role session; documents (no RLS at P4,
   PART 0 0.3) stay on `db_session`.
3. **`test_pgvector_refuses_chunks_for_unknown_documents`** accepts
   `(IntegrityError, ProgrammingError)`: under RLS the WITH CHECK now
   refuses the orphan insert (42501) BEFORE the FK can (23503) — the
   refusal moved EARLIER in the layering, the refusal itself unchanged.
4. **Contract suite seeding actors**: org chunks written under the admin
   context, group chunks under that group's EDITOR (C1), archived-group
   doc under admin — the same world, now named by the actor the write
   policy expects; all read/audience assertions unchanged.
5. **conftest requires `ALEMBIC_DATABASE_URL` + `TEST_ADMIN_URL`** (fail
   with an explicit message when unset): migrations run as the owner,
   truncation via the bootstrap role — both are P4 invariants, not
   conveniences.

## Environment notes (disclosed)

- Docker Desktop was not running at session start; it was launched, and
  `docker compose up -d db` started the (existing-volume) db container.
  The `app` service was NOT started — startup migrations on the dev `rag`
  DB are the operator's step after the runbook's P4 upgrade note.
- `rag_test` cleanup TRUNCATE included `alembic_version` (the version row
  was re-stamped `0006` → rebuilt to head via the real migration). Test
  database only; the dev `rag` DB untouched (Pinecone namespaces equally
  untouched — no verify scripts ran; zero embeddings, zero LLM calls).
- rag_test pre-state had leftovers from the interrupted session (3 users /
  5 docs / 0 chunks); wiped by the truncate, never inspected further.

## §CI

CI run **47785957583** on the P4 commit **00d80d4**: **completed success**
(test / sast / audit). The CI test job ran against a FRESH pgvector
service with BOTH bootstrap SQL files applied before the suite
(bootstrap-existing.sql + rls-bootstrap.sql) — the fresh-cluster path
exercises the same role setup the operator runbook documents, with the
suite running as rag_app under real RLS.
