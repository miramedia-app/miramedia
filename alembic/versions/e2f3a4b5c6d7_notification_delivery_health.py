"""Add notification_delivery_health table.

Revision ID: e2f3a4b5c6d7
Revises: d0e1f2a3b4c5
Create Date: 2026-10-29 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e2f3a4b5c6d7"
down_revision: str | None = "d0e1f2a3b4c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROVIDER_OUTCOME_CHECK = (
    "(provider_id IN ('email', 'gotify', 'ntfy', 'pushover') "
    "AND outcome IN ('success', 'failure')) OR "
    "(provider_id = 'suppression' AND outcome = 'suppressed')"
)
_ERROR_CLASS_CHECK = (
    "(outcome = 'failure' AND error_class IS NOT NULL "
    "AND error_class ~ '^[A-Za-z_][A-Za-z0-9_]{0,127}$') OR "
    "(outcome <> 'failure' AND error_class IS NULL)"
)


def upgrade() -> None:
    op.create_table(
        "notification_delivery_health",
        sa.Column("provider_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("error_class", sa.Text(), nullable=True),
        sa.Column("attempt_revision", sa.Integer(), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.CheckConstraint(
            _PROVIDER_OUTCOME_CHECK,
            name="ck_notification_delivery_health_provider_outcome",
        ),
        sa.CheckConstraint(
            _ERROR_CLASS_CHECK, name="ck_notification_delivery_health_error_class"
        ),
        sa.CheckConstraint(
            "attempt_revision >= 0",
            name="ck_notification_delivery_health_attempt_revision",
        ),
        sa.CheckConstraint(
            "generation >= 1", name="ck_notification_delivery_health_generation"
        ),
    )


def downgrade() -> None:
    op.drop_table("notification_delivery_health")
