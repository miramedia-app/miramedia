"""Store when the disk check first did not find a library file.

The Status page shows the checksum errors, so their import queue rows go away.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f1d6082fb621"
down_revision: str | None = "3d9b6f0c8e17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("episode_file", "movie_file"):
        op.add_column(
            table,
            sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True),
        )
    op.execute("DELETE FROM import_queue_item WHERE kind = 'integrity'")
    # The next read builds the queue again.
    op.execute("DELETE FROM import_queue_bootstrap")


def downgrade() -> None:
    for table in ("movie_file", "episode_file"):
        op.drop_column(table, "missing_since")
