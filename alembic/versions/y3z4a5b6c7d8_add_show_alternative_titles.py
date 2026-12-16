"""Add alternative titles to shows.

``alternative_titles`` holds the names the metadata provider lists for a show;
``custom_alternative_titles`` holds the user's own. Both start empty (NULL):
provider titles arrive with the next metadata refresh.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "y3z4a5b6c7d8"
down_revision: str | None = "x2y3z4a5b6c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "show", sa.Column("alternative_titles", postgresql.JSONB(), nullable=True)
    )
    op.add_column(
        "show",
        sa.Column("custom_alternative_titles", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("show", "custom_alternative_titles")
    op.drop_column("show", "alternative_titles")
