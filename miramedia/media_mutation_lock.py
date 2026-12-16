"""Cross-process locks for mutations of one logical media title."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text

from miramedia import database

log = logging.getLogger(__name__)


def media_lock_key(kind: str, media_id: UUID) -> int:
    """Return a stable signed PostgreSQL bigint lock key for a media title."""
    digest = hashlib.blake2b(f"{kind}:{media_id}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, byteorder="big", signed=True)


@asynccontextmanager
async def media_mutation_lock(
    kind: str, media_id: UUID, *, wait: bool = False
) -> AsyncGenerator[bool]:
    """Hold a session advisory lock on a dedicated autocommit connection."""
    connection = await database.get_engine().connect()
    acquired = False
    invalidate = False
    lock_requested = False
    try:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        key = media_lock_key(kind, media_id)
        lock_requested = True
        try:
            if wait:
                await connection.scalar(
                    text("SELECT pg_advisory_lock(:key)"), {"key": key}
                )
                acquired = True
            else:
                acquired = bool(
                    await connection.scalar(
                        text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
                    )
                )
        except BaseException:
            # The server may have granted a lock before the connection failed.
            invalidate = lock_requested
            raise
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    released = await connection.scalar(
                        text("SELECT pg_advisory_unlock(:key)"), {"key": key}
                    )
                    if released is not True:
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
