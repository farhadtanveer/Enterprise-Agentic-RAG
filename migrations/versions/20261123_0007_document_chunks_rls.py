"""document_chunks RLS — row-level security on document_chunks (pgvector P4)

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-23

docs/pgvector-design.md §5 + PART 0 amendments 0.1/0.2/0.3 + Farhad's DECISION #2.
Scope: document_chunks table only (documents table stays under application rules
until admin paths are redesigned).

- Read policy: p_chunks_read ON document_chunks FOR SELECT TO rag_app.
  Delegates to app_can_read_chunk(p_scope, p_owner_id, p_group_id, p_uid).
  STABLE, SECURITY INVOKER, distinct p_ parameter names to prevent column shadowing.
  Fail closed: missing or empty 'app.user_id' yields NULL uuid -> org-only rows
  (PART 0 0.2).
- Write policies: p_chunks_insert, p_chunks_update, p_chunks_delete TO rag_app.
  Delegates to app_can_manage_chunk(p_document_id, p_uid).
  Enforces: private -> owner, group -> editor (C1), org -> active admin (or admin delete-any C3).
  Missing context on write yields NOTHING writable.
- ENABLE RLS without FORCE: table owner (rag_owner) bypasses RLS for maintenance,
  re-embed, and operator sweeps without needing bypass flags or theater (DECISION #2).
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Read predicate function (PART 0 0.1: distinct p_ params, STABLE, SECURITY INVOKER)
    op.execute("""
    CREATE OR REPLACE FUNCTION app_can_read_chunk(
        p_scope text,
        p_owner_id uuid,
        p_group_id uuid,
        p_uid uuid
    )
    RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER PARALLEL SAFE AS $$
      SELECT p_scope = 'org'
          OR (p_scope = 'private' AND p_owner_id = p_uid)
          OR (p_scope = 'group' AND p_uid IS NOT NULL AND EXISTS (
                SELECT 1 FROM group_memberships m
                JOIN groups g ON g.id = m.group_id
                WHERE m.group_id = p_group_id AND m.user_id = p_uid
                  AND g.is_active));
    $$;
    """)

    # 2. Manage/write predicate function (PART 0 0.3)
    op.execute("""
    CREATE OR REPLACE FUNCTION app_can_manage_chunk(
        p_document_id uuid,
        p_uid uuid
    )
    RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER PARALLEL SAFE AS $$
      SELECT EXISTS (
        SELECT 1 FROM documents d
        WHERE d.id = p_document_id
          AND ( (d.scope = 'private' AND d.owner_id = p_uid)
             OR (d.scope = 'group' AND p_uid IS NOT NULL AND EXISTS (
                  SELECT 1 FROM group_memberships m
                  WHERE m.group_id = d.group_id AND m.user_id = p_uid
                    AND m.role = 'editor'))
             OR (p_uid IS NOT NULL AND EXISTS (
                  SELECT 1 FROM users u
                  WHERE u.id = p_uid AND u.role = 'admin' AND u.is_active)) ));
    $$;
    """)

    op.execute("GRANT EXECUTE ON FUNCTION app_can_read_chunk(text, uuid, uuid, uuid) TO rag_app;")
    op.execute("GRANT EXECUTE ON FUNCTION app_can_manage_chunk(uuid, uuid) TO rag_app;")

    # 3. Enable RLS on document_chunks (DECISION #2: ENABLE without FORCE)
    op.execute("ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY;")

    # 4. SELECT policy: in Postgres, DELETE with a WHERE clause requires the
    # rows to also pass the SELECT policy (Postgres evaluates SELECT policy
    # to filter rows before applying the DELETE policy). Including
    # app_can_manage_chunk ensures active admins (C3 admin delete-any) and
    # editors can delete their permitted chunks without being filtered out by
    # read-only audience boundaries.
    op.execute("""
    CREATE POLICY p_chunks_read ON document_chunks FOR SELECT TO rag_app
      USING (EXISTS (
        SELECT 1 FROM documents d
        WHERE d.id = document_id
          AND (
            app_can_read_chunk(
              d.scope,
              d.owner_id,
              d.group_id,
              NULLIF(current_setting('app.user_id', true), '')::uuid
            )
            OR
            app_can_manage_chunk(
              d.id,
              NULLIF(current_setting('app.user_id', true), '')::uuid
            )
          )
      ));
    """)

    # 5. INSERT, UPDATE, DELETE write policies
    op.execute("""
    CREATE POLICY p_chunks_insert ON document_chunks FOR INSERT TO rag_app
      WITH CHECK (app_can_manage_chunk(
        document_id,
        NULLIF(current_setting('app.user_id', true), '')::uuid
      ));
    """)

    op.execute("""
    CREATE POLICY p_chunks_update ON document_chunks FOR UPDATE TO rag_app
      USING (app_can_manage_chunk(
        document_id,
        NULLIF(current_setting('app.user_id', true), '')::uuid
      ))
      WITH CHECK (app_can_manage_chunk(
        document_id,
        NULLIF(current_setting('app.user_id', true), '')::uuid
      ));
    """)

    op.execute("""
    CREATE POLICY p_chunks_delete ON document_chunks FOR DELETE TO rag_app
      USING (app_can_manage_chunk(
        document_id,
        NULLIF(current_setting('app.user_id', true), '')::uuid
      ));
    """)


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS p_chunks_delete ON document_chunks;")
    op.execute("DROP POLICY IF EXISTS p_chunks_update ON document_chunks;")
    op.execute("DROP POLICY IF EXISTS p_chunks_insert ON document_chunks;")
    op.execute("DROP POLICY IF EXISTS p_chunks_read ON document_chunks;")
    op.execute("ALTER TABLE document_chunks DISABLE ROW LEVEL SECURITY;")
    op.execute("DROP FUNCTION IF EXISTS app_can_manage_chunk(uuid, uuid);")
    op.execute("DROP FUNCTION IF EXISTS app_can_read_chunk(text, uuid, uuid, uuid);")
