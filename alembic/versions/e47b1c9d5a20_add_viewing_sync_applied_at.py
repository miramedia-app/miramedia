"""Add the time at which a viewing-sync proposal was applied."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e47b1c9d5a20"
down_revision: str | None = "c1f07a9e3b64"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "viewing_sync_proposal",
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
    )
    # These actions came from a wrong reading of the Jellyfin state.
    op.execute(
        "DELETE FROM viewing_sync_proposal "
        "WHERE action IN ('delete_progress', 'clear_derived_watched')"
    )
    # An event of an episode now has the IDs of its series, so read all items again.
    op.execute("DELETE FROM viewing_sync_cursor")


def downgrade() -> None:
    op.drop_column("viewing_sync_proposal", "applied_at")
