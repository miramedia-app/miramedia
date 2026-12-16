"""Replace taskiq with the DBOS task runtime.

Revision ID: d1e2f3a4b5c6
Revises: f4a5b6c7d8e9
Create Date: 2026-11-15 00:00:00.000000

Drops the taskiq queue and schedule tables; DBOS keeps its own tables in the
``dbos`` schema, created by ``miramedia.task_runtime.ensure_task_schema``.
Jobs still queued in taskiq are dropped: scheduled tasks run again on their
next tick, and user actions can be repeated.

The scheduler health table now has one ``tasks`` role in place of the three
taskiq roles (interactive_receiver, background_receiver, cron).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "f4a5b6c7d8e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLE_CONSTRAINT = "ck_scheduler_worker_health_role"
_NEW_ROLES = "role IN ('tasks', 'encode', 'preview')"
_OLD_ROLES = (
    "role IN ('interactive_receiver', 'background_receiver', 'cron', "
    "'encode', 'preview')"
)


def upgrade() -> None:
    for table in (
        "taskiq_messages_interactive",
        "taskiq_messages_background",
        "taskiq_schedulers",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")  # noqa: S608 -- fixed names

    # Health rows are rewritten by the next leader; drop the old roles first.
    op.execute(
        "DELETE FROM scheduler_worker_health "
        "WHERE role IN ('interactive_receiver', 'background_receiver', 'cron')"
    )
    op.drop_constraint(_ROLE_CONSTRAINT, "scheduler_worker_health", type_="check")
    op.create_check_constraint(_ROLE_CONSTRAINT, "scheduler_worker_health", _NEW_ROLES)


def downgrade() -> None:
    op.execute("DELETE FROM scheduler_worker_health WHERE role = 'tasks'")
    op.drop_constraint(_ROLE_CONSTRAINT, "scheduler_worker_health", type_="check")
    op.create_check_constraint(_ROLE_CONSTRAINT, "scheduler_worker_health", _OLD_ROLES)
    # taskiq recreated its own tables on startup; nothing to restore here.
