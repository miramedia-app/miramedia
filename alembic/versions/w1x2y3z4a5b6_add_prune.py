"""Add library prune persistence and watch counts."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "w1x2y3z4a5b6"
down_revision = "v0w1x2y3z4a5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "media_watch_state",
        sa.Column("play_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.execute("UPDATE media_watch_state SET play_count = 1 WHERE watched IS TRUE")
    op.add_column(
        "movie",
        sa.Column(
            "prune_exempt", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.add_column(
        "show",
        sa.Column(
            "prune_exempt", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.create_table(
        "prune_run",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("trigger", sa.String(), nullable=False),
        sa.Column("eligible_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("selected_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("deleted_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("freed_bytes", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "items",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("prune_run")
    op.drop_column("show", "prune_exempt")
    op.drop_column("movie", "prune_exempt")
    op.drop_column("media_watch_state", "play_count")
