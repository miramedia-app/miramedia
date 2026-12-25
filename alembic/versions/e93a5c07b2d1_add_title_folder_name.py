"""Add show.folder_name and movie.folder_name."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e93a5c07b2d1"
down_revision: str | None = "d07c5e92a1b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("show", sa.Column("folder_name", sa.String(), nullable=True))
    op.add_column("movie", sa.Column("folder_name", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("movie", "folder_name")
    op.drop_column("show", "folder_name")
