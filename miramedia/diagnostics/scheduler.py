"""Read-only scheduled-task snapshot for the diagnostics page."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.diagnostics.schemas import (
    DiagnosticsScheduledTask,
    DiagnosticsScheduler,
    DiagnosticsWorkerHealth,
    DiagnosticsWorkerHealthWorker,
)
from miramedia.scheduler import scheduled_crons
from miramedia.scheduler_worker_health import (
    STALE_AFTER_SECONDS,
    WORKER_ROLES,
    WorkerHealthRow,
    age_seconds_floor,
    derive_worker_state,
    public_error_class,
    public_stop_reason,
    read_worker_health_db_now,
    read_worker_health_rows,
)
from miramedia.task_runtime import TASKS

log = logging.getLogger(__name__)


def task_display_name(task_name: str) -> str:
    short = task_name.rsplit(":", 1)[-1].removesuffix("_task")
    return short.replace("_", " ")


async def _safe_rollback(db: AsyncSession) -> None:
    try:
        await db.rollback()
    except Exception:
        log.debug("diagnostics scheduler rollback failed", exc_info=True)


async def _try_rows(db: AsyncSession, sql: str) -> list[dict[str, object]] | None:
    """Return rows, or None when the query could not run (missing table, etc.)."""
    try:
        result = await db.execute(text(sql))
    except Exception:
        log.debug("diagnostics scheduler query failed", exc_info=True)
        await _safe_rollback(db)
        return None
    if result is None:
        return None
    mappings = getattr(result, "mappings", None)
    if callable(mappings):
        return [dict(row) for row in mappings().all()]
    rows = result.all() if hasattr(result, "all") else []
    out: list[dict[str, object]] = []
    for row in rows:
        mapping = getattr(row, "_mapping", None)
        out.append(dict(mapping) if mapping is not None else dict(row))
    return out


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None


def _as_int0(value: object) -> int:
    parsed = _as_int(value)
    return 0 if parsed is None else parsed


def _as_datetime(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None


def _lane_for(task_name: str) -> str:
    spec = TASKS.get(task_name)
    return spec.lane if spec is not None else "background"


def _worker_health_from_rows(
    rows: list[WorkerHealthRow] | None,
    db_now: datetime | None,
) -> DiagnosticsWorkerHealth:
    if rows is None:
        return DiagnosticsWorkerHealth(
            status="unknown",
            published=None,
            stale_after_seconds=STALE_AFTER_SECONDS,
            db_now=None,
            workers=None,
        )
    if not rows:
        return DiagnosticsWorkerHealth(
            status="ok",
            published=False,
            stale_after_seconds=STALE_AFTER_SECONDS,
            db_now=db_now,
            workers=[
                DiagnosticsWorkerHealthWorker(
                    role=role,
                    state="unknown",
                    owner_epoch=None,
                    observed_at=None,
                    age_seconds=None,
                    error_class=None,
                    stop_reason=None,
                )
                for role in WORKER_ROLES
            ],
        )
    by_role = {row.role: row for row in rows}
    workers: list[DiagnosticsWorkerHealthWorker] = []
    for role in WORKER_ROLES:
        row = by_role.get(role)
        if row is None:
            workers.append(
                DiagnosticsWorkerHealthWorker(
                    role=role,
                    state="unknown",
                    owner_epoch=None,
                    observed_at=None,
                    age_seconds=None,
                    error_class=None,
                    stop_reason=None,
                )
            )
            continue
        state = derive_worker_state(row.phase, row.observed_at, db_now)
        workers.append(
            DiagnosticsWorkerHealthWorker(
                role=role,
                state=state,
                owner_epoch=row.owner_epoch,
                observed_at=row.observed_at,
                age_seconds=age_seconds_floor(row.observed_at, db_now),
                error_class=public_error_class(state, row.error_class),
                stop_reason=public_stop_reason(state, row.stop_reason),
            )
        )
    return DiagnosticsWorkerHealth(
        status="ok",
        published=True,
        stale_after_seconds=STALE_AFTER_SECONDS,
        db_now=db_now,
        workers=workers,
    )


async def _collect_worker_health(db: AsyncSession) -> DiagnosticsWorkerHealth:
    rows, db_now = await read_worker_health_rows(db)
    if rows is None:
        return _worker_health_from_rows(None, None)
    if not rows:
        db_now = await read_worker_health_db_now(db)
        if db_now is None:
            return _worker_health_from_rows(None, None)
        return _worker_health_from_rows([], db_now)
    if db_now is None:
        db_now = await read_worker_health_db_now(db)
        if db_now is None:
            return _worker_health_from_rows(None, None)
    return _worker_health_from_rows(rows, db_now)


async def get_scheduler_diagnostics(db: AsyncSession) -> DiagnosticsScheduler:
    catalog = scheduled_crons()
    schedule_rows = await _try_rows(
        db, "SELECT schedule_name, schedule FROM dbos.workflow_schedules"
    )
    schedules_loaded = schedule_rows is not None
    stored_crons: dict[str, str] = {}
    for row in schedule_rows or []:
        name = str(row.get("schedule_name") or "")
        if name:
            stored_crons[name] = str(row.get("schedule") or "")

    # Waiting jobs per task and lane. Scheduled runs wait under the cron
    # wrapper workflow, so they count toward the lane total only.
    queue_rows = await _try_rows(
        db,
        "SELECT name, queue_name, count(*)::int AS queued "
        "FROM dbos.workflow_status "
        "WHERE status IN ('ENQUEUED', 'DELAYED') "
        "AND queue_name IN ('interactive', 'background') "
        "GROUP BY name, queue_name",
    )
    queued_by_task: dict[str, int] = {}
    lane_totals: dict[str, int] | None = None
    if queue_rows is not None:
        lane_totals = {"interactive": 0, "background": 0}
        for row in queue_rows:
            count = _as_int0(row.get("queued"))
            lane = str(row.get("queue_name") or "")
            if lane in lane_totals:
                lane_totals[lane] += count
            name = str(row.get("name") or "")
            if name in TASKS:
                queued_by_task[name] = queued_by_task.get(name, 0) + count

    names = (set(catalog) | set(stored_crons)) & set(TASKS)
    tasks: list[DiagnosticsScheduledTask] = []
    for task_name in names:
        lane = _lane_for(task_name)
        queued = queued_by_task.get(task_name)
        if queued is None and lane_totals is not None:
            queued = 0
        tasks.append(
            DiagnosticsScheduledTask(
                task_name=task_name,
                display_name=task_display_name(task_name),
                broker="interactive" if lane == "interactive" else "background",
                cron=stored_crons.get(task_name) or catalog.get(task_name),
                queued=queued,
            )
        )
    tasks.sort(key=lambda item: item.display_name)
    worker_health = await _collect_worker_health(db)
    return DiagnosticsScheduler(
        generated_at=datetime.now(UTC),
        tasks=tasks,
        queue_background=None if lane_totals is None else lane_totals["background"],
        queue_interactive=None if lane_totals is None else lane_totals["interactive"],
        schedules_loaded=schedules_loaded,
        worker_health=worker_health,
    )
