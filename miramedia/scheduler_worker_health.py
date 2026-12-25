"""Shared scheduler worker health rows (one for each role, fenced by owner token)."""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Text, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.advisory_locks import SCHEDULER_ADVISORY_LOCK_KEY
from miramedia.database import Base, SessionLocalBackground
from miramedia.scheduler_leadership import (
    LEADERSHIP_CHECK_TIMEOUT_SECONDS,
    SchedulerLeadership,
    advisory_lock_halves,
)

if TYPE_CHECKING:
    from miramedia.startup import SchedulerContext

log = logging.getLogger(__name__)

STALE_AFTER_SECONDS = 45
HEARTBEAT_INTERVAL_SECONDS = 15.0

WORKER_ROLES: tuple[str, ...] = (
    "tasks",
    "encode",
    "preview",
)

LOG_NAME_TO_ROLE: dict[str, str] = {
    "task runtime": "tasks",
    "encode worker": "encode",
    "preview worker": "preview",
}

WorkerPhase = Literal["starting", "running", "stopped", "failed"]
WorkerDerivedState = Literal[
    "healthy", "starting", "stopped", "failed", "stale", "unknown"
]
StopReason = Literal["graceful", "fail_stop", "leadership_lost", "not_started"]

ERROR_CLASS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
INVALID_ERROR_CLASS = "InvalidErrorClass"

_ROLE_CHECK = "role IN ('tasks', 'encode', 'preview')"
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

_EPOCH_BUMP_SQL = text(
    """
    INSERT INTO scheduler_worker_health (
        role, phase, owner_epoch, owner_token, observed_at, error_class, stop_reason
    )
    SELECT
        roles.role,
        'starting',
        next.epoch,
        :token,
        clock_timestamp(),
        NULL,
        NULL
    FROM (
        VALUES
            ('tasks'),
            ('encode'),
            ('preview')
    ) AS roles(role)
    CROSS JOIN (
        SELECT COALESCE(MAX(owner_epoch), 0) + 1 AS epoch
        FROM scheduler_worker_health
    ) AS next
    WHERE EXISTS (
        SELECT 1
        FROM pg_locks
        WHERE locktype = 'advisory'
          AND pid = pg_backend_pid()
          AND granted
          AND classid = :classid
          AND objid = :objid
    )
    ON CONFLICT (role) DO UPDATE SET
        phase = 'starting',
        owner_epoch = EXCLUDED.owner_epoch,
        owner_token = EXCLUDED.owner_token,
        observed_at = EXCLUDED.observed_at,
        error_class = NULL,
        stop_reason = NULL
    WHERE scheduler_worker_health.owner_epoch < EXCLUDED.owner_epoch
    """
)

_READ_ROWS_SQL = text(
    """
    SELECT
        role,
        phase,
        owner_epoch,
        observed_at,
        error_class,
        stop_reason,
        clock_timestamp() AS db_now
    FROM scheduler_worker_health
    """
)

_CLOCK_SQL = text("SELECT clock_timestamp() AS db_now")


class SchedulerWorkerHealth(Base):
    __tablename__ = "scheduler_worker_health"
    __table_args__ = (
        CheckConstraint(_ROLE_CHECK, name="ck_scheduler_worker_health_role"),
        CheckConstraint(_PHASE_CHECK, name="ck_scheduler_worker_health_phase"),
        CheckConstraint(
            _PHASE_FIELD_CHECK, name="ck_scheduler_worker_health_phase_fields"
        ),
        CheckConstraint(
            _STOP_REASON_CHECK, name="ck_scheduler_worker_health_stop_reason"
        ),
        CheckConstraint(
            _ERROR_CLASS_CHECK, name="ck_scheduler_worker_health_error_class"
        ),
    )

    role: Mapped[str] = mapped_column(Text, primary_key=True)
    phase: Mapped[str] = mapped_column(Text, nullable=False)
    owner_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    owner_token: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    error_class: Mapped[str | None] = mapped_column(Text, nullable=True)
    stop_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


@dataclass(frozen=True, slots=True)
class WorkerHealthRow:
    role: str
    phase: str | None
    owner_epoch: int | None
    observed_at: datetime | None
    error_class: str | None
    stop_reason: str | None


def normalize_error_class(token: str | None) -> str | None:
    if token is None:
        return None
    if ERROR_CLASS_RE.fullmatch(token):
        return token
    return INVALID_ERROR_CLASS


def _is_aware(dt: datetime | None) -> bool:
    return (
        dt is not None and dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None
    )


def derive_worker_state(
    phase: str | None,
    observed_at: datetime | None,
    db_now: datetime | None,
) -> WorkerDerivedState:
    if phase is None or observed_at is None or db_now is None:
        return "unknown"
    if not _is_aware(observed_at) or not _is_aware(db_now):
        return "unknown"
    if phase == "failed":
        return "failed"
    if phase == "stopped":
        return "stopped"
    if phase not in ("starting", "running"):
        return "unknown"
    stale_boundary = observed_at + timedelta(seconds=STALE_AFTER_SECONDS)
    if db_now > stale_boundary:
        return "stale"
    if phase == "starting":
        return "starting"
    return "healthy"


def age_seconds_floor(
    observed_at: datetime | None, db_now: datetime | None
) -> int | None:
    if observed_at is None or db_now is None:
        return None
    if not _is_aware(observed_at) or not _is_aware(db_now):
        return None
    delta = db_now - observed_at
    return max(0, int(delta.total_seconds()))


def public_stop_reason(state: WorkerDerivedState, raw: str | None) -> StopReason | None:
    if state != "stopped":
        return None
    if raw in ("graceful", "fail_stop", "leadership_lost", "not_started"):
        return raw  # type: ignore[return-value]
    return None


def public_error_class(state: WorkerDerivedState, raw: str | None) -> str | None:
    if state != "failed":
        return None
    return normalize_error_class(raw)


def role_from_log_name(log_name: str) -> str | None:
    return LOG_NAME_TO_ROLE.get(log_name)


def ensure_health_candidate_token(ctx: SchedulerContext) -> UUID:
    if ctx.health_candidate_token is None:
        ctx.health_candidate_token = uuid.uuid4()
    return ctx.health_candidate_token


def _lock_halves() -> tuple[int, int]:
    return advisory_lock_halves(SCHEDULER_ADVISORY_LOCK_KEY)


async def _read_health_rows_on_connection(
    connection: AsyncConnection,
) -> list[WorkerHealthRow]:
    result = await connection.execute(_READ_ROWS_SQL)
    return [
        WorkerHealthRow(
            role=str(mapping["role"]),
            phase=str(mapping["phase"]) if mapping["phase"] is not None else None,
            owner_epoch=int(mapping["owner_epoch"])
            if mapping["owner_epoch"] is not None
            else None,
            observed_at=mapping["observed_at"],
            error_class=mapping["error_class"],
            stop_reason=mapping["stop_reason"],
        )
        for mapping in result.mappings()
    ]


async def _read_epoch_bump_outcome(
    connection: AsyncConnection, candidate: UUID
) -> tuple[bool, int | None]:
    rows = await _read_health_rows_on_connection(connection)
    if len(rows) != len(WORKER_ROLES):
        return False, None
    result = await connection.execute(
        text("SELECT role, owner_token, owner_epoch FROM scheduler_worker_health")
    )
    by_role: dict[str, tuple[UUID, int]] = {}
    for mapping in result.mappings():
        by_role[str(mapping["role"])] = (
            mapping["owner_token"],
            int(mapping["owner_epoch"]),
        )
    if set(by_role) != set(WORKER_ROLES):
        return False, None
    if any(tok != candidate for tok, _epoch in by_role.values()):
        return False, None
    epoch = next(iter(by_role.values()))[1]
    return True, epoch


async def _execute_epoch_bump(connection: AsyncConnection, candidate: UUID) -> None:
    classid, objid = _lock_halves()
    await connection.execute(
        _EPOCH_BUMP_SQL,
        {"token": candidate, "classid": classid, "objid": objid},
    )


async def publish_starting_on_leadership(
    leadership: SchedulerLeadership,
    ctx: SchedulerContext,
) -> None:
    """Bump or confirm starting rows on the pinned leadership connection."""
    if not leadership.is_leader or leadership.connection is None:
        return
    if ctx.health_token is not None:
        return
    candidate = ensure_health_candidate_token(ctx)
    connection = leadership.connection

    async def _attempt() -> tuple[bool, int | None]:
        async with leadership.io_lock:
            return await _try_confirm_or_bump(connection, candidate)

    try:
        confirmed, epoch = await asyncio.wait_for(
            _attempt(),
            timeout=LEADERSHIP_CHECK_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        log.warning("Scheduler worker health starting publication timed out")
        return
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "Scheduler worker health starting publication failed (%s)",
            type(exc).__name__,
        )
        return
    if confirmed:
        ctx.health_token = candidate
        if epoch is not None:
            ctx.health_epoch = epoch


async def _try_confirm_or_bump(
    connection: AsyncConnection, candidate: UUID
) -> tuple[bool, int | None]:
    try:
        confirmed, epoch = await _read_epoch_bump_outcome(connection, candidate)
    except Exception:  # noqa: BLE001
        return False, None
    if confirmed:
        return True, epoch
    await _execute_epoch_bump(connection, candidate)
    try:
        return await _read_epoch_bump_outcome(connection, candidate)
    except Exception:  # noqa: BLE001
        return False, None


def live_roles_from_context(ctx: SchedulerContext) -> list[str]:
    live: list[str] = []
    mapping = (
        ("tasks", ctx.task_runtime_task),
        ("encode", ctx.encode_worker_task),
        ("preview", ctx.encode_preview_worker_task),
    )
    for role, task in mapping:
        if task is not None and not task.done():
            live.append(role)
    return live


async def publish_running(ctx: SchedulerContext) -> None:
    token = ctx.health_token
    if token is None or SessionLocalBackground is None:
        return
    live = live_roles_from_context(ctx)
    if not live:
        return
    sql = text(
        """
        UPDATE scheduler_worker_health
        SET
            phase = CASE
                WHEN phase = 'starting' THEN 'running'
                ELSE phase
            END,
            observed_at = clock_timestamp()
        WHERE owner_token = :token
          AND role = ANY(:live_roles)
          AND phase IN ('starting', 'running')
        """
    )
    try:
        async with SessionLocalBackground() as db:
            await db.execute(sql, {"token": token, "live_roles": live})
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        log.warning("Scheduler worker health write failed (%s)", type(exc).__name__)


async def _heartbeat_transaction(ctx: SchedulerContext) -> None:
    token = ctx.health_token
    if token is None or SessionLocalBackground is None:
        return
    live = live_roles_from_context(ctx)
    if not live:
        return
    sql = text(
        """
        UPDATE scheduler_worker_health
        SET
            phase = CASE
                WHEN phase = 'starting' THEN 'running'
                ELSE phase
            END,
            observed_at = clock_timestamp()
        WHERE owner_token = :token
          AND role = ANY(:live_roles)
          AND phase IN ('starting', 'running')
        """
    )
    async with SessionLocalBackground() as db:
        await db.execute(sql, {"token": token, "live_roles": live})
        await db.commit()


async def publish_failed_role(ctx: SchedulerContext) -> None:
    token = ctx.health_token
    role = ctx.health_failed_role
    if token is None or role is None or SessionLocalBackground is None:
        return
    error_class = normalize_error_class(ctx.health_failed_error_class)
    sql = text(
        """
        UPDATE scheduler_worker_health
        SET phase = 'failed',
            error_class = :error_class,
            stop_reason = NULL,
            observed_at = clock_timestamp()
        WHERE role = :failed_role
          AND owner_token = :token
        """
    )
    try:
        async with SessionLocalBackground() as db:
            await db.execute(
                sql,
                {
                    "error_class": error_class,
                    "failed_role": role,
                    "token": token,
                },
            )
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        log.warning("Scheduler worker health write failed (%s)", type(exc).__name__)


async def publish_terminal_health(ctx: SchedulerContext) -> None:
    token = ctx.health_token
    if token is None or SessionLocalBackground is None:
        return
    failed_role = ctx.health_failed_role
    process_reason = ctx.health_stop_reason
    started = list(ctx.health_started_roles)
    _terminal_stopped_sql = """
        UPDATE scheduler_worker_health
        SET phase = 'stopped',
            stop_reason = CASE
                WHEN CAST(:process_reason AS text) = 'leadership_lost'
                    THEN 'leadership_lost'
                WHEN NOT (role = ANY(:started_roles)) THEN 'not_started'
                WHEN CAST(:process_reason AS text) = 'fail_stop' THEN 'fail_stop'
                ELSE 'graceful'
            END,
            error_class = NULL,
            observed_at = clock_timestamp()
        WHERE owner_token = :token
          AND phase <> 'failed'
    """
    if failed_role is not None:
        sql = text(_terminal_stopped_sql + "          AND role <> :failed_role\n")
        params: dict[str, object] = {
            "process_reason": process_reason,
            "started_roles": started,
            "token": token,
            "failed_role": failed_role,
        }
    else:
        sql = text(_terminal_stopped_sql)
        params = {
            "process_reason": process_reason,
            "started_roles": started,
            "token": token,
        }
    try:
        async with SessionLocalBackground() as db:
            await db.execute(sql, params)
            if failed_role is not None:
                await db.execute(
                    text(
                        """
                        UPDATE scheduler_worker_health
                        SET phase = 'failed',
                            error_class = :error_class,
                            stop_reason = NULL,
                            observed_at = clock_timestamp()
                        WHERE role = :failed_role
                          AND owner_token = :token
                        """
                    ),
                    {
                        "error_class": normalize_error_class(
                            ctx.health_failed_error_class
                        ),
                        "failed_role": failed_role,
                        "token": token,
                    },
                )
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        log.warning("Scheduler worker health write failed (%s)", type(exc).__name__)


async def _health_publisher_tick(ctx: SchedulerContext) -> None:
    if ctx.health_token is None:
        leadership = ctx.scheduler_leadership
        if not isinstance(leadership, SchedulerLeadership) or not leadership.is_leader:
            return
        await publish_starting_on_leadership(leadership, ctx)
        return
    await _heartbeat_transaction(ctx)


async def run_health_publisher(ctx: SchedulerContext) -> None:
    while ctx.health_heartbeats_enabled:
        await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
        if not ctx.health_heartbeats_enabled:
            break
        try:
            await asyncio.wait_for(
                _health_publisher_tick(ctx),
                timeout=LEADERSHIP_CHECK_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            log.warning("Scheduler worker health write failed (TimeoutError)")
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "Scheduler worker health write failed (%s)",
                type(exc).__name__,
            )


def mark_role_started(ctx: SchedulerContext, role: str) -> None:
    ctx.health_started_roles.add(role)


def start_health_publisher(ctx: SchedulerContext) -> None:
    if ctx.health_publisher_task is not None and not ctx.health_publisher_task.done():
        return
    ctx.health_heartbeats_enabled = True
    ctx.health_publisher_task = asyncio.create_task(
        run_health_publisher(ctx),
        name="scheduler-worker-health-publisher",
    )


async def finish_scheduler_health_startup(
    leadership: SchedulerLeadership,
    ctx: SchedulerContext,
) -> None:
    """After worker tasks exist: running write + heartbeat loop."""
    for role in WORKER_ROLES:
        task_map = {
            "tasks": ctx.task_runtime_task,
            "encode": ctx.encode_worker_task,
            "preview": ctx.encode_preview_worker_task,
        }
        if task_map.get(role) is not None:
            mark_role_started(ctx, role)
    try:
        await asyncio.wait_for(
            publish_running(ctx), timeout=LEADERSHIP_CHECK_TIMEOUT_SECONDS
        )
    except TimeoutError:
        log.warning("Scheduler worker health write failed (TimeoutError)")
    except Exception as exc:  # noqa: BLE001
        log.warning("Scheduler worker health write failed (%s)", type(exc).__name__)
    if leadership.is_leader:
        start_health_publisher(ctx)


async def read_worker_health_rows(
    db: AsyncSession,
) -> tuple[list[WorkerHealthRow] | None, datetime | None]:
    """Return (rows, db_now). None rows means the read failed."""
    try:
        result = await db.execute(_READ_ROWS_SQL)
    except Exception as exc:  # noqa: BLE001
        log.debug("scheduler worker health read failed (%s)", type(exc).__name__)
        try:
            await db.rollback()
        except Exception as rollback_exc:  # noqa: BLE001
            log.debug(
                "scheduler worker health rollback failed (%s)",
                type(rollback_exc).__name__,
            )
        return None, None
    if result is None:
        return None, None
    mappings_fn = getattr(result, "mappings", None)
    if not callable(mappings_fn):
        return None, None
    db_now: datetime | None = None
    rows: list[WorkerHealthRow] = []
    for mapping in mappings_fn():
        if db_now is None and mapping.get("db_now") is not None:
            db_now = mapping["db_now"]
        rows.append(
            WorkerHealthRow(
                role=str(mapping["role"]),
                phase=str(mapping["phase"]) if mapping["phase"] is not None else None,
                owner_epoch=int(mapping["owner_epoch"])
                if mapping["owner_epoch"] is not None
                else None,
                observed_at=mapping["observed_at"],
                error_class=str(mapping["error_class"])
                if mapping["error_class"] is not None
                else None,
                stop_reason=str(mapping["stop_reason"])
                if mapping["stop_reason"] is not None
                else None,
            )
        )
    return rows, db_now


async def read_worker_health_db_now(db: AsyncSession) -> datetime | None:
    try:
        result = await db.execute(_CLOCK_SQL)
        if result is None:
            return None
        mappings_fn = getattr(result, "mappings", None)
        if not callable(mappings_fn):
            return None
        row = mappings_fn().first()
        if row is None:
            return None
        return row["db_now"]
    except Exception as exc:  # noqa: BLE001
        log.debug("scheduler worker health clock read failed (%s)", type(exc).__name__)
        try:
            await db.rollback()
        except Exception as rollback_exc:  # noqa: BLE001
            log.debug(
                "scheduler worker health rollback failed (%s)",
                type(rollback_exc).__name__,
            )
        return None
