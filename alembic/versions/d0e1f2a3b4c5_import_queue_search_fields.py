"""Add import_queue_item.search_fields for server-side imports search.

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-10-29 00:00:00.000000

``import_queue_item`` is a derived index. The upgrade empties it, then adds a
NOT NULL array column with no default, all in the migration transaction. The
new code's empty-index population path rebuilds every row with search fields.

Rollout: stop every queue writer (API and background workers), migrate, then
start only the new code. An old writer that omits ``search_fields`` fails with
SQLSTATE 23502 instead of storing an unsearchable row; mixed-version rollout is
unsupported. A row inserted between the DELETE and ADD COLUMN aborts the
upgrade, which then rolls back.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d0e1f2a3b4c5"
down_revision: str | None = "c9d0e1f2a3b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Derived rows only — scan history, ignored paths and library files are
    # untouched. The delete must precede the NOT NULL no-default column.
    op.execute("DELETE FROM import_queue_item")
    op.add_column(
        "import_queue_item",
        sa.Column("search_fields", postgresql.ARRAY(sa.Text()), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("import_queue_item", "search_fields")
