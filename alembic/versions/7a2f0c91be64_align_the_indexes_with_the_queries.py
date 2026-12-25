"""Remove repeated indexes, index the IMDb ID of movies, and defer list positions."""

from collections.abc import Sequence

from alembic import op

revision: str = "7a2f0c91be64"
down_revision: str | None = "c54226fbf26d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A unique index on the same columns does the work of each of these.
    op.drop_index("ix_media_file_inventory_lookup", table_name="media_file_inventory")
    op.drop_index("ix_encode_preview_item_run_ordinal", table_name="encode_preview_item")
    op.create_index("ix_movie_imdb_id", "movie", ["imdb_id"])
    op.drop_index("uq_watchlist_item_list_position", table_name="watchlist_item")
    op.create_unique_constraint(
        "uq_watchlist_item_list_position",
        "watchlist_item",
        ["watchlist_id", "position"],
        deferrable=True,
    )


def downgrade() -> None:
    op.drop_constraint("uq_watchlist_item_list_position", "watchlist_item")
    op.create_index(
        "uq_watchlist_item_list_position",
        "watchlist_item",
        ["watchlist_id", "position"],
        unique=True,
    )
    op.drop_index("ix_movie_imdb_id", table_name="movie")
    op.create_index(
        "ix_encode_preview_item_run_ordinal",
        "encode_preview_item",
        ["run_id", "ordinal"],
    )
    op.create_index(
        "ix_media_file_inventory_lookup",
        "media_file_inventory",
        ["file_id", "kind", "language"],
    )
