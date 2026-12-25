"""Give each title a library name, and index the metadata check time."""

from collections.abc import Sequence

from alembic import op

revision: str = "b81f4c6d09e7"
down_revision: str | None = "e93a5c07b2d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE show SET library = 'Default' WHERE library = ''")
    op.execute("UPDATE movie SET library = 'Default' WHERE library = ''")
    op.execute(
        "UPDATE show SET list_progress_status = 'skipped' "
        "WHERE EXISTS (SELECT 1 FROM season JOIN episode ON "
        "episode.season_id = season.id WHERE season.show_id = show.id) "
        "AND NOT EXISTS (SELECT 1 FROM season JOIN episode ON "
        "episode.season_id = season.id WHERE season.show_id = show.id "
        "AND NOT episode.skipped)"
    )
    op.create_index("ix_show_last_metadata_check", "show", ["last_metadata_check"])
    op.create_index("ix_movie_last_metadata_check", "movie", ["last_metadata_check"])


def downgrade() -> None:
    op.drop_index("ix_movie_last_metadata_check", table_name="movie")
    op.drop_index("ix_show_last_metadata_check", table_name="show")
    op.execute(
        "UPDATE show SET list_progress_status = 'none' "
        "WHERE list_progress_status = 'skipped'"
    )
