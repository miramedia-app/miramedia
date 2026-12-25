"""First-build guard for the import queue and its rebuild scheduling."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

import miramedia.imports.queue.sync as sync_module
import miramedia.imports.queue_hooks as queue_hooks
from miramedia import startup
from miramedia.events.bus import EventBus
from miramedia.imports.repository import ImportsRepository
from miramedia.imports.schemas import ImportTab, TorrentImportItem
from miramedia.imports.service import ImportsService
from miramedia.torrents.schemas import (
    ImportProgress,
    ImportStatusEntry,
    TorrentId,
    TorrentStatus,
)

pytestmark = pytest.mark.usefixtures("reset_queue_globals")


@pytest.fixture
def reset_queue_globals() -> None:
    old_lock = sync_module._rebuild_lock
    sync_module._rebuild_lock = asyncio.Lock()
    yield
    sync_module._rebuild_lock = old_lock


class _FakeResult:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self._rows = rows

    def all(self) -> list[SimpleNamespace]:
        return self._rows

    def __iter__(self) -> Iterator[SimpleNamespace]:
        return iter(self._rows)


class _FakeQueueDb:
    """Session stand-in: queue row count plus a marker that only commit persists."""

    def __init__(self, *, rows: int = 0, bootstrapped: bool = False) -> None:
        self.rows = rows
        self.bootstrapped = bootstrapped
        self.written_tabs: list[str] = []
        self._stored_rows: list[dict] = []
        self.fail_on_insert = False
        self._marker_pending = False

    @staticmethod
    def _sql(stmt: object) -> str:
        return str(stmt.compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]

    def _tab_from_list_stmt(self, stmt: object) -> str:
        compiled = stmt.compile(dialect=postgresql.dialect())  # type: ignore[attr-defined]
        for value in compiled.params.values():
            if value in ("review", "retry", "done", "all"):
                return str(value)
        msg = f"tab param not found in {compiled.params}"
        raise AssertionError(msg)

    async def scalar(self, stmt: object) -> object:
        sql = self._sql(stmt)
        if "import_queue_ticket_seq" in sql or "import_queue_bootstrap.ticket" in sql:
            return 1
        if "import_queue_bootstrap" in self._sql(stmt):
            return "current" if self.bootstrapped else None
        return self.rows

    def _matching_rows(self, tab: str) -> list[dict]:
        return [row for row in self._stored_rows if row["tab"] == tab]

    def _list_page_result(self, stmt: object) -> _FakeResult:
        tab = self._tab_from_list_stmt(stmt)
        matching = self._matching_rows(tab)
        total = len(matching) if matching else self.rows
        if not matching:
            return _FakeResult(
                [
                    SimpleNamespace(
                        bootstrapped=self.bootstrapped,
                        total=total,
                        payload=None,
                        tab=None,
                        count=None,
                    )
                ]
            )
        return _FakeResult(
            [
                SimpleNamespace(
                    bootstrapped=self.bootstrapped,
                    total=total,
                    payload=row["payload"],
                    tab=None,
                    count=None,
                )
                for row in matching
            ]
        )

    def _count_by_tab_result(self) -> _FakeResult:
        if not self._stored_rows:
            return _FakeResult(
                [
                    SimpleNamespace(
                        bootstrapped=self.bootstrapped,
                        tab=None,
                        count=None,
                    )
                ]
            )
        by_tab: dict[str, int] = {}
        for row in self._stored_rows:
            by_tab[row["tab"]] = by_tab.get(row["tab"], 0) + 1
        return _FakeResult(
            [
                SimpleNamespace(
                    bootstrapped=self.bootstrapped,
                    tab=tab,
                    count=count,
                )
                for tab, count in by_tab.items()
            ]
        )

    async def execute(self, stmt: object, params: object = None) -> _FakeResult:
        sql = self._sql(stmt)
        if "import_queue_bootstrap" in sql and "INSERT" in sql.upper():
            self._marker_pending = True
            return _FakeResult([])
        if sql.startswith("DELETE FROM import_queue_item"):
            self._stored_rows.clear()
            self.written_tabs.clear()
            self.rows = 0
            return _FakeResult([])
        if isinstance(params, list):
            if self.fail_on_insert:
                msg = "insert failed"
                raise RuntimeError(msg)
            self.written_tabs.extend(row["tab"] for row in params)
            self._stored_rows.extend(params)
            self.rows = len(self._matching_rows("review"))
            return _FakeResult([])
        if "bootstrapped" in sql and "countsAS" in sql.replace(" ", ""):
            return self._count_by_tab_result()
        if "bootstrapped" in sql and "matchedAS" in sql.replace(" ", ""):
            return self._list_page_result(stmt)
        if "bootstrapped" in sql:
            return self._list_page_result(stmt)
        return _FakeResult([])

    async def commit(self) -> None:
        if self._marker_pending:
            self.bootstrapped = True
        self._marker_pending = False

    async def rollback(self) -> None:
        self._marker_pending = False

    async def close(self) -> None:
        self._marker_pending = False


class _PooledSession:
    """Independent session over shared fake state that checks out a pooled
    connection on its first statement and returns it when the transaction ends.
    """

    def __init__(self, state: _FakeQueueDb, pool: asyncio.Semaphore) -> None:
        self._state = state
        self._pool = pool
        self._holding = False

    async def _checkout(self) -> None:
        if not self._holding:
            await self._pool.acquire()
            self._holding = True

    def _checkin(self) -> None:
        if self._holding:
            self._pool.release()
            self._holding = False

    async def scalar(self, stmt: object) -> object:
        await self._checkout()
        return await self._state.scalar(stmt)

    async def execute(self, stmt: object, params: object = None) -> _FakeResult:
        await self._checkout()
        return await self._state.execute(stmt, params)

    async def commit(self) -> None:
        await self._state.commit()
        self._checkin()

    async def rollback(self) -> None:
        await self._state.rollback()
        self._checkin()

    async def close(self) -> None:
        await self._state.close()
        self._checkin()


def _review_item() -> TorrentImportItem:
    entry = ImportStatusEntry(
        torrent_id=TorrentId(str(uuid.uuid4())),
        torrent_title="Needs.Review",
        torrent_status=TorrentStatus.finished,
        progress=ImportProgress(total=2, ambiguous=1, imported=1),
        files=[],
    )
    return TorrentImportItem(id=str(entry.torrent_id), entry=entry)


async def _subscribed_bus() -> tuple[EventBus, asyncio.Queue]:
    bus = EventBus()
    _sub_id, events = await bus.subscribe()
    return bus, events


def _published_types(events: asyncio.Queue) -> list[str]:
    out: list[str] = []
    while not events.empty():
        out.append(events.get_nowait().type)
    return out


@pytest.fixture
def reset_queue_hooks_globals() -> None:
    old_debounce = queue_hooks._rebuild_debounce
    old_waiting = queue_hooks._rebuild_waiting
    old_rerun = queue_hooks._rerun_requested
    queue_hooks._rebuild_debounce = None
    queue_hooks._rebuild_waiting = False
    queue_hooks._rerun_requested = False
    yield
    if (
        queue_hooks._rebuild_debounce is not None
        and not queue_hooks._rebuild_debounce.done()
    ):
        queue_hooks._rebuild_debounce.cancel()
    queue_hooks._rebuild_debounce = old_debounce
    queue_hooks._rebuild_waiting = old_waiting
    queue_hooks._rerun_requested = old_rerun


def _make_service(db: object) -> ImportsService:
    repo = MagicMock()
    repo.db = db
    return ImportsService(
        repository=repo,
        torrent_service=MagicMock(),
        show_service=MagicMock(),
        movie_service=MagicMock(),
    )


def test_incremental_rows_do_not_satisfy_first_build() -> None:
    """Purged queue + incremental Done rows: the first request still rebuilds."""

    async def run() -> None:
        db = _FakeQueueDb(rows=2)
        svc = _make_service(db)
        bus, events = await _subscribed_bus()
        with (
            patch.object(
                svc, "_collect_items", AsyncMock(return_value=[_review_item()])
            ),
            patch("miramedia.events.bus._bus", bus),
        ):
            await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)
        assert set(db.written_tabs) == {"review", "all"}
        assert db.bootstrapped
        assert _published_types(events) == ["torrent.refresh"]

    asyncio.run(run())


def test_empty_library_bootstraps_once_on_repeated_lists() -> None:
    async def run() -> None:
        db = _FakeQueueDb()
        svc = _make_service(db)
        collect = AsyncMock(return_value=[])
        with patch.object(svc, "_collect_items", collect):
            await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)
            await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)
        assert db.bootstrapped
        assert collect.await_count == 1

    asyncio.run(run())


def test_failed_first_build_stays_unbootstrapped() -> None:
    async def run() -> None:
        db = _FakeQueueDb(rows=2)
        db.fail_on_insert = True
        svc = _make_service(db)
        bus, events = await _subscribed_bus()
        with (
            patch.object(
                svc, "_collect_items", AsyncMock(return_value=[_review_item()])
            ),
            patch("miramedia.events.bus._bus", bus),
        ):
            with pytest.raises(RuntimeError, match="insert failed"):
                await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)
            assert not db.bootstrapped
            assert _published_types(events) == []

            db.fail_on_insert = False
            await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)
        assert db.bootstrapped
        assert _published_types(events) == ["torrent.refresh"]

    asyncio.run(run())


def test_concurrent_first_requests_build_once() -> None:
    async def run() -> None:
        db = _FakeQueueDb()
        svc = _make_service(db)
        calls = 0

        async def slow_collect() -> list[TorrentImportItem]:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.05)
            return [_review_item()]

        with patch.object(svc, "_collect_items", slow_collect):
            await asyncio.gather(
                svc.list_imports(tab=ImportTab.review, offset=0, limit=50),
                svc.list_imports(tab=ImportTab.review, offset=0, limit=50),
            )
        assert calls == 1
        assert db.bootstrapped

    asyncio.run(run())


def test_first_requests_finish_with_one_pooled_connection() -> None:
    """A request waiting on the rebuild lock must not pin the only connection."""

    async def run() -> None:
        state = _FakeQueueDb()
        pool = asyncio.Semaphore(1)
        svc = _make_service(_PooledSession(state, pool))
        leader_collecting = asyncio.Event()

        async def collect() -> list[TorrentImportItem]:
            leader_collecting.set()
            await asyncio.sleep(0.05)
            return [_review_item()]

        async def follower() -> None:
            await leader_collecting.wait()
            await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)

        with patch.object(svc, "_collect_items", collect):
            await asyncio.wait_for(
                asyncio.gather(
                    svc.list_imports(tab=ImportTab.review, offset=0, limit=50),
                    follower(),
                ),
                timeout=30,
            )
        assert state.bootstrapped
        assert set(state.written_tabs) == {"review", "all"}

    asyncio.run(run())


def test_startup_warmup_publishes_refresh_after_rebuild() -> None:
    db = _FakeQueueDb(rows=2)

    @asynccontextmanager
    async def fake_session() -> AsyncIterator[_FakeQueueDb]:
        yield db

    @asynccontextmanager
    async def fake_domain_service() -> AsyncIterator[MagicMock]:
        yield MagicMock()

    async def run() -> None:
        bus, events = await _subscribed_bus()
        before = set(startup._startup_tasks)
        with (
            patch("miramedia.startup.asyncio.sleep", AsyncMock()),
            patch("miramedia.database.SessionLocalBackground", fake_session),
            patch(
                "miramedia.background_services.bg_torrent_service",
                fake_domain_service,
            ),
            patch("miramedia.background_services.bg_show_service", fake_domain_service),
            patch(
                "miramedia.background_services.bg_movie_service",
                fake_domain_service,
            ),
            patch.object(
                ImportsRepository,
                "reclaim_stale_queued_imports",
                AsyncMock(return_value=0),
            ),
            patch.object(
                ImportsRepository,
                "reclaim_stalled_worker_imports",
                AsyncMock(return_value=0),
            ),
            patch.object(
                ImportsService,
                "_collect_items",
                AsyncMock(return_value=[_review_item()]),
            ),
            patch("miramedia.events.bus._bus", bus),
        ):
            startup.schedule_import_queue_warmup()
            (task,) = set(startup._startup_tasks) - before
            await task
        assert set(db.written_tabs) == {"review", "all"}
        assert db.bootstrapped
        assert _published_types(events) == ["torrent.refresh"]

    asyncio.run(run())


def test_cleared_bootstrap_marker_rebuilds_on_next_list() -> None:
    """Marker deleted after a warm list must rebuild on the next request."""

    async def run() -> None:
        db = _FakeQueueDb()
        item = _review_item()
        svc = _make_service(db)
        collect = AsyncMock(return_value=[item])
        with patch.object(svc, "_collect_items", collect):
            warm = await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)
            assert warm.total == 1
            assert warm.items[0].id == item.id
            assert db.bootstrapped
            db.bootstrapped = False
            db._stored_rows.clear()
            db.rows = 0
            page = await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)
        assert collect.await_count == 2
        assert db.bootstrapped
        assert page.total == 1
        assert page.items[0].id == item.id

    asyncio.run(run())


def test_marker_cleared_after_rebuild_still_serves_rebuilt_rows() -> None:
    """A marker lost between rebuild and reread must not fail the request."""
    real_rebuild = sync_module.rebuild_import_queue

    async def run() -> None:
        db = _FakeQueueDb()
        item = _review_item()
        svc = _make_service(db)

        async def rebuild_then_lose_marker(*args: object, **kwargs: object) -> int:
            built = await real_rebuild(*args, **kwargs)
            db.bootstrapped = False
            return built

        with (
            patch.object(svc, "_collect_items", AsyncMock(return_value=[item])),
            patch.object(sync_module, "rebuild_import_queue", rebuild_then_lose_marker),
        ):
            page = await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)
            counts = await sync_module.count_queue_by_tab_for_request(db, svc)
        assert page.total == 1
        assert page.items[0].id == item.id
        assert counts[ImportTab.review.value] == 1

    asyncio.run(run())


@pytest.mark.usefixtures("reset_queue_hooks_globals")
def test_mid_rebuild_schedule_does_not_cancel() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    first_completed = asyncio.Event()
    completions: list[str] = []

    async def slow_rebuild() -> None:
        started.set()
        await release.wait()
        completions.append("done")
        if len(completions) == 1:
            first_completed.set()

    async def run() -> None:
        with (
            patch.object(queue_hooks, "_rebuild_queue", slow_rebuild),
            patch.object(queue_hooks, "_REBUILD_DEBOUNCE_S", 0.01),
        ):
            queue_hooks.schedule_import_queue_rebuild()
            await started.wait()
            queue_hooks.schedule_import_queue_rebuild()
            release.set()
            await first_completed.wait()
        assert completions == ["done"]

    asyncio.run(run())


@pytest.mark.usefixtures("reset_queue_hooks_globals")
def test_mid_rebuild_schedule_triggers_follow_up_rebuild() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    completions: list[str] = []

    async def slow_rebuild() -> None:
        started.set()
        await release.wait()
        completions.append("done")

    async def run() -> None:
        with (
            patch.object(queue_hooks, "_rebuild_queue", slow_rebuild),
            patch.object(queue_hooks, "_REBUILD_DEBOUNCE_S", 0.01),
        ):
            queue_hooks.schedule_import_queue_rebuild()
            await started.wait()
            queue_hooks.schedule_import_queue_rebuild()
            release.set()
            task = queue_hooks._rebuild_debounce
            assert task is not None
            await task
        assert completions == ["done", "done"]

    asyncio.run(run())


@pytest.mark.usefixtures("reset_queue_hooks_globals")
def test_burst_schedule_during_sleep_coalesces_to_one_rebuild() -> None:
    rebuild_count = 0

    async def counting_rebuild() -> None:
        nonlocal rebuild_count
        rebuild_count += 1

    async def run() -> None:
        with (
            patch.object(queue_hooks, "_rebuild_queue", counting_rebuild),
            patch.object(queue_hooks, "_REBUILD_DEBOUNCE_S", 0.05),
        ):
            queue_hooks.schedule_import_queue_rebuild()
            await asyncio.sleep(0.01)
            queue_hooks.schedule_import_queue_rebuild()
            queue_hooks.schedule_import_queue_rebuild()
            task = queue_hooks._rebuild_debounce
            assert task is not None
            await task
        assert rebuild_count == 1

    asyncio.run(run())


def test_bootstrapped_queue_is_trusted_without_rebuild() -> None:
    async def run() -> None:
        db = _FakeQueueDb(rows=0, bootstrapped=True)
        svc = _make_service(db)
        collect = AsyncMock(return_value=[_review_item()])
        with patch.object(svc, "_collect_items", collect):
            page = await svc.list_imports(tab=ImportTab.review, offset=0, limit=50)
        collect.assert_not_awaited()
        assert db.written_tabs == []
        assert page.total == 0

    asyncio.run(run())
