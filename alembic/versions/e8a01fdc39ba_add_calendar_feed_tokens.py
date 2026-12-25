"""Add the secrets of private calendar links."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e8a01fdc39ba"
down_revision: str | None = "f1d6082fb621"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "calendar_feed_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("preview", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_calendar_feed_tokens_user_id", "calendar_feed_tokens", ["user_id"]
    )


def downgrade() -> None:
    op.drop_table("calendar_feed_tokens")
