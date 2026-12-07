-- P4 (docs/pgvector-design.md §5.1): the two-role split's ownership and
-- grants, for an EXISTING cluster. Idempotent — safe to re-run. Run as the
-- bootstrap SUPERUSER, against each database the app uses (the runbook's
-- operator step runs it for `rag` and `rag_test`; CI runs it for rag_test):
--
--   psql -v ON_ERROR_STOP=1 -f scripts/sql/rls-bootstrap.sql
--
-- Order matters:
-- 1. ALTER DEFAULT PRIVILEGES covers every table rag_owner creates LATER
--    (fresh volumes and future migrations — the app role is granted at
--    birth, never re-granted by hand).
-- 2. Hand pre-P4 schema and object ownership over to rag_owner without
--    attempting database-level REASSIGN (which fails because the bootstrap
--    role owns the database itself).
-- 3. Explicit grants for the tables and sequences that exist NOW.

-- 1. future tables of the migration role are writable by the app role
ALTER DEFAULT PRIVILEGES FOR ROLE rag_owner IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO rag_app;
ALTER DEFAULT PRIVILEGES FOR ROLE rag_owner IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO rag_app;

-- 2. hand the pre-P4 ownership over to rag_owner (schema public + all user tables/sequences/views/functions)
ALTER SCHEMA public OWNER TO rag_owner;

DO $$
DECLARE
  r RECORD;
BEGIN
  -- Tables, partitions, views, materialized views
  FOR r IN (
    SELECT c.relname, c.relkind
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relkind IN ('r', 'p', 'v', 'm')
      AND NOT EXISTS (
        SELECT 1 FROM pg_depend d
        WHERE d.objid = c.oid AND d.deptype = 'e'
      )
  ) LOOP
    IF r.relkind IN ('r', 'p') THEN
      EXECUTE format('ALTER TABLE public.%I OWNER TO rag_owner', r.relname);
    ELSIF r.relkind = 'v' THEN
      EXECUTE format('ALTER VIEW public.%I OWNER TO rag_owner', r.relname);
    ELSIF r.relkind = 'm' THEN
      EXECUTE format('ALTER MATERIALIZED VIEW public.%I OWNER TO rag_owner', r.relname);
    END IF;
  END LOOP;

  -- Standalone sequences (not owned by a table column)
  FOR r IN (
    SELECT c.relname
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relkind = 'S'
      AND NOT EXISTS (
        SELECT 1 FROM pg_depend d
        WHERE d.objid = c.oid AND d.deptype IN ('e', 'a')
      )
  ) LOOP
    EXECUTE format('ALTER SEQUENCE public.%I OWNER TO rag_owner', r.relname);
  END LOOP;

  -- Functions
  FOR r IN (
    SELECT p.proname, pg_get_function_identity_arguments(p.oid) AS args
    FROM pg_proc p
    JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public'
      AND NOT EXISTS (
        SELECT 1 FROM pg_depend d
        WHERE d.objid = p.oid AND d.deptype = 'e'
      )
  ) LOOP
    EXECUTE format('ALTER FUNCTION public.%I(%s) OWNER TO rag_owner', r.proname, r.args);
  END LOOP;
END
$$;

-- 3. explicit grants for the tables that exist NOW (a no-op on a fresh
-- volume, where default privileges already covered them)
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO rag_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO rag_app;
GRANT USAGE ON SCHEMA public TO rag_app;

-- TRUNCATE is deliberately NOT granted: it bypasses row-level security
-- entirely (a table-level wipe), so only the bootstrap/migration roles —
-- never the app role — may truncate (tests truncate via TEST_ADMIN_URL).
