"""Persist outbound Seerr moderation actions for replay."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a6b7c8d9e0f1"
down_revision: str | None = "z4a5b6c7d8e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "seerr_request_action",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("local_request_id", sa.Uuid(), nullable=False),
        sa.Column("seerr_request_id", sa.Integer(), nullable=True),
        sa.Column("seerr_media_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "attempt_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.Uuid(), nullable=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("http_succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('approve','decline','delete','mark_available')",
            name="seerr_request_action_kind_valid",
        ),
        sa.UniqueConstraint(
            "local_request_id",
            "sequence",
            name="uq_seerr_request_action_local_seq",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_seerr_request_action_subject_open",
        "seerr_request_action",
        ["seerr_request_id", "sequence"],
        unique=False,
    )
    op.create_index(
        "ix_seerr_request_action_local_request_id",
        "seerr_request_action",
        ["local_request_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_seerr_request_action_local_request_id",
        table_name="seerr_request_action",
    )
    op.drop_index(
        "ix_seerr_request_action_subject_open",
        table_name="seerr_request_action",
    )
    op.drop_table("seerr_request_action")
