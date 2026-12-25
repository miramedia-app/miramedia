"""Name the feed sources and give feed items without an ID a unique index."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "fcdb40fa3dbf"
down_revision: str | None = "7a2f0c91be64"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("feed_source", sa.Column("name", sa.String(128), nullable=True))
    # Only the lookup before the insert prevented duplicates. Keep the first row.
    op.execute(
        """
        DELETE FROM feed_item AS later
        USING feed_item AS first
        WHERE later.provider_guid IS NULL AND later.info_hash IS NULL
          AND first.provider_guid IS NULL AND first.info_hash IS NULL
          AND later.source_id = first.source_id
          AND later.download_url_redacted = first.download_url_redacted
          AND (first.first_seen_at, first.id) < (later.first_seen_at, later.id)
        """
    )
    op.create_index(
        "uq_feed_item_source_url",
        "feed_item",
        ["source_id", sa.text("md5(download_url_redacted)")],
        unique=True,
        postgresql_where=sa.text("provider_guid IS NULL AND info_hash IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_feed_item_source_url", table_name="feed_item")
    op.drop_column("feed_source", "name")
