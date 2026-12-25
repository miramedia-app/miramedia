"""An old read cannot replace a newer import queue row."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from miramedia.imports.models import ImportQueueItem, ImportQueueWrite
from miramedia.imports.queue.refresh import (
    remove_import_queue_reference,
    sync_import_queue_item,
)
from miramedia.imports.queue.sync import rebuild_import_queue
from miramedia.imports.queue.tickets import take_queue_ticket
from miramedia.imports.repository import ImportsRepository
from miramedia.imports.schemas import ScanImportItem, ScanResult
from miramedia.imports.service import ImportsService

pytestmark = pytest.mark.integration


def _scan(directory: str, status: str = "pending") -> ScanImportItem:
    return ScanImportItem(
        id=directory,
        result=ScanResult.model_validate(
            {
                "directory": directory,
                "detected_name": directory,
                "library_name": "movies",
                "status": status,
            }
        ),
    )


def _service(db) -> ImportsService:
    return ImportsService(
        repository=ImportsRepository(db),
        torrent_service=MagicMock(),
        show_service=MagicMock(),
        movie_service=MagicMock(),
    )


async def _tabs(db) -> set[tuple[str, str]]:
    rows = await db.execute(select(ImportQueueItem.ref_id, ImportQueueItem.tab))
    return {(ref_id, tab) for ref_id, tab in rows}


async def _rebuild(db, service, items, during=None) -> int:
    async def collect() -> list[ScanImportItem]:
        if during is not None:
            await during()
        return items

    with patch.object(service, "_collect_items", AsyncMock(side_effect=collect)):
        return await rebuild_import_queue(db, service)


def test_older_write_of_a_reference_is_dropped(db, run_async) -> None:
    async def _run() -> None:
        service = _service(db)
        old, new = await take_queue_ticket(db), await take_queue_ticket(db)
        await sync_import_queue_item(db, service, _scan("/a", "imported"), ticket=new)
        assert await sync_import_queue_item(db, service, _scan("/a"), ticket=old) == 0
        assert await _tabs(db) == {("/a", "done"), ("/a", "all")}

        old, new = await take_queue_ticket(db), await take_queue_ticket(db)
        await remove_import_queue_reference(db, kind="scan", ref_id="/a", ticket=new)
        await sync_import_queue_item(db, service, _scan("/a"), ticket=old)
        assert await _tabs(db) == set()

    run_async(_run())


def test_rebuild_keeps_writes_that_started_after_it(db, run_async) -> None:
    async def _run() -> None:
        service = _service(db)
        await sync_import_queue_item(
            db, service, _scan("/stale"), ticket=await take_queue_ticket(db)
        )
        before_rebuild = await take_queue_ticket(db)

        async def during() -> None:
            ticket = await take_queue_ticket(db)
            await sync_import_queue_item(
                db, service, _scan("/done", "imported"), ticket=ticket
            )
            await remove_import_queue_reference(
                db, kind="scan", ref_id="/gone", ticket=await take_queue_ticket(db)
            )

        await _rebuild(
            db,
            service,
            [_scan("/done"), _scan("/gone"), _scan("/other")],
            during,
        )
        expected = {
            ("/done", "done"),
            ("/done", "all"),
            ("/other", "review"),
            ("/other", "all"),
        }
        assert await _tabs(db) == expected
        await sync_import_queue_item(
            db, service, _scan("/stale"), ticket=before_rebuild
        )
        assert await _tabs(db) == expected

        await _rebuild(db, service, [_scan("/other")])
        assert await _tabs(db) == {("/other", "review"), ("/other", "all")}
        assert (await db.execute(select(ImportQueueWrite))).first() is None

    run_async(_run())


def test_slower_older_rebuild_does_not_replace_a_newer_one(db, run_async) -> None:
    async def _run() -> None:
        service, newer = _service(db), _service(db)
        real_lock = asyncio.Lock

        async def during() -> None:
            with patch("miramedia.imports.queue.sync._rebuild_lock", real_lock()):
                await _rebuild(db, newer, [_scan("/new")])

        assert await _rebuild(db, service, [_scan("/old")], during) == 0
        assert await _tabs(db) == {("/new", "review"), ("/new", "all")}

    run_async(_run())
