"""P7.2: drop 'deleting' from ck_documents_status (docs/tasks/pgvector-p7.md;
design §8.4 — the §A9.1 two-system delete machinery is REMOVED at P7, so
the intermediate status it drove has no writer anymore and leaves the
vocabulary with it).

Precondition (P7.0 probe, 2026-12-10): `SELECT count(*) FROM documents
WHERE status = 'deleting'` = 0 on the dev `rag` database and on rag_test
(the truncate-per-test suite never persists one). If any row ever sat in
'deleting' when this upgrade runs, the new CHECK fails loudly — the
constraint ADD validates the whole table; there is no silent rewrite.

Downgrade restores the EXACT 0008 four-value CHECK, quoted verbatim from
migration 0004 (the constraint's birthplace) as amended by nothing since.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CHECK_0008 = "status IN ('pending', 'indexed', 'failed', 'deleting')"
CHECK_0009 = "status IN ('pending', 'indexed', 'failed')"


def upgrade() -> None:
    op.execute("ALTER TABLE documents DROP CONSTRAINT ck_documents_status")
    # ADD CONSTRAINT validates existing rows by default — a lingering
    # 'deleting' row fails loudly here, never silently rewritten.
    op.execute(
        f"ALTER TABLE documents ADD CONSTRAINT ck_documents_status CHECK ({CHECK_0009})"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE documents DROP CONSTRAINT ck_documents_status")
    op.execute(
        f"ALTER TABLE documents ADD CONSTRAINT ck_documents_status CHECK ({CHECK_0008})"
    )
