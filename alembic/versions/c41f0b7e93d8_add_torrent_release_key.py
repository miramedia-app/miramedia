"""Add torrent.release_key and remove job IDs that are no deny-list key.

A SABnzbd job ID identifies one job and not a release, so it never matched a
later search result.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c41f0b7e93d8"
down_revision: str | None = "9e3d71c4ab52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NO_HASH = "!~ '^[0-9a-fA-F]{40}([0-9a-fA-F]{24})?$'"


def upgrade() -> None:
    op.add_column(
        "torrent", sa.Column("release_key", sa.String(length=40), nullable=True)
    )
    op.execute(f"DELETE FROM torrent_block WHERE info_hash {_NO_HASH}")  # noqa: S608
    for table in ("episode_file", "movie_file"):
        op.execute(
            f"UPDATE {table} SET source_info_hash = NULL "  # noqa: S608
            f"WHERE source_info_hash {_NO_HASH}"
        )


def downgrade() -> None:
    op.drop_column("torrent", "release_key")
