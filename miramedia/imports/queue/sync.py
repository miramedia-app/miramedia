"""Maintain the SQL-backed import queue index used by the imports UI."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Select,
    delete,
    exists,
    func,
    literal,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.base import ReadOnlyColumnCollection

from miramedia.database import release_session_before_external_io
from miramedia.imports.models import (
    ImportQueueBootstrap,
    ImportQueueItem,
    ImportQueueWrite,
)
from miramedia.imports.queue.projector import project_queue_rows
from miramedia.imports.queue.search_text import search_needle
from miramedia.imports.queue.tickets import (
    acquire_import_queue_advisory_lock,
    is_newest_rebuild,
    take_queue_ticket,
)
from miramedia.imports.schemas import (
    ImportTab,
    IntegrityImportItem,
    ScanImportItem,
    TorrentImportItem,
)
from miramedia.imports.service import ImportsService

log = logging.getLogger(__name__)

_BOOTSTRAP_ROW_ID = "current"

_rebuild_lock = asyncio.Lock()


def _import_queue_bootstrap_exists() -> ColumnElement[bool]:
    return exists(
        select(literal(1))
        .select_from(ImportQueueBootstrap)
        .where(ImportQueueBootstrap.id == _BOOTSTRAP_ROW_ID)
    )


async def import_queue_is_bootstrapped(db: AsyncSession) -> bool:
    """True once a full rebuild has committed (row count cannot tell)."""
    marker = await db.scalar(
        select(ImportQueueBootstrap.id).where(
            ImportQueueBootstrap.id == _BOOTSTRAP_ROW_ID
        )
    )
    return marker is not None


def _mark_import_queue_bootstrapped(ticket: int) -> Insert:
    stmt = insert(ImportQueueBootstrap).values(
        id=_BOOTSTRAP_ROW_ID, built_at=func.now(), ticket=ticket
    )
    return stmt.on_conflict_do_update(
        index_elements=["id"],
        set_={"built_at": stmt.excluded.built_at, "ticket": stmt.excluded.ticket},
    )


def _publish_import_queue_refresh() -> None:
    # The imports dashboard invalidates its list and counts on this event.
    from miramedia.events.bus import Event, get_event_bus

    get_event_bus().publish(Event(type="torrent.refresh"))


def _dedupe_import_items(
    items: list,
) -> list:
    """``_collect_items`` can surface the same ref twice; one INSERT batch cannot."""
    seen: set[tuple[str, str]] = set()
    out: list = []
    for item in items:
        key = (item.kind, item.id)
        if key in seen:
            log.warning("Skipping duplicate import queue source %s/%s", *key)
            continue
        seen.add(key)
        out.append(item)
    return out


def _queue_rows_for_item(
    service: ImportsService,
    item: TorrentImportItem | ScanImportItem | IntegrityImportItem,
) -> dict[tuple[str, str, str], dict]:
    return project_queue_rows(service, item)


async def rebuild_import_queue(
    db: AsyncSession,
    service: ImportsService,
    *,
    only_if_unbootstrapped: bool = False,
) -> int:
    """Rebuild the entire queue from current torrent + scan state.

    Every committed rebuild also records the bootstrap marker in the same
    transaction and then tells open imports pages to refetch. When
    ``only_if_unbootstrapped`` is True (first-request populate path), a
    post-lock recheck skips redundant work if another worker already rebuilt
    while this one waited. Full rebuilds always repopulate after acquiring the
    lock.

    The caller's open transaction is committed and its connection returned to
    the pool before waiting on the process lock: the lock holder needs fresh
    checkouts to finish, so waiters must not pin pooled connections.
    """
    await release_session_before_external_io(db)
    async with _rebuild_lock:
        if only_if_unbootstrapped:
            await acquire_import_queue_advisory_lock(db)
            if await import_queue_is_bootstrapped(db):
                await db.rollback()
                return 0
            await db.rollback()

        ticket = await take_queue_ticket(db)
        items = _dedupe_import_items(await service._collect_items())

        await acquire_import_queue_advisory_lock(db)
        try:
            if only_if_unbootstrapped and await import_queue_is_bootstrapped(db):
                await db.rollback()
                return 0

            if not await is_newest_rebuild(db, ticket):
                await db.rollback()
                return 0

            # A reference that was written after the collection started keeps
            # its rows.
            await db.execute(
                delete(ImportQueueWrite).where(ImportQueueWrite.ticket <= ticket)
            )
            newer = {
                (kind, ref_id)
                for kind, ref_id in await db.execute(
                    select(ImportQueueWrite.kind, ImportQueueWrite.ref_id)
                )
            }
            await db.execute(
                delete(ImportQueueItem).where(
                    ~exists().where(
                        ImportQueueWrite.kind == ImportQueueItem.kind,
                        ImportQueueWrite.ref_id == ImportQueueItem.ref_id,
                    )
                )
            )
            row_by_key: dict[tuple[str, str, str], dict] = {}
            for item in items:
                if (item.kind, item.id) in newer:
                    continue
                row_by_key.update(_queue_rows_for_item(service, item))
            rows = list(row_by_key.values())
            if rows:
                stmt = insert(ImportQueueItem.__table__)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["kind", "ref_id", "tab"],
                    set_={
                        "bucket_rank": stmt.excluded.bucket_rank,
                        "sort_at": stmt.excluded.sort_at,
                        "payload": stmt.excluded.payload,
                        "search_fields": stmt.excluded.search_fields,
                    },
                )
                await db.execute(stmt, rows)
            await db.execute(_mark_import_queue_bootstrapped(ticket))
            await db.commit()
        except Exception:
            await db.rollback()
            raise
        log.info("Rebuilt import queue with %d rows", len(rows))
        _publish_import_queue_refresh()
        return len(rows)


def _list_queue_statement(
    *,
    tab: ImportTab,
    offset: int,
    limit: int,
    include_integrity: bool,
    needle: str | None,
) -> Select[bool, int, dict | None]:
    """Filtered total + one page from a single CTE (one statement snapshot).

    Shape::

        WITH bootstrap AS (SELECT EXISTS (SELECT 1 FROM import_queue_bootstrap
                                          WHERE id = 'current') AS bootstrapped),
             matched AS (SELECT ... WHERE tab = :tab [AND kind <> 'integrity']
                         [AND EXISTS (SELECT 1 FROM unnest(search_fields)
                                      AS search_field(value)
                                      WHERE strpos(search_field.value, :needle) > 0)])
        SELECT bootstrap.bootstrapped, totals.total, page.payload
        FROM bootstrap, (SELECT count(*) AS total FROM matched) AS totals
        LEFT JOIN LATERAL (SELECT ... FROM matched ORDER BY ... OFFSET LIMIT) AS page
          ON true
        ORDER BY <same four keys on page>

    The empty-page row carries the total with a NULL payload.
    """
    bootstrap = select(_import_queue_bootstrap_exists().label("bootstrapped")).cte(
        "bootstrap"
    )
    item = ImportQueueItem
    # Integrity rows are superuser-only: filtered in SQL so pagination offsets
    # and totals stay consistent per role.
    where = [item.tab == tab.value]
    if not include_integrity:
        where.append(item.kind != "integrity")
    if needle is not None:
        # render_derived emits ``AS search_field(value)`` so ``value`` is the
        # real column name; PostgreSQL otherwise names it after the alias.
        field = (
            func.unnest(item.search_fields)
            .table_valued("value")
            .render_derived(name="search_field")
        )
        where.append(
            exists(
                select(literal(1))
                .select_from(field)
                .where(func.strpos(field.c.value, needle) > 0)
            )
        )
    matched = (
        select(item.payload, item.bucket_rank, item.sort_at, item.kind, item.ref_id)
        .where(*where)
        .cte("matched")
    )
    totals = select(func.count().label("total")).select_from(matched).subquery("totals")
    page = (
        select(
            matched.c.payload,
            matched.c.bucket_rank,
            matched.c.sort_at,
            matched.c.kind,
            matched.c.ref_id,
        )
        .order_by(*_queue_order(matched.c))
        .offset(offset)
        .limit(limit)
        .lateral("page")
    )
    return (
        select(bootstrap.c.bootstrapped, totals.c.total, page.c.payload)
        .select_from(bootstrap.join(totals, true()).outerjoin(page, true()))
        .order_by(*_queue_order(page.c))
    )


def _queue_order(
    columns: ReadOnlyColumnCollection[str, Any],
) -> tuple[ColumnElement, ...]:
    # Deterministic: kind/ref_id break bucket/timestamp ties (row ids are
    # regenerated on every projection, so they cannot).
    return (
        columns.bucket_rank.asc(),
        columns.sort_at.desc(),
        columns.kind.asc(),
        columns.ref_id.asc(),
    )


async def list_queue_page(
    db: AsyncSession,
    *,
    tab: ImportTab,
    offset: int,
    limit: int,
    include_integrity: bool = False,
    q: str | None = None,
) -> tuple[list[dict], int, bool]:
    stmt = _list_queue_statement(
        tab=tab,
        offset=offset,
        limit=limit,
        include_integrity=include_integrity,
        needle=search_needle(q),
    )
    rows = (await db.execute(stmt)).all()
    if not rows:
        return [], 0, False
    bootstrapped = bool(rows[0].bootstrapped)
    total = int(rows[0].total)
    payloads = [row.payload for row in rows if row.payload is not None]
    return payloads, total, bootstrapped


def _count_queue_by_tab_statement(*, include_integrity: bool) -> Select:
    bootstrap = select(_import_queue_bootstrap_exists().label("bootstrapped")).cte(
        "bootstrap"
    )
    counts = select(
        ImportQueueItem.tab.label("tab"), func.count().label("count")
    ).group_by(ImportQueueItem.tab)
    if not include_integrity:
        counts = counts.where(ImportQueueItem.kind != "integrity")
    counts = counts.cte("counts")
    return select(bootstrap.c.bootstrapped, counts.c.tab, counts.c.count).select_from(
        bootstrap.outerjoin(counts, true())
    )


async def count_queue_by_tab(
    db: AsyncSession, *, include_integrity: bool = False
) -> tuple[dict[str, int], bool]:
    rows = (
        await db.execute(
            _count_queue_by_tab_statement(include_integrity=include_integrity)
        )
    ).all()
    if not rows:
        return {}, False
    bootstrapped = bool(rows[0].bootstrapped)
    by_tab = {
        tab: int(count)
        for tab, count in ((row.tab, row.count) for row in rows)
        if tab is not None
    }
    return by_tab, bootstrapped


async def list_queue_page_for_request(
    db: AsyncSession,
    service: ImportsService,
    *,
    tab: ImportTab,
    offset: int,
    limit: int,
    include_integrity: bool = False,
    q: str | None = None,
) -> tuple[list[dict], int]:
    payloads, total, bootstrapped = await list_queue_page(
        db,
        tab=tab,
        offset=offset,
        limit=limit,
        include_integrity=include_integrity,
        q=q,
    )
    if bootstrapped:
        return payloads, total
    await rebuild_import_queue(db, service, only_if_unbootstrapped=True)
    # Serve the rows just rebuilt; a marker cleared again meanwhile is handled
    # by the next request, not turned into an error here.
    payloads, total, _bootstrapped = await list_queue_page(
        db,
        tab=tab,
        offset=offset,
        limit=limit,
        include_integrity=include_integrity,
        q=q,
    )
    return payloads, total


async def count_queue_by_tab_for_request(
    db: AsyncSession,
    service: ImportsService,
    *,
    include_integrity: bool = False,
) -> dict[str, int]:
    by_tab, bootstrapped = await count_queue_by_tab(
        db, include_integrity=include_integrity
    )
    if bootstrapped:
        return by_tab
    await rebuild_import_queue(db, service, only_if_unbootstrapped=True)
    by_tab, _bootstrapped = await count_queue_by_tab(
        db, include_integrity=include_integrity
    )
    return by_tab
