"""Allow unknown swarm counts on persisted indexer results.

Revision ID: f5a6b7c8d9e0
Revises: d1e2f3a4b5c6
Create Date: 2026-11-22 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f5a6b7c8d9e0"
down_revision: str | None = "d1e2f3a4b5c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "idx_indexer_query_result_score_seeders"
_TABLE = "indexer_query_result"


def upgrade() -> None:
    op.drop_index(_INDEX, table_name=_TABLE)
    op.alter_column(
        _TABLE,
        "seeders",
        existing_type=sa.Integer(),
        nullable=True,
    )
    op.execute(
        f"CREATE INDEX {_INDEX} ON {_TABLE} (score DESC, seeders DESC NULLS LAST)"
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name=_TABLE)
    op.execute(f"UPDATE {_TABLE} SET seeders = 0 WHERE seeders IS NULL")  # noqa: S608
    op.alter_column(
        _TABLE,
        "seeders",
        existing_type=sa.Integer(),
        nullable=False,
    )
    op.execute(f"CREATE INDEX {_INDEX} ON {_TABLE} (score DESC, seeders DESC)")
