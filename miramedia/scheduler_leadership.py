"""Scheduler advisory-lock acquisition, verification, and release."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import text

from miramedia import database
from miramedia.advisory_locks import SCHEDULER_ADVISORY_LOCK_KEY
from miramedia.owned_tasks import wait_owned

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection

log = logging.getLogger(__name__)


LEADERSHIP_CHECK_INTERVAL_SECONDS = 15.0
LEADERSHIP_CHECK_TIMEOUT_SECONDS = 5.0


def advisory_lock_halves(key: int) -> tuple[int, int]:
    """Split a bigint advisory key the way PostgreSQL stores it in pg_locks."""
    unsigned = key % (1 << 64)
    return (unsigned >> 32, unsigned & 0xFFFFFFFF)


@dataclass
class SchedulerLeadership:
    """Pinned connection that owns the session advisory lock when ``is_leader``."""

    connection: AsyncConnection | None
    is_leader: bool
    backend_pid: int | None = None
    io_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)


async def acquire_scheduler_leadership() -> SchedulerLeadership:
    """Try to become scheduler leader on a pinned autocommit connection."""
    connection = await database.get_engine().connect()
    lock_attempted = False
    acquired = False
    try:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        lock_attempted = True
        acquired = bool(
            await connection.scalar(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": SCHEDULER_ADVISORY_LOCK_KEY},
            )
        )
    except BaseException as exc:
        await _dispose_connection(
            connection,
            may_hold_lock=lock_attempted,
            force_invalidate=isinstance(exc, asyncio.CancelledError),
        )
        raise

    if not acquired:
        await connection.close()
        return SchedulerLeadership(connection=None, is_leader=False)

    try:
        backend_pid = await connection.scalar(text("SELECT pg_backend_pid()"))
    except BaseException as exc:
        await _dispose_connection(
            connection,
            may_hold_lock=True,
            force_invalidate=isinstance(exc, asyncio.CancelledError),
        )
        raise

    return SchedulerLeadership(
        connection=connection,
        is_leader=True,
        backend_pid=int(backend_pid) if backend_pid is not None else None,
    )


async def _verify_scheduler_leadership_sql(leadership: SchedulerLeadership) -> bool:
    connection = leadership.connection
    if connection is None:
        return False
    classid, objid = advisory_lock_halves(SCHEDULER_ADVISORY_LOCK_KEY)
    pid = await connection.scalar(text("SELECT pg_backend_pid()"))
    if leadership.backend_pid is not None and int(pid) != leadership.backend_pid:
        return False
    holds_lock = await connection.scalar(
        text(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pg_locks
                WHERE locktype = 'advisory'
                  AND pid = pg_backend_pid()
                  AND granted
                  AND classid = :classid
                  AND objid = :objid
            )
            """
        ),
        {"classid": classid, "objid": objid},
    )
    return bool(holds_lock)


async def verify_scheduler_leadership(leadership: SchedulerLeadership) -> bool:
    """Return whether the pinned connection still owns the scheduler lock."""
    if not leadership.is_leader or leadership.connection is None:
        return False
    try:
        async with leadership.io_lock:
            return await asyncio.wait_for(
                _verify_scheduler_leadership_sql(leadership),
                timeout=LEADERSHIP_CHECK_TIMEOUT_SECONDS,
            )
    except TimeoutError:
        return False
    except Exception:
        log.exception("Scheduler leadership verification failed")
        return False


async def release_scheduler_leadership(leadership: SchedulerLeadership) -> None:
    """Unlock and close the leader connection."""
    if not leadership.is_leader or leadership.connection is None:
        return
    async with leadership.io_lock:
        connection = leadership.connection
        leadership.connection = None
        leadership.is_leader = False
        await _dispose_connection(connection, may_hold_lock=True)


async def run_leadership_monitor(
    leadership: SchedulerLeadership,
    on_lost: Callable[[], Awaitable[None]],
    *,
    check_interval: float = LEADERSHIP_CHECK_INTERVAL_SECONDS,
    check_timeout: float = LEADERSHIP_CHECK_TIMEOUT_SECONDS,
    wait: Callable[[float], Awaitable[None]] | None = None,
) -> None:
    """Poll leadership until verification fails, then invoke ``on_lost`` once."""
    _ = check_timeout
    if wait is None:

        async def _default_wait(seconds: float) -> None:
            await asyncio.sleep(seconds)

        wait = _default_wait

    while True:
        await wait(check_interval)
        still_leader = await verify_scheduler_leadership(leadership)
        if not still_leader:
            await on_lost()
            return


async def _dispose_connection(
    connection: AsyncConnection,
    *,
    may_hold_lock: bool,
    force_invalidate: bool = False,
) -> None:
    """Release or discard a connection that may still hold the scheduler lock."""
    invalidate = force_invalidate

    async def _cleanup() -> None:
        nonlocal invalidate
        if may_hold_lock:
            try:
                released = await connection.scalar(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": SCHEDULER_ADVISORY_LOCK_KEY},
                )
                if released is not True:
                    invalidate = True
                    log.error("Scheduler advisory lock unlock returned false")
            except asyncio.CancelledError:
                invalidate = True
                raise
            except BaseException:
                invalidate = True
                log.exception("Could not release scheduler advisory lock")
        if invalidate:
            try:
                await connection.invalidate()
            except BaseException:
                log.exception("Could not invalidate scheduler leadership connection")
        await connection.close()

    cleanup_task = asyncio.create_task(_cleanup())
    await wait_owned(cleanup_task)
