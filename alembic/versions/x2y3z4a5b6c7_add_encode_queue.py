"""Add the library encode queue."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "x2y3z4a5b6c7"
down_revision: str | None = "w1x2y3z4a5b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "encode_job",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("file_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("executor", sa.String(32), server_default="native", nullable=False),
        sa.Column("external_ref", sa.String(), nullable=True),
        sa.Column(
            "policy_snapshot", postgresql.JSONB(), server_default="{}", nullable=False
        ),
        sa.Column("working_path", sa.String(), nullable=True),
        sa.Column("source_path", sa.String(), nullable=True),
        sa.Column("progress_pct", sa.Float(), server_default="0", nullable=False),
        sa.Column("fps", sa.Float(), nullable=True),
        sa.Column("speed", sa.String(), nullable=True),
        sa.Column("eta_seconds", sa.Integer(), nullable=True),
        sa.Column(
            "source_size_bytes", sa.BigInteger(), server_default="0", nullable=False
        ),
        sa.Column("output_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("claim_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "cancel_requested", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.CheckConstraint("kind IN ('movie', 'episode')", name="ck_encode_job_kind"),
        sa.CheckConstraint(
            "status IN ('pending','running','completed','failed','cancelled')",
            name="ck_encode_job_status",
        ),
    )
    op.create_index(
        "uq_encode_job_active_file",
        "encode_job",
        ["kind", "file_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending','running')"),
    )
    op.create_index(
        "ix_encode_job_status_created", "encode_job", ["status", "created_at"]
    )
    op.create_index("ix_encode_job_file", "encode_job", ["kind", "file_id"])
    op.create_table(
        "encode_queue_state",
        sa.Column("id", sa.String(16), primary_key=True, nullable=False),
        sa.Column("paused", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.CheckConstraint("id = 'current'", name="ck_encode_queue_state_current"),
    )
    op.execute(
        sa.text("INSERT INTO encode_queue_state (id, paused) VALUES ('current', false)")
    )


def downgrade() -> None:
    op.drop_table("encode_queue_state")
    op.drop_index("ix_encode_job_file", table_name="encode_job")
    op.drop_index("ix_encode_job_status_created", table_name="encode_job")
    op.drop_index("uq_encode_job_active_file", table_name="encode_job")
    op.drop_table("encode_job")
