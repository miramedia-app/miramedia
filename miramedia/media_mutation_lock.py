"""Cross-process locks for mutations of one logical media title."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine, Iterable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from miramedia import database
from miramedia.disk_scan_cache import invalidate_disk_scan_cache
from miramedia.exceptions import ConflictError
from miramedia.owned_tasks import wait_owned

log = logging.getLogger(__name__)

MEDIA_LOCK_WAIT_SECONDS = 5.0
FOLDER_IMPORT_LOCK_WAIT_SECONDS = 600.0

# Each mutation holds a lock connection and needs one more from the same pool.
# An import can copy for minutes, so it must not use the slots of the requests.
_mutation_slots = asyncio.Semaphore(4)
_import_slots = asyncio.Semaphore(4)

type MediaTarget = tuple[str, UUID]

# FOREACH visits an array in storage order. A plain SELECT promises no order.
_LOCK_ALL_SQL = """DO $$
DECLARE
    lock_key bigint;
BEGIN
    FOREACH lock_key IN ARRAY CAST('{%s}' AS bigint[]) LOOP
        PERFORM pg_advisory_lock(lock_key);
    END LOOP;
END
$$"""


def media_lock_key(kind: str, media_id: UUID) -> int:
    """Return a stable signed PostgreSQL bigint lock key for a media title."""
    digest = hashlib.blake2b(f"{kind}:{media_id}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, byteorder="big", signed=True)


async def lock_title_for_add(db: AsyncSession, kind: str, imdb_id: str) -> None:
    """Let one transaction at a time look for a title and add it."""
    digest = hashlib.blake2b(f"add:{kind}:{imdb_id}".encode(), digest_size=8).digest()
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": int.from_bytes(digest, byteorder="big", signed=True)},
    )


@asynccontextmanager
async def _lock_session(
    acquire: Callable[[AsyncConnection], Awaitable[bool]],
    release: Callable[[AsyncConnection], Awaitable[bool]],
) -> AsyncGenerator[bool]:
    """Hold session advisory locks on a dedicated autocommit connection."""
    connection = await database.get_engine().connect()
    acquired = False
    invalidate = False
    try:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        try:
            acquired = await acquire(connection)
        except BaseException:
            # The server may have granted a lock before the connection failed.
            invalidate = True
            raise
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    if not await release(connection):
                        invalidate = True
                        log.error("Media advisory lock unlock returned false")
                except asyncio.CancelledError:
                    invalidate = True
                    raise
                except Exception:
                    invalidate = True
                    log.exception("Could not release media advisory lock")
    finally:
        if invalidate:
            try:
                await connection.invalidate()
            except BaseException:
                log.exception("Could not invalidate media lock connection")
        await connection.close()


@asynccontextmanager
async def advisory_lock(key: int, *, wait: bool = False) -> AsyncGenerator[bool]:
    """Hold one lock that all processes share. Yield whether it was acquired."""
    params = {"key": key}

    async def acquire(connection: AsyncConnection) -> bool:
        if wait:
            await connection.scalar(text("SELECT pg_advisory_lock(:key)"), params)
            return True
        return bool(
            await connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), params)
        )

    async def release(connection: AsyncConnection) -> bool:
        released = await connection.scalar(
            text("SELECT pg_advisory_unlock(:key)"), params
        )
        return released is True

    async with _lock_session(acquire, release) as acquired:
        yield acquired


@asynccontextmanager
async def media_mutation_lock(
    kind: str, media_id: UUID, *, wait: bool = False
) -> AsyncGenerator[bool]:
    """Hold the lock of one title. Yield whether it was acquired."""
    async with advisory_lock(media_lock_key(kind, media_id), wait=wait) as acquired:
        yield acquired


@asynccontextmanager
async def media_mutation_locks(targets: Iterable[MediaTarget]) -> AsyncGenerator[None]:
    """Wait for and hold the locks of many titles on one connection."""
    # One order for every caller, so that two callers cannot deadlock.
    keys = sorted({media_lock_key(kind, media_id) for kind, media_id in targets})

    async def acquire(connection: AsyncConnection) -> bool:
        if keys:
            # DO accepts no parameters. The keys are integers from our own hash.
            await connection.exec_driver_sql(_LOCK_ALL_SQL % ",".join(map(str, keys)))
        return True

    async def release(connection: AsyncConnection) -> bool:
        await connection.scalar(text("SELECT pg_advisory_unlock_all()"))
        return True

    async with _lock_session(acquire, release):
        yield


async def mutate_media_files[T](
    db: AsyncSession,
    kind: str,
    media_ids: Iterable[UUID],
    mutate: Callable[[], Coroutine[Any, Any, T]],
) -> T:
    """Run ``mutate`` and commit ``db`` while the request holds the title locks.

    ``mutate`` must read its rows again, because the previous lock holder can
    have moved or deleted them. Raise ``ConflictError`` when the locks stay busy.
    """

    async def mutate_and_commit() -> T:
        result = await mutate()
        await db.commit()
        invalidate_disk_scan_cache()
        return result

    return await _run_locked(
        db,
        [(kind, media_id) for media_id in media_ids],
        mutate_and_commit,
        slots=_mutation_slots,
        wait_seconds=MEDIA_LOCK_WAIT_SECONDS,
    )


async def import_media_files[T](
    db: AsyncSession,
    targets: Iterable[MediaTarget],
    run: Callable[[], Coroutine[Any, Any, T]],
    *,
    wait_seconds: float = MEDIA_LOCK_WAIT_SECONDS,
) -> T:
    """Run the import ``run`` while it holds the locks of its titles.

    ``run`` commits its own steps and must read its rows again. Raise
    ``ConflictError`` when the locks stay busy.
    """
    return await _run_locked(
        db, targets, run, slots=_import_slots, wait_seconds=wait_seconds
    )


async def _run_locked[T](
    db: AsyncSession,
    targets: Iterable[MediaTarget],
    run: Callable[[], Coroutine[Any, Any, T]],
    *,
    slots: asyncio.Semaphore,
    wait_seconds: float,
) -> T:
    await database.release_session_before_external_io(db)
    try:
        # PostgreSQL applies lock_timeout to each lock. This limits the total wait.
        async with (
            asyncio.timeout(wait_seconds) as deadline,
            slots,
            media_mutation_locks(targets),
        ):
            deadline.reschedule(None)
            # File threads outlive a cancelled request, so the locks must too.
            return await wait_owned(asyncio.create_task(run()))
    except TimeoutError:
        if not deadline.expired():
            raise
        msg = (
            "These files are in use, or too many file operations are running. "
            "Try again when they are complete."
        )
        raise ConflictError(msg) from None
