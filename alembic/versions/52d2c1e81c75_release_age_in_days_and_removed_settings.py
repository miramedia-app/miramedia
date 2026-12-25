"""Store the release age in days or null, and delete settings that were removed."""

from collections.abc import Sequence

from alembic import op

revision: str = "52d2c1e81c75"
down_revision: str | None = "b81f4c6d09e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("indexer_query_result", "age", nullable=True)
    op.alter_column("feed_item", "age", nullable=True, server_default=None)
    # Usenet ages were in seconds. The Torznab parser gave each torrent age 0.
    for table in ("indexer_query_result", "feed_item"):
        op.execute(f"UPDATE {table} SET age = age / 86400 WHERE usenet")  # noqa: S608
    op.execute("UPDATE feed_item SET age = NULL WHERE NOT usenet")
    # These settings had no effect. The Torznab list can hold API keys.
    op.execute(
        "UPDATE system_config_override SET overrides = overrides "
        "#- '{indexers,native,disabled_sites}' "
        "#- '{indexers,native,custom_torznab_sites}' "
        "#- '{metadata,desired_languages}'"
    )


def downgrade() -> None:
    for table in ("indexer_query_result", "feed_item"):
        op.execute(
            f"UPDATE {table} SET age = COALESCE(age, 0) "  # noqa: S608
            "* CASE WHEN usenet THEN 86400 ELSE 1 END"
        )
    op.alter_column("feed_item", "age", nullable=False, server_default="0")
    op.alter_column("indexer_query_result", "age", nullable=False)
