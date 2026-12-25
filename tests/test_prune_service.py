from __future__ import annotations

import asyncio
import threading
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from miramedia.prune.config import PruneConfig
from miramedia.prune.eligibility import PruneCandidate, PrunePlan
from miramedia.prune.service import PruneService


def _candidate() -> PruneCandidate:
    return PruneCandidate(
        "movie",
        uuid.uuid4(),
        None,
        "Movie",
        "Default",
        "/media",
        100,
        datetime.now(UTC),
        None,
        (uuid.uuid4(),),
    )


def test_unknown_volume_probe_is_not_reported_as_empty_space(monkeypatch) -> None:
    from miramedia.prune.repository import PruneRepository

    async def fake_load(_self, **_kwargs):
        return [_candidate()]

    session, _row = _prune_db_session()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    monkeypatch.setattr(PruneRepository, "load_candidates", fake_load)
    monkeypatch.setattr(
        "miramedia.prune.service.probe_volume",
        lambda *_args: SimpleNamespace(total_bytes=None, free_bytes=None),
    )

    _plan, _candidates, free = asyncio.run(
        PruneService(SimpleNamespace(prune=PruneConfig())).preview()
    )

    assert free == {}


def test_preview_volume_probe_runs_off_event_loop(monkeypatch) -> None:
    from miramedia.prune.repository import PruneRepository

    item = _candidate()
    probe_entered = threading.Event()
    probe_release = threading.Event()
    probe_thread_id: dict[str, int] = {}

    def fake_probe(_library: str, _volume_path: str):
        probe_thread_id["id"] = threading.get_ident()
        loop_thread = probe_thread_id.get("loop")
        assert loop_thread is not None
        assert probe_thread_id["id"] != loop_thread
        probe_entered.set()
        assert probe_release.wait(timeout=5.0)
        return SimpleNamespace(total_bytes=100 * 1024**3, free_bytes=50 * 1024**3)

    monkeypatch.setattr("miramedia.prune.service.probe_volume", fake_probe)

    class DB:
        pass

    @asynccontextmanager
    async def session():
        yield DB()

    async def fake_load(_self, **_kwargs):
        return [item]

    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    monkeypatch.setattr(PruneRepository, "load_candidates", fake_load)

    cfg = PruneConfig(
        enabled=True,
        apply=False,
        watched_days=30,
        space_enabled=True,
        expiry_enabled=False,
        min_free_gb=5,
        target_free_gb=10,
    )
    service = PruneService(SimpleNamespace(prune=cfg))
    loop_progress = threading.Event()

    async def run() -> None:
        probe_thread_id["loop"] = threading.get_ident()
        preview_task = asyncio.create_task(service.preview())
        try:
            assert await asyncio.to_thread(probe_entered.wait, timeout=5.0)

            async def progress() -> None:
                loop_progress.set()

            progress_task = asyncio.create_task(progress())
            await asyncio.sleep(0)
            assert loop_progress.is_set()
            await progress_task

            probe_release.set()
            _plan, candidates, free = await preview_task
            assert candidates == [item]
            assert free[item.volume_path] == 50 * 1024**3
        finally:
            probe_release.set()

    asyncio.run(run())


_GIB = 1024**3


@pytest.mark.parametrize(
    ("second_device", "second_total", "second_free", "expected"),
    [
        pytest.param(1, 100 * _GIB, 5 * _GIB + 4096, 1, id="same-device"),
        pytest.param(2, 100 * _GIB, 5 * _GIB, 1, id="subvolumes-of-one-volume"),
        pytest.param(2, 200 * _GIB, 5 * _GIB, 2, id="different-size"),
        pytest.param(2, 100 * _GIB, 6 * _GIB, 2, id="different-free-space"),
    ],
)
def test_library_folders_on_one_disk_share_one_free_space_target(
    monkeypatch,
    tmp_path: Path,
    second_device: int,
    second_total: int,
    second_free: int,
    expected: int,
) -> None:
    from miramedia.prune.repository import PruneRepository

    # The first folder is device 1 with 100 GiB in total and 5 GiB free.
    movies, shows = str(tmp_path / "movies"), str(tmp_path / "shows")
    devices = {movies: 1, shows: second_device}
    volumes = {
        movies: SimpleNamespace(total_bytes=100 * _GIB, free_bytes=5 * _GIB),
        shows: SimpleNamespace(total_bytes=second_total, free_bytes=second_free),
    }
    items = [
        replace(
            _candidate(),
            volume_path=folder,
            size_bytes=5 * _GIB,
            reclaimable_bytes=5 * _GIB,
            imported_at=datetime.now(UTC) - timedelta(days=90),
        )
        for folder in (movies, movies, shows, shows)
    ]

    async def fake_load(_self, **_kwargs):
        return items

    real_stat = Path.stat

    def fake_stat(self: Path, **kwargs):
        device = devices.get(str(self))
        if device is None:
            return real_stat(self, **kwargs)
        return SimpleNamespace(st_dev=device)

    session, _row = _prune_db_session()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    monkeypatch.setattr(PruneRepository, "load_candidates", fake_load)
    monkeypatch.setattr(Path, "stat", fake_stat)
    monkeypatch.setattr(
        "miramedia.prune.service.probe_volume", lambda _label, path: volumes[path]
    )
    cfg = PruneConfig(
        added_days=30,
        space_enabled=True,
        min_free_gb=8,
        target_free_gb=10,
    )
    plan, _candidates, free = asyncio.run(
        PruneService(SimpleNamespace(prune=cfg)).preview()
    )

    assert len(plan.eligible) == 4
    assert len(plan.selected) == expected
    assert free == {movies: 5 * _GIB, shows: second_free}


def test_disabled_prune_creates_no_run(monkeypatch) -> None:
    called = False

    async def fake_session():
        nonlocal called
        called = True

    monkeypatch.setattr("miramedia.database.SessionLocalBackground", fake_session)
    asyncio.run(
        PruneService(SimpleNamespace(prune=PruneConfig())).run_once(trigger="manual")
    )
    assert not called


def test_dry_run_never_calls_delete_backend(monkeypatch) -> None:
    item = _candidate()
    row = None

    class DB:
        def add(self, value):
            nonlocal row
            row = value

        async def commit(self):
            pass

        async def refresh(self, _value):
            pass

        async def execute(self, _statement):
            pass

        async def get(self, _model, _id):
            return row

    @asynccontextmanager
    async def session():
        yield DB()

    backend = AsyncMock()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    monkeypatch.setattr(
        PruneService,
        "preview",
        AsyncMock(
            return_value=(
                PrunePlan((item,), (item,), {item.media_id: "watched 40d ago"}),
                [item],
                {},
            )
        ),
    )
    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends",
        lambda _cfg: [SimpleNamespace(apply=backend)],
    )
    cfg = PruneConfig(
        enabled=True, apply=False, watched_days=30, expiry_enabled=True, notify=False
    )
    asyncio.run(PruneService(SimpleNamespace(prune=cfg)).run_once(trigger="manual"))
    backend.assert_not_awaited()
    assert row.dry_run is True
    assert row.selected_count == 1
    assert row.deleted_count == 0


def test_apply_continues_after_one_title_failure(monkeypatch) -> None:
    first, second = _candidate(), _candidate()
    row = None

    class DB:
        def add(self, value):
            nonlocal row
            row = value

        async def commit(self):
            pass

        async def refresh(self, _value):
            pass

        async def execute(self, _statement):
            pass

        async def get(self, _model, _id):
            return row

    @asynccontextmanager
    async def session():
        yield DB()

    calls = []

    class Backend:
        async def apply(self, item):
            calls.append(item)
            if item is first:
                msg = "disk failure"
                raise OSError(msg)

    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    monkeypatch.setattr(
        PruneService,
        "preview",
        AsyncMock(
            return_value=(
                PrunePlan((first, second), (first, second), {}),
                [first, second],
                {},
            )
        ),
    )
    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends", lambda _cfg: [Backend()]
    )

    @asynccontextmanager
    async def acquired_lock(*_args, **_kwargs):
        yield True

    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", acquired_lock)
    cfg = PruneConfig(
        enabled=True, apply=True, watched_days=30, expiry_enabled=True, notify=False
    )
    asyncio.run(PruneService(SimpleNamespace(prune=cfg)).run_once(trigger="manual"))
    assert calls == [first, second]
    assert row.deleted_count == 1
    assert "failed" in row.error
    assert "disk failure" in row.error


def test_native_backend_is_only_configured_backend() -> None:
    from miramedia.config import MiraMediaConfig
    from miramedia.prune.backends.native import NativePruneBackend
    from miramedia.prune.manager import iter_backends

    backends = iter_backends(MiraMediaConfig.load_isolated())
    assert len(backends) == 1
    assert isinstance(backends[0], NativePruneBackend)


def test_apply_skips_busy_title_without_counting_it_deleted(monkeypatch) -> None:
    item = _candidate()
    row = None

    class DB:
        def add(self, value):
            nonlocal row
            row = value

        async def commit(self):
            pass

        async def refresh(self, _value):
            pass

        async def execute(self, _statement):
            pass

        async def get(self, _model, _id):
            return row

    @asynccontextmanager
    async def session():
        yield DB()

    backend = AsyncMock()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    monkeypatch.setattr(
        PruneService,
        "preview",
        AsyncMock(return_value=(PrunePlan((item,), (item,), {}), [item], {})),
    )
    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends",
        lambda _cfg: [SimpleNamespace(apply=backend)],
    )

    @asynccontextmanager
    async def busy_lock(*_args, **_kwargs):
        yield False

    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", busy_lock)
    cfg = PruneConfig(
        enabled=True, apply=True, watched_days=30, expiry_enabled=True, notify=False
    )
    asyncio.run(PruneService(SimpleNamespace(prune=cfg)).run_once(trigger="manual"))
    backend.assert_not_awaited()
    assert row.deleted_count == 0
    assert row.freed_bytes == 0


def _prune_db_session():
    row = None

    class DB:
        def add(self, value):
            nonlocal row
            row = value

        async def commit(self):
            pass

        async def refresh(self, _value):
            pass

        async def execute(self, _statement):
            pass

        async def get(self, _model, _id):
            return row

    @asynccontextmanager
    async def session():
        yield DB()

    return session, lambda: row


def _apply_cfg() -> PruneConfig:
    return PruneConfig(
        enabled=True, apply=True, watched_days=30, expiry_enabled=True, notify=False
    )


def _install_preview(monkeypatch, *items: PruneCandidate) -> None:
    monkeypatch.setattr(
        PruneService,
        "preview",
        AsyncMock(
            return_value=(
                PrunePlan(tuple(items), tuple(items), {}),
                list(items),
                {},
            )
        ),
    )


def _exclusive_title_lock():
    holders = 0
    held = threading.Event()

    @asynccontextmanager
    async def title_lock(*_args, **_kwargs):
        nonlocal holders
        if holders:
            yield False
            return
        holders += 1
        held.set()
        try:
            yield True
        finally:
            holders -= 1

    return title_lock, held, lambda: holders > 0


class _BlockingDeleteBackend:
    def __init__(
        self,
        *,
        thread_started: threading.Event,
        thread_release: threading.Event,
        metadata_done: threading.Event,
        session_open: threading.Event | None = None,
        lock_held,
        fail_after_release: BaseException | None = None,
    ) -> None:
        self._thread_started = thread_started
        self._thread_release = thread_release
        self._metadata_done = metadata_done
        self._session_open = session_open
        self._lock_held = lock_held
        self._fail_after_release = fail_after_release

    async def apply(self, _candidate: PruneCandidate) -> None:
        if self._session_open is not None:
            self._session_open.set()
        try:

            def blocked_delete() -> None:
                assert self._lock_held()
                self._thread_started.set()
                assert self._thread_release.wait(timeout=5.0)

            await asyncio.to_thread(blocked_delete)
            if self._fail_after_release is not None:
                raise self._fail_after_release
            self._metadata_done.set()
        finally:
            if self._session_open is not None:
                self._session_open.clear()


def _episode_candidate() -> PruneCandidate:
    return PruneCandidate(
        "episode",
        uuid.uuid4(),
        uuid.uuid4(),
        "Show",
        "Default",
        "/media",
        100,
        datetime.now(UTC),
        None,
        (uuid.uuid4(),),
    )


def test_cancel_during_blocked_movie_delete_holds_lock_and_sessions(
    monkeypatch,
) -> None:
    item = replace(_candidate(), reclaimable_bytes=70)
    session, get_row = _prune_db_session()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    _install_preview(monkeypatch, item)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    thread_started = threading.Event()
    thread_release = threading.Event()
    metadata_done = threading.Event()
    session_open = threading.Event()
    backend = _BlockingDeleteBackend(
        thread_started=thread_started,
        thread_release=thread_release,
        metadata_done=metadata_done,
        session_open=session_open,
        lock_held=lock_held,
    )
    monkeypatch.setattr("miramedia.prune.service.iter_backends", lambda _cfg: [backend])
    compete_ok = threading.Event()

    async def try_acquire_while_blocked() -> None:
        async with title_lock(item.kind, item.media_id) as acquired:
            if acquired:
                compete_ok.set()

    async def run() -> None:
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_apply_cfg())).run_once(trigger="manual")
        )
        try:
            assert await asyncio.to_thread(thread_started.wait, timeout=5.0)
            assert lock_held()
            assert session_open.is_set()
            prune_task.cancel()
            await asyncio.sleep(0)
            assert lock_held()
            assert not compete_ok.is_set()
            compete = asyncio.create_task(try_acquire_while_blocked())
            await asyncio.sleep(0)
            assert not compete_ok.is_set()
            await compete
            thread_release.set()
            with pytest.raises(asyncio.CancelledError):
                await prune_task
        finally:
            thread_release.set()

    asyncio.run(run())
    assert metadata_done.is_set()
    assert not lock_held()
    row = get_row()
    assert row is not None
    assert row.deleted_count == 1
    assert row.freed_bytes == item.reclaimable_bytes
    assert row.selected_count == 1
    assert [entry["media_id"] for entry in row.items] == [str(item.media_id)]
    assert row.error == "cancelled"
    assert row.finished_at is not None


def test_cancel_during_blocked_episode_delete_holds_lock(monkeypatch) -> None:
    item = _episode_candidate()
    session, get_row = _prune_db_session()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    _install_preview(monkeypatch, item)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    thread_started = threading.Event()
    thread_release = threading.Event()
    metadata_done = threading.Event()
    backend = _BlockingDeleteBackend(
        thread_started=thread_started,
        thread_release=thread_release,
        metadata_done=metadata_done,
        lock_held=lock_held,
    )
    monkeypatch.setattr("miramedia.prune.service.iter_backends", lambda _cfg: [backend])

    async def run() -> None:
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_apply_cfg())).run_once(trigger="manual")
        )
        try:
            assert await asyncio.to_thread(thread_started.wait, timeout=5.0)
            prune_task.cancel()
            await asyncio.sleep(0)
            assert lock_held()
            thread_release.set()
            with pytest.raises(asyncio.CancelledError):
                await prune_task
        finally:
            thread_release.set()

    asyncio.run(run())
    assert metadata_done.is_set()
    assert not lock_held()
    row = get_row()
    assert row.deleted_count == 1
    assert row.error == "cancelled"
    assert row.finished_at is not None


def test_cancel_during_delete_repeated_cancellation_holds_lock(
    monkeypatch,
) -> None:
    item = _candidate()
    session, _get_row = _prune_db_session()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    _install_preview(monkeypatch, item)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    thread_started = threading.Event()
    thread_release = threading.Event()
    metadata_done = threading.Event()
    backend = _BlockingDeleteBackend(
        thread_started=thread_started,
        thread_release=thread_release,
        metadata_done=metadata_done,
        lock_held=lock_held,
    )
    monkeypatch.setattr("miramedia.prune.service.iter_backends", lambda _cfg: [backend])

    async def run() -> None:
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_apply_cfg())).run_once(trigger="manual")
        )
        try:
            assert await asyncio.to_thread(thread_started.wait, timeout=5.0)
            prune_task.cancel()
            await asyncio.sleep(0)
            prune_task.cancel()
            await asyncio.sleep(0)
            assert lock_held()
            assert not prune_task.done()
            thread_release.set()
            with pytest.raises(asyncio.CancelledError):
                await prune_task
        finally:
            thread_release.set()

    asyncio.run(run())
    assert metadata_done.is_set()


def test_cancel_then_disk_failure_propagates_cancellation_with_cause(
    monkeypatch,
) -> None:
    item = _candidate()
    session, get_row = _prune_db_session()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    _install_preview(monkeypatch, item)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    thread_started = threading.Event()
    thread_release = threading.Event()
    metadata_done = threading.Event()
    disk_error = OSError("disk failed")
    backend = _BlockingDeleteBackend(
        thread_started=thread_started,
        thread_release=thread_release,
        metadata_done=metadata_done,
        lock_held=lock_held,
        fail_after_release=disk_error,
    )
    monkeypatch.setattr("miramedia.prune.service.iter_backends", lambda _cfg: [backend])

    async def run() -> None:
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_apply_cfg())).run_once(trigger="manual")
        )
        try:
            assert await asyncio.to_thread(thread_started.wait, timeout=5.0)
            prune_task.cancel()
            await asyncio.sleep(0)
            assert lock_held()
            thread_release.set()
            with pytest.raises(asyncio.CancelledError) as exc_info:
                await prune_task
            assert isinstance(exc_info.value.__cause__, OSError)
        finally:
            thread_release.set()

    asyncio.run(run())
    assert not metadata_done.is_set()
    assert not lock_held()
    row = get_row()
    assert row.deleted_count == 0
    assert row.freed_bytes == 0
    assert row.selected_count == 1
    assert row.error == "cancelled"
    assert row.finished_at is not None


def test_cancel_during_backend_session_teardown_holds_lock(monkeypatch) -> None:
    item = _candidate()
    session, _get_row = _prune_db_session()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    _install_preview(monkeypatch, item)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    thread_started = threading.Event()
    thread_release = threading.Event()
    teardown_started = threading.Event()
    teardown_release = threading.Event()

    class TeardownBackend:
        async def apply(self, _candidate: PruneCandidate) -> None:
            def blocked_delete() -> None:
                assert lock_held()
                thread_started.set()
                assert thread_release.wait(timeout=5.0)

            await asyncio.to_thread(blocked_delete)
            teardown_started.set()
            assert lock_held()
            assert await asyncio.to_thread(teardown_release.wait, timeout=5.0)

    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends",
        lambda _cfg: [TeardownBackend()],
    )

    async def run() -> None:
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_apply_cfg())).run_once(trigger="manual")
        )
        try:
            assert await asyncio.to_thread(thread_started.wait, timeout=5.0)
            thread_release.set()
            assert await asyncio.to_thread(teardown_started.wait, timeout=5.0)
            prune_task.cancel()
            await asyncio.sleep(0)
            assert lock_held()
            teardown_release.set()
            with pytest.raises(asyncio.CancelledError):
                await prune_task
        finally:
            thread_release.set()
            teardown_release.set()

    asyncio.run(run())


def test_cancelled_child_backend_task_is_terminal(monkeypatch) -> None:
    item = _candidate()
    session, get_row = _prune_db_session()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    _install_preview(monkeypatch, item)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    entered = threading.Event()
    release = threading.Event()

    class SelfCancellingBackend:
        async def apply(self, _candidate: PruneCandidate) -> None:
            async def work() -> None:
                entered.set()
                await asyncio.to_thread(release.wait, timeout=5.0)

            task = asyncio.create_task(work())
            await asyncio.sleep(0)
            task.cancel()
            await task

    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends",
        lambda _cfg: [SelfCancellingBackend()],
    )

    async def run() -> None:
        try:
            prune_task = asyncio.create_task(
                PruneService(SimpleNamespace(prune=_apply_cfg())).run_once(
                    trigger="manual"
                )
            )
            assert await asyncio.to_thread(entered.wait, timeout=5.0)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await prune_task
        finally:
            release.set()

    asyncio.run(run())
    assert not lock_held()
    row = get_row()
    assert row.deleted_count == 0
    assert row.error == "cancelled"
    assert row.finished_at is not None


def test_pending_cancel_skips_second_backend_and_title(monkeypatch) -> None:
    first, second = _candidate(), _candidate()
    session, get_row = _prune_db_session()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session)
    _install_preview(monkeypatch, first, second)
    title_lock, _held, _lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    thread_started = threading.Event()
    thread_release = threading.Event()
    second_backend = AsyncMock()
    second_backend.apply = AsyncMock()

    class FirstBackend:
        async def apply(self, _candidate: PruneCandidate) -> None:
            def blocked_delete() -> None:
                thread_started.set()
                assert thread_release.wait(timeout=5.0)

            await asyncio.to_thread(blocked_delete)

    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends",
        lambda _cfg: [FirstBackend(), second_backend],
    )

    async def run() -> None:
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_apply_cfg())).run_once(trigger="manual")
        )
        try:
            assert await asyncio.to_thread(thread_started.wait, timeout=5.0)
            prune_task.cancel()
            await asyncio.sleep(0)
            thread_release.set()
            with pytest.raises(asyncio.CancelledError):
                await prune_task
        finally:
            thread_release.set()

    asyncio.run(run())
    second_backend.apply.assert_not_awaited()
    row = get_row()
    assert row.deleted_count in (0, None)


class _TrackedSessions:
    """Fake session factory that records open sessions and the final history commit."""

    def __init__(self, *, final_commit=None) -> None:
        self.row = None
        self.open = 0
        self.final_committed = False
        self._final_commit = final_commit

    @asynccontextmanager
    async def __call__(self):
        tracked = self

        class DB:
            def add(self, value):
                tracked.row = value

            async def commit(self):
                if tracked.row is not None and tracked.row.finished_at is not None:
                    if tracked._final_commit is not None:
                        await tracked._final_commit()
                    tracked.final_committed = True

            async def refresh(self, _value):
                pass

            async def execute(self, _statement):
                pass

            async def get(self, _model, _id):
                return tracked.row

        self.open += 1
        try:
            yield DB()
        finally:
            self.open -= 1


def _record_notifications(monkeypatch, on_send=None) -> list[str]:
    messages: list[str] = []

    class Notifier:
        async def send_notification_to_all_providers(self, **kwargs):
            if on_send is not None:
                on_send()
            messages.append(kwargs["message"])

    @asynccontextmanager
    async def movie_service():
        yield SimpleNamespace(
            notification_service=Notifier(),
            movie_repository=SimpleNamespace(db=None),
        )

    monkeypatch.setattr("miramedia.background_services.bg_movie_service", movie_service)
    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io", AsyncMock()
    )
    return messages


def _notify_cfg() -> PruneConfig:
    return _apply_cfg().model_copy(update={"notify": True})


def _assert_only_current_task() -> None:
    assert asyncio.all_tasks() == {asyncio.current_task()}


def test_completed_apply_records_history_before_notification(monkeypatch) -> None:
    item = replace(_candidate(), reclaimable_bytes=70)
    sessions = _TrackedSessions()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", sessions)
    _install_preview(monkeypatch, item)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends",
        lambda _cfg: [SimpleNamespace(apply=AsyncMock())],
    )
    committed_before_notify: list[bool] = []
    messages = _record_notifications(
        monkeypatch,
        on_send=lambda: committed_before_notify.append(sessions.final_committed),
    )

    asyncio.run(
        PruneService(SimpleNamespace(prune=_notify_cfg())).run_once(trigger="manual")
    )

    assert committed_before_notify == [True]
    assert messages == ["Prune deleted 1 title(s), freeing 70 bytes."]
    assert sessions.row.deleted_count == 1
    assert sessions.row.error is None
    assert sessions.open == 0
    assert not lock_held()


def test_cancel_before_second_title_keeps_first_and_never_starts_second(
    monkeypatch,
) -> None:
    first = replace(_candidate(), reclaimable_bytes=70)
    second = replace(_candidate(), reclaimable_bytes=30)
    sessions = _TrackedSessions()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", sessions)
    _install_preview(monkeypatch, first, second)
    title_lock, _held, lock_held = _exclusive_title_lock()
    messages = _record_notifications(monkeypatch)
    calls: list[PruneCandidate] = []

    class RecordingBackend:
        async def apply(self, candidate: PruneCandidate) -> None:
            calls.append(candidate)

    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends", lambda _cfg: [RecordingBackend()]
    )

    async def run() -> None:
        second_waiting = asyncio.Event()
        never = asyncio.Event()

        @asynccontextmanager
        async def gated_lock(kind, media_id, **_kwargs):
            if media_id == second.media_id:
                second_waiting.set()
                await never.wait()
            async with title_lock(kind, media_id) as acquired:
                yield acquired

        monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", gated_lock)
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_notify_cfg())).run_once(
                trigger="manual"
            )
        )
        await asyncio.wait_for(second_waiting.wait(), timeout=5.0)
        prune_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await prune_task
        _assert_only_current_task()

    asyncio.run(run())
    assert calls == [first]
    row = sessions.row
    assert row.deleted_count == 1
    assert row.freed_bytes == 70
    assert row.selected_count == 2
    assert row.error == "cancelled"
    assert row.finished_at is not None
    assert sessions.final_committed
    assert sessions.open == 0
    assert messages == []
    assert not lock_held()


def test_cancel_during_current_title_counts_it_and_never_starts_next(
    monkeypatch,
) -> None:
    first = replace(_candidate(), reclaimable_bytes=70)
    second = replace(_candidate(), reclaimable_bytes=30)
    sessions = _TrackedSessions()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", sessions)
    _install_preview(monkeypatch, first, second)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    messages = _record_notifications(monkeypatch)
    thread_started = threading.Event()
    thread_release = threading.Event()
    calls: list[PruneCandidate] = []

    class FirstBlocksBackend:
        async def apply(self, candidate: PruneCandidate) -> None:
            calls.append(candidate)

            def blocked_delete() -> None:
                thread_started.set()
                assert thread_release.wait(timeout=5.0)

            await asyncio.to_thread(blocked_delete)

    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends", lambda _cfg: [FirstBlocksBackend()]
    )

    async def run() -> None:
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_notify_cfg())).run_once(
                trigger="manual"
            )
        )
        try:
            assert await asyncio.to_thread(thread_started.wait, timeout=5.0)
            prune_task.cancel()
            await asyncio.sleep(0)
            assert sessions.row.finished_at is None
            thread_release.set()
            with pytest.raises(asyncio.CancelledError):
                await prune_task
            _assert_only_current_task()
        finally:
            thread_release.set()

    asyncio.run(run())
    assert calls == [first]
    row = sessions.row
    assert row.deleted_count == 1
    assert row.freed_bytes == 70
    assert row.error == "cancelled"
    assert sessions.final_committed
    assert sessions.open == 0
    assert messages == []
    assert not lock_held()


def test_cancel_during_preview_finishes_empty_run(monkeypatch) -> None:
    sessions = _TrackedSessions()
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", sessions)
    messages = _record_notifications(monkeypatch)
    backend = SimpleNamespace(apply=AsyncMock())
    monkeypatch.setattr("miramedia.prune.service.iter_backends", lambda _cfg: [backend])

    async def run() -> None:
        preview_entered = asyncio.Event()
        never = asyncio.Event()

        async def blocked_preview(_self):
            preview_entered.set()
            await never.wait()

        monkeypatch.setattr(PruneService, "preview", blocked_preview)
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_notify_cfg())).run_once(
                trigger="manual"
            )
        )
        await asyncio.wait_for(preview_entered.wait(), timeout=5.0)
        prune_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await prune_task
        _assert_only_current_task()

    asyncio.run(run())
    backend.apply.assert_not_awaited()
    row = sessions.row
    assert row.eligible_count == 0
    assert row.selected_count == 0
    assert row.deleted_count == 0
    assert row.freed_bytes == 0
    assert row.items == []
    assert row.error == "cancelled"
    assert row.finished_at is not None
    assert sessions.final_committed
    assert sessions.open == 0
    assert messages == []


def test_repeated_cancel_while_final_commit_blocked_waits_for_history(
    monkeypatch,
) -> None:
    item = _candidate()
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    _install_preview(monkeypatch, item)
    messages = _record_notifications(monkeypatch)
    thread_started = threading.Event()
    thread_release = threading.Event()
    metadata_done = threading.Event()
    backend = _BlockingDeleteBackend(
        thread_started=thread_started,
        thread_release=thread_release,
        metadata_done=metadata_done,
        lock_held=lock_held,
    )
    monkeypatch.setattr("miramedia.prune.service.iter_backends", lambda _cfg: [backend])

    async def run() -> None:
        commit_entered = asyncio.Event()
        commit_release = asyncio.Event()

        async def blocked_commit() -> None:
            commit_entered.set()
            await commit_release.wait()

        sessions = _TrackedSessions(final_commit=blocked_commit)
        monkeypatch.setattr("miramedia.database.SessionLocalBackground", sessions)
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_notify_cfg())).run_once(
                trigger="manual"
            )
        )
        try:
            assert await asyncio.to_thread(thread_started.wait, timeout=5.0)
            prune_task.cancel()
            await asyncio.sleep(0)
            thread_release.set()
            await asyncio.wait_for(commit_entered.wait(), timeout=5.0)
            for _ in range(2):
                prune_task.cancel()
                await asyncio.sleep(0)
            assert not prune_task.done()
            assert not sessions.final_committed
            assert sessions.open == 1
            commit_release.set()
            with pytest.raises(asyncio.CancelledError):
                await prune_task
            _assert_only_current_task()
        finally:
            thread_release.set()
            commit_release.set()
        assert sessions.final_committed
        assert sessions.open == 0
        assert sessions.row.deleted_count == 1
        assert sessions.row.error == "cancelled"

    asyncio.run(run())
    assert metadata_done.is_set()
    assert messages == []
    assert not lock_held()


def test_failed_final_commit_after_cancel_still_raises_cancellation(
    monkeypatch, caplog
) -> None:
    item = _candidate()
    storage_error = ConnectionError("database gone")

    async def failing_commit() -> None:
        raise storage_error

    sessions = _TrackedSessions(final_commit=failing_commit)
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", sessions)
    _install_preview(monkeypatch, item)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    messages = _record_notifications(monkeypatch)
    thread_started = threading.Event()
    thread_release = threading.Event()
    metadata_done = threading.Event()
    backend = _BlockingDeleteBackend(
        thread_started=thread_started,
        thread_release=thread_release,
        metadata_done=metadata_done,
        lock_held=lock_held,
    )
    monkeypatch.setattr("miramedia.prune.service.iter_backends", lambda _cfg: [backend])

    async def run() -> None:
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_notify_cfg())).run_once(
                trigger="manual"
            )
        )
        try:
            assert await asyncio.to_thread(thread_started.wait, timeout=5.0)
            prune_task.cancel()
            await asyncio.sleep(0)
            thread_release.set()
            with pytest.raises(asyncio.CancelledError) as exc_info:
                await prune_task
            assert exc_info.value.__cause__ is storage_error
            _assert_only_current_task()
        finally:
            thread_release.set()

    asyncio.run(run())
    assert metadata_done.is_set()
    assert not sessions.final_committed
    assert sessions.open == 0
    assert messages == []
    assert not lock_held()
    assert "Could not record cancelled prune run" in caplog.text


def _single_title_run(monkeypatch, sessions: _TrackedSessions):
    item = replace(_candidate(), reclaimable_bytes=70)
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", sessions)
    _install_preview(monkeypatch, item)
    title_lock, _held, lock_held = _exclusive_title_lock()
    monkeypatch.setattr("miramedia.prune.service.media_mutation_lock", title_lock)
    calls: list[PruneCandidate] = []

    class RecordingBackend:
        async def apply(self, candidate: PruneCandidate) -> None:
            calls.append(candidate)

    monkeypatch.setattr(
        "miramedia.prune.service.iter_backends", lambda _cfg: [RecordingBackend()]
    )
    return calls, lock_held


def test_failed_final_write_retries_once_with_failure_marker(monkeypatch) -> None:
    attempts = 0

    async def first_commit_fails() -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            msg = "database blip"
            raise ConnectionError(msg)

    sessions = _TrackedSessions(final_commit=first_commit_fails)
    calls, lock_held = _single_title_run(monkeypatch, sessions)
    _record_notifications(monkeypatch)

    async def run() -> None:
        await PruneService(SimpleNamespace(prune=_notify_cfg())).run_once(
            trigger="manual"
        )
        _assert_only_current_task()

    asyncio.run(run())
    assert attempts == 2
    assert len(calls) == 1
    row = sessions.row
    assert sessions.final_committed
    assert row.deleted_count == 1
    assert row.freed_bytes == 70
    assert row.selected_count == 1
    assert row.error == "history write failed: ConnectionError"
    assert row.finished_at is not None
    assert sessions.open == 0
    assert not lock_held()


def test_failed_final_write_and_retry_raise_original_error(monkeypatch) -> None:
    errors = [ConnectionError("first"), ConnectionError("second")]
    pending = list(errors)

    async def commit_fails() -> None:
        raise pending.pop(0)

    sessions = _TrackedSessions(final_commit=commit_fails)
    calls, lock_held = _single_title_run(monkeypatch, sessions)
    messages = _record_notifications(monkeypatch)

    async def run() -> None:
        with pytest.raises(ConnectionError) as exc_info:
            await PruneService(SimpleNamespace(prune=_notify_cfg())).run_once(
                trigger="manual"
            )
        assert exc_info.value is errors[0]
        _assert_only_current_task()

    asyncio.run(run())
    assert pending == []
    assert len(calls) == 1
    assert not sessions.final_committed
    assert sessions.open == 0
    assert messages == []
    assert not lock_held()


def test_cancel_during_final_write_of_completed_run_records_no_marker(
    monkeypatch,
) -> None:
    async def run() -> None:
        commit_entered = asyncio.Event()
        commit_release = asyncio.Event()

        async def blocked_commit() -> None:
            commit_entered.set()
            await commit_release.wait()

        sessions = _TrackedSessions(final_commit=blocked_commit)
        calls, lock_held = _single_title_run(monkeypatch, sessions)
        messages = _record_notifications(monkeypatch)
        prune_task = asyncio.create_task(
            PruneService(SimpleNamespace(prune=_notify_cfg())).run_once(
                trigger="manual"
            )
        )
        try:
            await asyncio.wait_for(commit_entered.wait(), timeout=5.0)
            prune_task.cancel()
            await asyncio.sleep(0)
            assert not prune_task.done()
            commit_release.set()
            with pytest.raises(asyncio.CancelledError):
                await prune_task
            _assert_only_current_task()
        finally:
            commit_release.set()
        assert len(calls) == 1
        row = sessions.row
        assert sessions.final_committed
        assert row.deleted_count == 1
        assert row.error is None
        assert row.finished_at is not None
        assert sessions.open == 0
        assert messages == []
        assert not lock_held()

    asyncio.run(run())
