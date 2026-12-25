"""Drop the table ``subtitle_record``. The app wrote it and never read it."""

from collections.abc import Sequence

from alembic import op

revision: str = "c1f07a9e3b64"
down_revision: str | None = "52d2c1e81c75"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DROP TABLE subtitle_record")
    # The player now finds a subtitle from the name of the video file.
    op.execute("DELETE FROM media_file_inventory WHERE kind = 'subtitle'")


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE subtitle_record (
            id uuid NOT NULL,
            media_type character varying NOT NULL,
            episode_id uuid,
            movie_id uuid,
            language character varying NOT NULL,
            source character varying NOT NULL,
            provider character varying,
            downloaded_at timestamp with time zone DEFAULT now() NOT NULL,
            CONSTRAINT subtitle_record_pkey PRIMARY KEY (id),
            CONSTRAINT subtitle_record_episode_xor_movie
                CHECK ((episode_id IS NULL) <> (movie_id IS NULL)),
            CONSTRAINT subtitle_record_episode_id_fkey
                FOREIGN KEY (episode_id) REFERENCES episode(id) ON DELETE CASCADE,
            CONSTRAINT subtitle_record_movie_id_fkey
                FOREIGN KEY (movie_id) REFERENCES movie(id) ON DELETE CASCADE
        )
        """
    )
    for column in ("episode", "movie"):
        op.create_index(
            f"ix_subtitle_record_{column}_id", "subtitle_record", [f"{column}_id"]
        )
        op.create_index(
            f"ix_subtitle_record_{column}_language",
            "subtitle_record",
            [f"{column}_id", "language"],
        )
