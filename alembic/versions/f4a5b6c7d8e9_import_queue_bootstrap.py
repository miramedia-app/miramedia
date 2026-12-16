"""Add import_queue_bootstrap marker for the first full queue build.

Revision ID: f4a5b6c7d8e9
Revises: e2f3a4b5c6d7
Create Date: 2026-10-30 00:00:00.000000

The table starts empty, which means "no full rebuild has committed yet": the
first imports list/count request (or the startup warm-up) rebuilds the whole
derived ``import_queue_item`` index even if incremental writers already
inserted rows into it after ``d0e1f2a3b4c5`` purged it.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f4a5b6c7d8e9"
down_revision: str | None = "e2f3a4b5c6d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "import_queue_bootstrap",
        sa.Column("id", sa.String(16), primary_key=True, nullable=False),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 'current'", name="import_queue_bootstrap_singleton"),
    )


def downgrade() -> None:
    op.drop_table("import_queue_bootstrap")
