"""Add encode_job.source_mtime_ns."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9d3b61f8e24a"
down_revision: str | None = "5e2a90c7d416"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "encode_job", sa.Column("source_mtime_ns", sa.BigInteger(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("encode_job", "source_mtime_ns")
