"""add user library limits

Revision ID: 8d3dec4e2649
Revises: b90013ac6571
Create Date: 2026-12-25 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "8d3dec4e2649"
down_revision: str | None = "b90013ac6571"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # NULL means each library, so existing users keep their access.
    op.add_column("user", sa.Column("movie_libraries", sa.JSON()))
    op.add_column("user", sa.Column("show_libraries", sa.JSON()))


def downgrade() -> None:
    op.drop_column("user", "show_libraries")
    op.drop_column("user", "movie_libraries")
