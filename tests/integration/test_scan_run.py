"""One run owns the scan row, and a stopped run can be replaced."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from miramedia.imports.models import ScanRun
from miramedia.imports.repository import ImportsRepository
from miramedia.imports.schemas import ScanRunState

pytestmark = pytest.mark.integration


async def _age(db, **values: object) -> None:
    row = await db.get_one(ScanRun, "current", populate_existing=True)
    for name, value in values.items():
        setattr(row, name, value)
    await db.commit()


def test_only_a_stopped_scan_can_be_replaced(db, run_async) -> None:
    async def _run() -> None:
        repo = ImportsRepository(db)
        old = datetime.now(UTC) - timedelta(minutes=5)
        first = await repo.reserve_scan_run()
        assert first is not None
        assert await repo.reserve_scan_run() is None

        # A queued run can wait for a worker longer than a running one can be silent.
        await _age(db, started_at=old)
        assert await repo.reserve_scan_run() is None
        assert await repo.touch_scan_run(first)
        assert await repo.reserve_scan_run() is None

        await _age(db, heartbeat_at=old)
        status = await repo.get_scan_run()
        assert status.state is ScanRunState.error
        assert status.last_error
        second = await repo.reserve_scan_run()
        assert second is not None

        assert not await repo.touch_scan_run(first)
        assert not await repo.finish_scan_run(first, items_found=9)
        assert await repo.finish_scan_run(second, items_found=3)
        status = await repo.get_scan_run()
        assert (status.state, status.items_found) == (ScanRunState.done, 3)
        assert not await repo.touch_scan_run(second)

    run_async(_run())


def test_a_running_row_of_an_old_version_does_not_block(db, run_async) -> None:
    async def _run() -> None:
        db.add(ScanRun(id="current", state="running", started_at=datetime.now(UTC)))
        await db.commit()
        token = await ImportsRepository(db).reserve_scan_run()
        assert isinstance(token, uuid.UUID)

    run_async(_run())
