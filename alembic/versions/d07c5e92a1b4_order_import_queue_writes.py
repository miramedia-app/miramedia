"""Add import_queue_write, its ticket sequence and import_queue_bootstrap.ticket."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d07c5e92a1b4"
down_revision: str | None = "4b8e17d2c6f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.schema.CreateSequence(sa.Sequence("import_queue_ticket_seq")))
    op.create_table(
        "import_queue_write",
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ref_id", sa.String(), nullable=False),
        sa.Column("ticket", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("kind", "ref_id"),
    )
    op.add_column(
        "import_queue_bootstrap",
        sa.Column("ticket", sa.BigInteger(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("import_queue_bootstrap", "ticket")
    op.drop_table("import_queue_write")
    op.execute(sa.schema.DropSequence(sa.Sequence("import_queue_ticket_seq")))
