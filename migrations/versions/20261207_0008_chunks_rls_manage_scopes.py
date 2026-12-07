"""chunks RLS: the manage matrix loses its any-scope admin branch (pgvector P4b)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-07

docs/tasks/pgvector-p4b.md — B1 CONFIRMED HOLE, found by Farhad's review of
migration 0007: the third branch of app_can_manage_chunk let ANY active
admin manage chunks of ANY scope, and p_chunks_read ORed
app_can_manage_chunk into SELECT — so an active admin could SELECT,
INSERT, UPDATE and DELETE private and foreign-group chunks. That violates
the CLAUDE.md privacy rules at the RLS layer itself (C4: admins never see
content of private documents; admins have no implicit group access).

- app_can_manage_chunk REWRITTEN: every branch requires an ACTIVE user;
  private = the owner; group = an editor of an ACTIVE group (the 0007
  body also missed g.is_active here — the archived-editor write hole);
  org = an active admin. NO admin branch for private or group scopes.
- app_can_read_chunk gains ACTIVE-user checks on its user-dependent
  branches (private owner, group member) — the read half of the mandated
  disabled-user test (P4b case 7: a disabled user can neither read nor
  write on any branch). The org branch stays user-independent.
- p_chunks_read REWRITTEN to app_can_read_chunk ONLY (the OR with
  app_can_manage_chunk dropped): manage is a subset of read after the
  rewrite, so SELECT no longer widens through the manage matrix.

Admin delete-any (C3) works THROUGH the documents row: DELETE on
documents (no RLS at P4, PART 0 0.3 — app-layer can_manage governs it)
cascades the chunks away (the FK CASCADE runs as the table owner and
bypasses row security). Pinned by
tests/security/test_document_chunks_rls.py::test_admin_delete_any_is_the_
documents_row_cascade (the DECLARED rewrite of the 0007 chunk-level pin).

Downgrade restores the EXACT 0007 bodies of both functions and the 0007
p_chunks_read (OR app_can_manage_chunk) — downgrade(0008)→0007 is
byte-equivalent to a fresh 0007.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The 0007 bodies, verbatim (kept here so the downgrade rebuilds the exact
# 0007 state — never edited, only quoted).
MANAGE_0007 = """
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
"""

READ_CHUNK_0007 = """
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
"""

READ_POLICY_0007 = """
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
"""


def upgrade() -> None:
    # (b) manage matrix: every branch requires an ACTIVE user; private =
    # owner; group = ACTIVE-group editor (g.is_active — also fixes the
    # archived-editor write hole); org = active admin. No admin branch for
    # private or group scopes.
    op.execute("""
    CREATE OR REPLACE FUNCTION app_can_manage_chunk(
        p_document_id uuid,
        p_uid uuid
    )
    RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER PARALLEL SAFE AS $$
      SELECT p_uid IS NOT NULL AND EXISTS (
        SELECT 1
        FROM documents d
        JOIN users u ON u.id = p_uid
        WHERE d.id = p_document_id
          AND u.is_active
          AND (
            (d.scope = 'private' AND d.owner_id = p_uid)
            OR (d.scope = 'group' AND EXISTS (
                  SELECT 1
                  FROM group_memberships m
                  JOIN groups g ON g.id = m.group_id
                  WHERE m.group_id = d.group_id AND m.user_id = p_uid
                    AND m.role = 'editor' AND g.is_active))
            OR (d.scope = 'org' AND u.role = 'admin')
          ));
    $$;
    """)

    # The read half of P4b case 7: a DISABLED user reads nothing
    # user-dependent — their own private chunks included. The org branch
    # stays user-independent (fail closed to org-only, PART 0 0.2).
    op.execute("""
    CREATE OR REPLACE FUNCTION app_can_read_chunk(
        p_scope text,
        p_owner_id uuid,
        p_group_id uuid,
        p_uid uuid
    )
    RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER PARALLEL SAFE AS $$
      SELECT p_scope = 'org'
          OR (p_scope = 'private' AND p_uid IS NOT NULL AND p_owner_id = p_uid
              AND EXISTS (
                SELECT 1 FROM users u
                WHERE u.id = p_uid AND u.is_active))
          OR (p_scope = 'group' AND p_uid IS NOT NULL AND EXISTS (
                SELECT 1
                FROM group_memberships m
                JOIN groups g ON g.id = m.group_id
                JOIN users u ON u.id = m.user_id
                WHERE m.group_id = p_group_id AND m.user_id = p_uid
                  AND g.is_active AND u.is_active));
    $$;
    """)

    # (c) p_chunks_read = app_can_read_chunk ONLY. With the rewritten
    # matrix, manage is a subset of read, so the OR added nothing but the
    # hole; SELECT must never widen through the manage matrix again.
    op.execute("DROP POLICY p_chunks_read ON document_chunks;")
    op.execute("""
    CREATE POLICY p_chunks_read ON document_chunks FOR SELECT TO rag_app
      USING (EXISTS (
        SELECT 1 FROM documents d
        WHERE d.id = document_id
          AND app_can_read_chunk(
            d.scope,
            d.owner_id,
            d.group_id,
            NULLIF(current_setting('app.user_id', true), '')::uuid
          )
      ));
    """)


def downgrade() -> None:
    # Exact 0007 restoration: read function, manage function, and the read
    # policy WITH the OR app_can_manage_chunk (the hole included — a
    # downgrade restores the state the revision shipped, hole and all).
    op.execute("DROP POLICY IF EXISTS p_chunks_read ON document_chunks;")
    op.execute(READ_CHUNK_0007)
    op.execute(MANAGE_0007)
    op.execute("GRANT EXECUTE ON FUNCTION app_can_read_chunk(text, uuid, uuid, uuid) TO rag_app;")
    op.execute("GRANT EXECUTE ON FUNCTION app_can_manage_chunk(uuid, uuid) TO rag_app;")
    op.execute(READ_POLICY_0007)
