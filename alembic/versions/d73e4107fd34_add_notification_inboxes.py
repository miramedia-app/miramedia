"""Give each user an own notification inbox."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d73e4107fd34"
down_revision: str | None = "e47b1c9d5a20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HEALTH = "notification_delivery_health"
_HEALTH_CHECK = "ck_notification_delivery_health_provider_outcome"


def _set_health_providers(providers: str) -> None:
    op.drop_constraint(_HEALTH_CHECK, _HEALTH, type_="check")
    op.create_check_constraint(
        _HEALTH_CHECK,
        _HEALTH,
        f"(provider_id IN ({providers}) AND outcome IN ('success', 'failure')) OR "
        "(provider_id = 'suppression' AND outcome = 'suppressed')",
    )


def upgrade() -> None:
    op.add_column(
        "notification",
        sa.Column(
            "category", sa.String(16), server_default="library", nullable=False
        ),
    )
    op.add_column("notification", sa.Column("user_id", sa.Uuid(), nullable=True))
    op.add_column("notification", sa.Column("event_key", sa.String(200), nullable=True))
    op.create_foreign_key(
        "notification_user_id_fkey",
        "notification",
        "user",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "notification_event_key_key", "notification", ["event_key"]
    )
    op.create_table(
        "notification_receipt",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("notification_id", sa.Uuid(), nullable=False),
        sa.Column("read", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["notification_id"], ["notification.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "notification_id"),
    )
    op.create_index(
        "ix_notification_receipt_notification_id",
        "notification_receipt",
        ["notification_id"],
    )
    op.create_table(
        "notification_mute",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "category"),
    )
    # Until now, all administrators had one inbox together.
    op.execute(
        "INSERT INTO notification_receipt (user_id, notification_id, read) "
        'SELECT u.id, n.id, n.read FROM "user" u CROSS JOIN notification n '
        "WHERE u.is_superuser AND u.is_active"
    )
    op.drop_index("ix_notification_unread", table_name="notification")
    op.drop_column("notification", "read")
    _set_health_providers("'email', 'gotify', 'ntfy', 'pushover', 'webhook'")


def downgrade() -> None:
    op.execute(f"DELETE FROM {_HEALTH} WHERE provider_id = 'webhook'")  # noqa: S608
    _set_health_providers("'email', 'gotify', 'ntfy', 'pushover'")
    # The old inbox is for administrators, so messages for one user must go.
    op.execute("DELETE FROM notification WHERE user_id IS NOT NULL")
    op.add_column(
        "notification",
        sa.Column("read", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.execute(
        "UPDATE notification n SET read = NOT EXISTS ("
        "SELECT 1 FROM notification_receipt r "
        "WHERE r.notification_id = n.id AND NOT r.read)"
    )
    op.alter_column("notification", "read", server_default=None)
    op.create_index(
        "ix_notification_unread",
        "notification",
        ["timestamp"],
        postgresql_where=sa.text("read = false"),
    )
    op.drop_table("notification_mute")
    op.drop_table("notification_receipt")
    op.drop_constraint("notification_event_key_key", "notification", type_="unique")
    op.drop_constraint("notification_user_id_fkey", "notification", type_="foreignkey")
    op.drop_column("notification", "event_key")
    op.drop_column("notification", "user_id")
    op.drop_column("notification", "category")
