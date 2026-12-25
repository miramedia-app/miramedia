"""Write order of the import queue.

A queue write reads files and download clients, which can take minutes, so it
cannot hold the queue lock during the read. Two writes of one reference can
thus finish in the wrong order. Each write takes a ticket before its first
read. Under the queue lock, a write with an older ticket than the last one is
dropped: the newer write started later, so its data includes all earlier
changes. A change after that starts its own write with a new ticket.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, func, literal, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.advisory_locks import IMPORT_QUEUE_LOCK_KEY
from miramedia.imports.models import (
    ImportQueueBootstrap,
    ImportQueueWrite,
    import_queue_ticket_seq,
)

# Transaction-scoped lock for each write of the queue tables.


async def acquire_import_queue_advisory_lock(db: AsyncSession) -> None:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": IMPORT_QUEUE_LOCK_KEY},
    )


async def take_queue_ticket(db: AsyncSession) -> int:
    """Take the number of a write. Call it before the first read."""
    ticket = await db.scalar(select(import_queue_ticket_seq.next_value()))
    assert ticket is not None  # noqa: S101 — a sequence always has a next value
    return ticket


def _last_rebuild_ticket():  # noqa: ANN202
    return func.coalesce(select(ImportQueueBootstrap.ticket).scalar_subquery(), 0)


async def claim_reference_write(
    db: AsyncSession, *, kind: str, ref_id: str, ticket: int
) -> bool:
    """Record the write under the queue lock. Return false when it is too old."""
    stmt = insert(ImportQueueWrite).from_select(
        ["kind", "ref_id", "ticket"],
        select(literal(kind), literal(ref_id), literal(ticket, BigInteger)).where(
            literal(ticket, BigInteger) > _last_rebuild_ticket()
        ),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["kind", "ref_id"],
        set_={"ticket": stmt.excluded.ticket},
        where=ImportQueueWrite.ticket < stmt.excluded.ticket,
    ).returning(ImportQueueWrite.ticket)
    return (await db.execute(stmt)).first() is not None


async def is_newest_rebuild(db: AsyncSession, ticket: int) -> bool:
    return bool(
        await db.scalar(select(literal(ticket, BigInteger) > _last_rebuild_ticket()))
    )
