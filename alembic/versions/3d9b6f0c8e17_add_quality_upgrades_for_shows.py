"""Add the quality upgrade rule to shows, and the time of the last upgrade search."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "3d9b6f0c8e17"
down_revision: str | None = "fcdb40fa3dbf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("show", sa.Column("quality_upgrades", sa.Boolean(), nullable=True))
    op.add_column(
        "show", sa.Column("upgrade_until_quality", sa.String(), nullable=True)
    )
    for table in ("show", "movie"):
        op.add_column(
            table,
            sa.Column(
                "quality_upgrade_checked_at", sa.DateTime(timezone=True), nullable=True
            ),
        )


def downgrade() -> None:
    for table in ("movie", "show"):
        op.drop_column(table, "quality_upgrade_checked_at")
    op.drop_column("show", "upgrade_until_quality")
    op.drop_column("show", "quality_upgrades")
