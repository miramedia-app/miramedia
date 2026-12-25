"""Add playback_progress.sampled_at."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5e2a90c7d416"
down_revision: str | None = "c41f0b7e93d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "playback_progress",
        sa.Column("sampled_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("playback_progress", "sampled_at")
