"""Add scheduler_worker_health table.

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-10-17 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c9d0e1f2a3b4"
down_revision: str | None = "b8c9d0e1f2a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLE_CHECK = (
    "role IN ('interactive_receiver', 'background_receiver', 'cron', "
    "'encode', 'preview')"
)
_PHASE_CHECK = "phase IN ('starting', 'running', 'stopped', 'failed')"
_PHASE_FIELD_CHECK = (
    "(phase IN ('starting', 'running') AND error_class IS NULL "
    "AND stop_reason IS NULL) OR "
    "(phase = 'failed' AND error_class IS NOT NULL AND stop_reason IS NULL) OR "
    "(phase = 'stopped' AND stop_reason IS NOT NULL AND error_class IS NULL)"
)
_STOP_REASON_CHECK = (
    "stop_reason IS NULL OR stop_reason IN "
    "('graceful', 'fail_stop', 'leadership_lost', 'not_started')"
)
_ERROR_CLASS_CHECK = (
    "error_class IS NULL OR error_class ~ '^[A-Za-z_][A-Za-z0-9_]{0,127}$'"
)


def upgrade() -> None:
    op.create_table(
        "scheduler_worker_health",
        sa.Column("role", sa.Text(), primary_key=True, nullable=False),
        sa.Column("phase", sa.Text(), nullable=False),
        sa.Column("owner_epoch", sa.BigInteger(), nullable=False),
        sa.Column(
            "owner_token",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.Column("error_class", sa.Text(), nullable=True),
        sa.Column("stop_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(_ROLE_CHECK, name="ck_scheduler_worker_health_role"),
        sa.CheckConstraint(_PHASE_CHECK, name="ck_scheduler_worker_health_phase"),
        sa.CheckConstraint(
            _PHASE_FIELD_CHECK, name="ck_scheduler_worker_health_phase_fields"
        ),
        sa.CheckConstraint(
            _STOP_REASON_CHECK, name="ck_scheduler_worker_health_stop_reason"
        ),
        sa.CheckConstraint(
            _ERROR_CLASS_CHECK, name="ck_scheduler_worker_health_error_class"
        ),
    )


def downgrade() -> None:
    op.drop_table("scheduler_worker_health")
