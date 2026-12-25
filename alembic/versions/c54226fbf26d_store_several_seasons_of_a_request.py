"""Store several seasons of a request."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c54226fbf26d"
down_revision: str | None = "d73e4107fd34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "media_request",
        sa.Column(
            "season_numbers",
            sa.JSON(),
            server_default="[]",
            nullable=False,
        ),
    )
    op.execute(
        "UPDATE media_request SET season_numbers = json_build_array(season_number) "
        "WHERE season_number IS NOT NULL"
    )
    op.drop_column("media_request", "season_number")


def downgrade() -> None:
    op.add_column("media_request", sa.Column("season_number", sa.Integer()))
    # The old column can hold one season. More seasons mean the whole show.
    op.execute(
        "UPDATE media_request SET season_number = (season_numbers->>0)::integer "
        "WHERE json_array_length(season_numbers) = 1"
    )
    op.drop_column("media_request", "season_numbers")
