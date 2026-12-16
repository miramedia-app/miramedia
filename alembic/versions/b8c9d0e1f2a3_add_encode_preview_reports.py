"""Add shared encode preview report tables.

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-10-16 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b8c9d0e1f2a3"
down_revision: str | None = "a7b8c9d0e1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUS_PAIR = (
    "(wrapper_status = 'queued' AND engine_status IS NULL) OR "
    "(wrapper_status = 'running' AND engine_status IS NULL) OR "
    "(wrapper_status = 'failed' AND engine_status IS NULL) OR "
    "(wrapper_status IS NULL AND engine_status IN ('completed', 'cancelled')) OR "
    "(wrapper_status = 'expired' AND engine_status IS NULL) OR "
    "(wrapper_status = 'expired' AND engine_status IN ('completed', 'cancelled'))"
)


def upgrade() -> None:
    op.create_table(
        "encode_preview_run",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(16), nullable=True),
        sa.Column("limit_files", sa.Integer(), nullable=False),
        sa.Column("time_budget_seconds", sa.Float(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retain_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restart_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("wrapper_status", sa.String(16), nullable=True),
        sa.Column("engine_status", sa.String(16), nullable=True),
        sa.Column("policy_snapshot", postgresql.JSONB(), nullable=True),
        sa.Column(
            "cancel_requested", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.Column("cancel_acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("claim_owner", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "counts", postgresql.JSONB(), server_default="{}", nullable=False
        ),
        sa.Column(
            "counts_complete", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.Column("truncated", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("truncation_reason", sa.String(16), nullable=True),
        sa.Column(
            "caveats", postgresql.JSONB(), server_default="[]", nullable=False
        ),
        sa.Column("failure_reason", sa.String(32), nullable=True),
        sa.Column("failure_class", sa.String(128), nullable=True),
        sa.Column("schema_version", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "wrapper_status IS NULL OR wrapper_status IN "
            "('queued','running','failed','expired')",
            name="ck_encode_preview_run_wrapper_status",
        ),
        sa.CheckConstraint(
            "engine_status IS NULL OR engine_status IN ('completed','cancelled')",
            name="ck_encode_preview_run_engine_status",
        ),
        sa.CheckConstraint(_STATUS_PAIR, name="ck_encode_preview_run_status_pair"),
        sa.CheckConstraint(
            "kind IS NULL OR kind IN ('movie', 'episode')",
            name="ck_encode_preview_run_kind",
        ),
        sa.CheckConstraint(
            "truncation_reason IS NULL OR truncation_reason IN ('file_cap', 'time_cap')",
            name="ck_encode_preview_run_truncation",
        ),
        sa.CheckConstraint(
            "failure_reason IS NULL OR failure_reason IN "
            "('worker_error','restart_exhausted','owner_lost_during_cancel','not_claimed')",
            name="ck_encode_preview_run_failure_reason",
        ),
        sa.CheckConstraint(
            "limit_files >= 1 AND limit_files <= 2000",
            name="ck_encode_preview_run_limit_files",
        ),
        sa.CheckConstraint(
            "time_budget_seconds > 0 AND time_budget_seconds <= 1800",
            name="ck_encode_preview_run_time_budget",
        ),
        sa.CheckConstraint("processed_count >= 0", name="ck_encode_preview_run_processed"),
        sa.CheckConstraint("restart_count >= 0", name="ck_encode_preview_run_restart"),
        sa.CheckConstraint("schema_version = 1", name="ck_encode_preview_run_schema_version"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["user.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "uq_encode_preview_run_global_active",
        "encode_preview_run",
        [sa.text("(1)")],
        unique=True,
        postgresql_where=sa.text("wrapper_status IN ('queued', 'running')"),
    )
    op.create_index(
        "uq_encode_preview_run_owner_active",
        "encode_preview_run",
        ["owner_user_id"],
        unique=True,
        postgresql_where=sa.text("wrapper_status IN ('queued', 'running')"),
    )
    op.create_index(
        "ix_encode_preview_run_owner_created",
        "encode_preview_run",
        ["owner_user_id", "created_at"],
    )
    op.create_index(
        "ix_encode_preview_run_owner_user_id",
        "encode_preview_run",
        ["owner_user_id"],
    )

    op.create_table(
        "encode_preview_item",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"], ["encode_preview_run.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "uq_encode_preview_item_run_ordinal",
        "encode_preview_item",
        ["run_id", "ordinal"],
        unique=True,
    )
    op.create_index(
        "ix_encode_preview_item_run_ordinal",
        "encode_preview_item",
        ["run_id", "ordinal"],
    )
    op.create_index("ix_encode_preview_item_run_id", "encode_preview_item", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_encode_preview_item_run_id", table_name="encode_preview_item")
    op.drop_index("ix_encode_preview_item_run_ordinal", table_name="encode_preview_item")
    op.drop_index("uq_encode_preview_item_run_ordinal", table_name="encode_preview_item")
    op.drop_table("encode_preview_item")
    op.drop_index("ix_encode_preview_run_owner_user_id", table_name="encode_preview_run")
    op.drop_index(
        "ix_encode_preview_run_owner_created", table_name="encode_preview_run"
    )
    op.drop_index(
        "uq_encode_preview_run_owner_active", table_name="encode_preview_run"
    )
    op.drop_index(
        "uq_encode_preview_run_global_active", table_name="encode_preview_run"
    )
    op.drop_table("encode_preview_run")
