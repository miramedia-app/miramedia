"""Add scan_run.run_token and scan_run.heartbeat_at."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4b8e17d2c6f9"
down_revision: str | None = "9d3b61f8e24a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("scan_run", sa.Column("run_token", sa.Uuid(), nullable=True))
    op.add_column(
        "scan_run",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("scan_run", "heartbeat_at")
    op.drop_column("scan_run", "run_token")
