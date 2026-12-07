-- P4b (e) — docs/tasks/pgvector-p4b.md: bare vs (SELECT ...) wrapped
-- current_setting inside the document_chunks SELECT policy.
--
-- current_setting() is VOLATILE: the policy cannot hoist it, so the bare
-- form evaluates NULLIF(current_setting('app.user_id', true), '')::uuid
-- once per candidate chunk row, while the wrapped form
--   (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid)
-- becomes an InitPlan evaluated ONCE per statement. Whether that matters
-- at our scale is a measurement question, not an aesthetic one.
--
-- DECISION RULE (fixed BEFORE the run): adopt the wrapped form only if
-- median(Q1_wrapped) <= 0.9 x median(Q1_bare) (>= 10% gain) on the
-- count(*) probe — the instrument that isolates policy cost — with the
-- kNN-shaped probe as corroboration, AND the full suite stays green after
-- the adoption. Otherwise keep the bare form (simpler SQL, no measured
-- cost). Results are recorded in docs/evidence/pgvector-p4b-evidence.md.
--
-- Run INSIDE the test database only (rag_test), as the bootstrap user:
--
--   docker compose exec -T db psql -U rag -d rag_test \
--     -v ON_ERROR_STOP=1 -f - < scripts/sql/p4b-current-setting-bench.sql
--
-- Structure: PART 1 seeds a marker-tagged synthetic world (committed);
-- PART 2 is ONE transaction that swaps the policy bare->wrapped (DDL as
-- the bootstrap user) around interleaved timed probes as rag_app with a
-- real group-member identity, then ROLLBACKs (the rollback reverts the
-- policy DDL too — the pre-script policy state is untouched); PART 3
-- deletes the marker-tagged rows (committed). Idempotent: re-runs clean
-- their own previous markers first.

\set ON_ERROR_STOP on
\timing on

-- --------------------------------------------------------------- PART 1
-- clean any previous bench rows, then seed: 10 org docs x 500 chunks +
-- 10 bench-group docs x 500 chunks = 10,000 rows; one ACTIVE member of
-- the bench group provides the identity the policy must evaluate.
DELETE FROM document_chunks WHERE content = 'p4b-bench';
DELETE FROM documents WHERE display_name LIKE 'p4b-bench-%';
DELETE FROM users WHERE username LIKE 'p4b-bench-%';
DELETE FROM groups WHERE name LIKE 'p4b-bench-%';

INSERT INTO users (username, password_hash, role, is_active, must_change_password)
  VALUES ('p4b-bench-user', 'x', 'user', true, false)
  RETURNING id AS benchuser \gset

INSERT INTO groups (name, kind, is_active)
  VALUES ('p4b-bench-group', 'department', true)
  RETURNING id AS benchgroup \gset

INSERT INTO group_memberships (group_id, user_id, role)
  VALUES (:'benchgroup', :'benchuser', 'member');

INSERT INTO documents (scope, display_name, storage_path, checksum, size_bytes, status)
  SELECT 'org', 'p4b-bench-org-' || i, 'x', 'p4b-bench-org-' || i, 1, 'indexed'
  FROM generate_series(1, 10) i;

INSERT INTO documents (scope, group_id, display_name, storage_path, checksum, size_bytes, status)
  SELECT 'group', :'benchgroup', 'p4b-bench-group-' || i, 'x', 'p4b-bench-grp-' || i, 1, 'indexed'
  FROM generate_series(1, 10) i;

INSERT INTO document_chunks (document_id, chunk_index, content, embedding, embedding_model)
  SELECT d.id, g, 'p4b-bench',
         ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector,
         'bench'
  FROM documents d
  CROSS JOIN generate_series(0, 499) g
  WHERE d.display_name LIKE 'p4b-bench-%';

-- --------------------------------------------------------------- PART 2
-- ONE transaction: install the BARE policy explicitly (robust against
-- whatever is installed), probe, swap to the WRAPPED policy, probe,
-- ROLLBACK (reverts the policy DDL — the live policy is byte-identical
-- to pre-script). Probes run as rag_app under the bench member's
-- transaction-local identity, exactly like production search.
BEGIN;

DROP POLICY p_chunks_read ON document_chunks;
CREATE POLICY p_chunks_read ON document_chunks FOR SELECT TO rag_app
  USING (EXISTS (
    SELECT 1 FROM documents d
    WHERE d.id = document_id
      AND app_can_read_chunk(d.scope, d.owner_id, d.group_id,
            NULLIF(current_setting('app.user_id', true), '')::uuid)));

SET LOCAL ROLE rag_app;
SELECT set_config('app.user_id', :'benchuser', true);

\echo '=== Q1 bare (count over the full policy-filtered scan) x5 ==='
SELECT count(*) FROM document_chunks;
SELECT count(*) FROM document_chunks;
SELECT count(*) FROM document_chunks;
SELECT count(*) FROM document_chunks;
SELECT count(*) FROM document_chunks;

\echo '=== Q2 bare (kNN shape: policy + L2 distance over the scan) x5 ==='
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;

RESET ROLE;
DROP POLICY p_chunks_read ON document_chunks;
CREATE POLICY p_chunks_read ON document_chunks FOR SELECT TO rag_app
  USING (EXISTS (
    SELECT 1 FROM documents d
    WHERE d.id = document_id
      AND app_can_read_chunk(d.scope, d.owner_id, d.group_id,
            (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))));

SET LOCAL ROLE rag_app;

\echo '=== Q1 wrapped x5 ==='
SELECT count(*) FROM document_chunks;
SELECT count(*) FROM document_chunks;
SELECT count(*) FROM document_chunks;
SELECT count(*) FROM document_chunks;
SELECT count(*) FROM document_chunks;

\echo '=== Q2 wrapped x5 ==='
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;
SELECT document_id FROM document_chunks
ORDER BY embedding <-> ('[' || array_to_string(array_fill(0.0::float4, ARRAY[1536]), ',') || ']')::vector
LIMIT 4;

ROLLBACK;

-- --------------------------------------------------------------- PART 3
DELETE FROM document_chunks WHERE content = 'p4b-bench';
DELETE FROM documents WHERE display_name LIKE 'p4b-bench-%';
DELETE FROM users WHERE username LIKE 'p4b-bench-%';
DELETE FROM groups WHERE name LIKE 'p4b-bench-%';
