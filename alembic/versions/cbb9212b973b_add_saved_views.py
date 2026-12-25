"""Add the saved views of the lists."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "cbb9212b973b"
down_revision: str | None = "e8a01fdc39ba"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "saved_view",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("list_name", sa.String(40), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("query", sa.String(4000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "uq_saved_view_user_list_name",
        "saved_view",
        ["user_id", "list_name", sa.text("lower(name)")],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("saved_view")
