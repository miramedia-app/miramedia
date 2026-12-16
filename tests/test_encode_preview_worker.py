"""Unit tests for the encode preview worker loop."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from unittest.mock import AsyncMock, MagicMock

import pytest

from miramedia.encode import preview_worker
from miramedia.encode.preflight_schemas import (
    PreflightCounts,
    PreflightItem,
    PreflightRun,
)
from miramedia.encode.preview_worker import (
    PreviewFenceLostError,
    _run_claimed,
    run_encode_preview_loop,
)

_TEST_TIMEOUT = 5.0


@dataclass
class _ProbeTracker:
    started: int = 0
    finished: PreflightRun | None = None


@dataclass
class _WorkerHarness:
    preview_id: uuid.UUID
    token: uuid.UUID
    terminal_engine: AsyncMock = field(default_factory=AsyncMock)
    terminal_failure: AsyncMock = field(default_factory=AsyncMock)
    heartbeat: AsyncMock = field(default_factory=AsyncMock)
    persist_on_start: AsyncMock = field(default_factory=AsyncMock)
    persist_item: AsyncMock = field(default_factory=AsyncMock)
    probes: _ProbeTracker = field(default_factory=_ProbeTracker)
    preflight_release: asyncio.Event = field(default_factory=asyncio.Event)
    preflight_started: asyncio.Event = field(default_factory=asyncio.Event)
    preflight_second_gate: asyncio.Event | None = None
    terminal_enter_hook: Callable[[], Awaitable[None]] | None = None
    preflight_complete: bool = False
    terminal_hook_ran: bool = False
    runner_task: asyncio.Task[None] | None = None
    heartbeat_commit_error: Exception | None = None
    heartbeat_commit_session: MagicMock | None = None
    non_heartbeat_commits: int = 0
    heartbeat_commit_failed: bool = False
    commit_attempt_kinds: list[str] = field(default_factory=list)
    captured_cancel_event: asyncio.Event | None = None

    def __post_init__(self) -> None:
        self.heartbeat = AsyncMock(return_value=(True, False))
        self.persist_on_start = AsyncMock(return_value=True)
        self.persist_item = AsyncMock(return_value=True)
        self.terminal_engine = AsyncMock(return_value=True)
        self.terminal_failure = AsyncMock(return_value=None)

        async def heartbeat_wrapper(db: MagicMock, *a: Any, **k: Any) -> Any:
            self.heartbeat_commit_session = db
            return await self.heartbeat(db, *a, **k)

        self._heartbeat_wrapper = heartbeat_wrapper

    def _new_session(self) -> MagicMock:
        session = MagicMock()

        async def enter() -> MagicMock:
            if (
                self.preflight_complete
                and not self.terminal_hook_ran
                and self.terminal_enter_hook is not None
                and asyncio.current_task() is self.runner_task
            ):
                self.terminal_hook_ran = True
                await self.terminal_enter_hook()
            return session

        session.__aenter__ = AsyncMock(side_effect=enter)
        session.__aexit__ = AsyncMock(return_value=None)
        session.get = AsyncMock(return_value=MagicMock(cancel_requested=False))

        async def commit() -> None:
            kind = "heartbeat" if session is self.heartbeat_commit_session else "other"
            self.commit_attempt_kinds.append(kind)
            if self.heartbeat_commit_error is not None and kind == "heartbeat":
                self.heartbeat_commit_failed = True
                raise self.heartbeat_commit_error
            self.non_heartbeat_commits += 1

        session.commit = AsyncMock(side_effect=commit)
        return session

    def finished_run(self) -> PreflightRun:
        return PreflightRun.model_validate(
            {
                "started_at": "2026-01-01T00:00:00Z",
                "finished_at": "2026-01-01T00:01:00Z",
                "status": "completed",
                "policy": {
                    "target_video_codec": "h264",
                    "target_audio_codec": "aac",
                    "target_container": "mkv",
                    "max_height": 0,
                    "reencode_hdr": False,
                    "max_concurrent": 1,
                    "window_start": "00:00",
                    "window_end": "23:59",
                    "scan_interval_hours": 6,
                    "replace_only_if_smaller": True,
                    "crf": 18,
                    "preset": "fast",
                },
                "processed_count": self.probes.started,
                "counts": PreflightCounts(matches=self.probes.started).model_dump(),
                "items": [],
                "truncated": False,
                "caveats": ["may_be_stale"],
            }
        )

    async def gated_preflight(
        self, *_a: Any, cancel_event=None, **_k: Any
    ) -> PreflightRun:
        self.probes.started += 1
        self.preflight_started.set()
        if self.probes.started == 1:
            await asyncio.wait_for(self.preflight_release.wait(), timeout=_TEST_TIMEOUT)
        elif self.preflight_second_gate is not None and self.probes.started == 2:
            await asyncio.wait_for(
                self.preflight_second_gate.wait(), timeout=_TEST_TIMEOUT
            )
        if cancel_event is not None and cancel_event.is_set():
            return self.finished_run()
        if self.preflight_second_gate is not None and self.probes.started >= 2:
            if cancel_event is not None and cancel_event.is_set():
                return self.finished_run()
        self.probes.finished = self.finished_run()
        self.preflight_complete = True
        return self.probes.finished

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "miramedia.encode.preview_worker.run_preflight",
            self.gated_preflight,
        )
        monkeypatch.setattr(
            "miramedia.encode.preview_worker.repo.heartbeat",
            self._heartbeat_wrapper,
        )
        monkeypatch.setattr(
            "miramedia.encode.preview_worker.repo.persist_on_start",
            self.persist_on_start,
        )
        monkeypatch.setattr(
            "miramedia.encode.preview_worker.repo.persist_item",
            self.persist_item,
        )
        monkeypatch.setattr(
            "miramedia.encode.preview_worker.repo.persist_terminal_engine",
            self.terminal_engine,
        )
        monkeypatch.setattr(
            "miramedia.encode.preview_worker.repo.persist_terminal_failure",
            self.terminal_failure,
        )
        maker = MagicMock(side_effect=lambda: self._new_session())
        monkeypatch.setattr(
            "miramedia.encode.preview_worker._background_sessionmaker",
            lambda: maker,
        )

        async def instant_sleep(_stop: asyncio.Event, _seconds: float) -> None:
            await asyncio.sleep(0)

        monkeypatch.setattr(
            "miramedia.encode.preview_worker._sleep",
            instant_sleep,
        )

    async def run_claimed(self, stop: asyncio.Event | None = None) -> None:
        stop = stop or asyncio.Event()
        self.runner_task = asyncio.current_task()
        await _run_claimed(
            stop, uuid.uuid4(), self.preview_id, self.token, None, 5, 30.0
        )

    async def loss_gated_preflight(
        self,
        *_a: Any,
        cancel_event: asyncio.Event | None = None,
        **_k: Any,
    ) -> PreflightRun:
        self.probes.started += 1
        self.preflight_started.set()
        self.captured_cancel_event = cancel_event
        assert cancel_event is not None
        await asyncio.wait_for(cancel_event.wait(), timeout=_TEST_TIMEOUT)
        await asyncio.wait_for(self.preflight_release.wait(), timeout=_TEST_TIMEOUT)
        self.preflight_complete = True
        return self.finished_run()


async def _run_heartbeat_loss_cancel_case(
    monkeypatch: pytest.MonkeyPatch,
    *,
    mode: Literal["renewal_error", "commit_error", "still_owner_false"],
) -> None:
    harness = _WorkerHarness(uuid.uuid4(), uuid.uuid4())
    if mode == "renewal_error":
        harness.heartbeat = AsyncMock(side_effect=RuntimeError("db down"))
    elif mode == "commit_error":
        harness.heartbeat_commit_error = RuntimeError("commit failed")

        async def commit_after_probe_blocks(*_a: Any, **_k: Any) -> tuple[bool, bool]:
            await asyncio.wait_for(
                harness.preflight_started.wait(), timeout=_TEST_TIMEOUT
            )
            return (True, False)

        harness.heartbeat = AsyncMock(side_effect=commit_after_probe_blocks)
    else:
        harness.heartbeat = AsyncMock(return_value=(False, False))

    harness.install(monkeypatch)
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.run_preflight",
        harness.loss_gated_preflight,
    )

    async def run() -> None:
        task = asyncio.create_task(harness.run_claimed())
        await asyncio.wait_for(harness.preflight_started.wait(), timeout=_TEST_TIMEOUT)
        await asyncio.wait_for(
            harness.captured_cancel_event.wait(), timeout=_TEST_TIMEOUT
        )
        assert harness.probes.started == 1
        assert harness.captured_cancel_event is not None
        assert harness.captured_cancel_event.is_set()
        harness.preflight_release.set()
        await asyncio.wait_for(task, timeout=_TEST_TIMEOUT)

    await run()
    assert harness.probes.started == 1
    harness.terminal_engine.assert_not_awaited()
    harness.terminal_failure.assert_not_awaited()
    if mode == "commit_error":
        assert harness.heartbeat_commit_failed
        harness.heartbeat.assert_awaited()
        assert harness.commit_attempt_kinds.count("heartbeat") == 1
        assert "other" not in harness.commit_attempt_kinds


def _item() -> PreflightItem:
    return PreflightItem.model_validate(
        {
            "kind": "movie",
            "file_id": uuid.uuid4(),
            "disposition": "matches",
            "caveats": [
                "embedded_subtitles_unknown",
                "audio_channels_unknown",
                "hardlink_not_detected",
            ],
        }
    )


def test_run_claimed_persists_terminal_when_fenced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    preview_id = uuid.uuid4()
    token = uuid.uuid4()
    finished = PreflightRun.model_validate(
        {
            "started_at": "2026-01-01T00:00:00Z",
            "finished_at": "2026-01-01T00:01:00Z",
            "status": "completed",
            "policy": {
                "target_video_codec": "h264",
                "target_audio_codec": "aac",
                "target_container": "mkv",
                "max_height": 0,
                "reencode_hdr": False,
                "max_concurrent": 1,
                "window_start": "00:00",
                "window_end": "23:59",
                "scan_interval_hours": 6,
                "replace_only_if_smaller": True,
                "crf": 18,
                "preset": "fast",
            },
            "processed_count": 1,
            "counts": PreflightCounts(matches=1).model_dump(),
            "items": [_item().model_dump(mode="json")],
            "truncated": False,
            "caveats": ["may_be_stale"],
        }
    )

    persist_terminal = AsyncMock(return_value=True)
    heartbeat = AsyncMock(return_value=(True, False))
    on_start = AsyncMock(return_value=True)
    persist_item = AsyncMock(return_value=True)

    monkeypatch.setattr(
        "miramedia.encode.preview_worker.run_preflight",
        AsyncMock(return_value=finished),
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.repo.heartbeat",
        heartbeat,
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.repo.persist_on_start",
        on_start,
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.repo.persist_item",
        persist_item,
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.repo.persist_terminal_engine",
        persist_terminal,
    )

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    session.get = AsyncMock(return_value=MagicMock(cancel_requested=False))
    session.commit = AsyncMock()

    maker = MagicMock(return_value=session)
    monkeypatch.setattr(
        "miramedia.encode.preview_worker._background_sessionmaker",
        lambda: maker,
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker._sleep",
        AsyncMock(),
    )

    stop = asyncio.Event()
    asyncio.run(_run_claimed(stop, uuid.uuid4(), preview_id, token, None, 5, 30.0))
    persist_terminal.assert_awaited()


def test_on_item_fence_loss_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    preview_id = uuid.uuid4()
    token = uuid.uuid4()

    async def run_preflight(*_a, on_item=None, **_k):
        if on_item is not None:
            await on_item(_item())
        raise PreviewFenceLostError()

    monkeypatch.setattr(
        "miramedia.encode.preview_worker.run_preflight",
        run_preflight,
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.repo.heartbeat",
        AsyncMock(return_value=(True, False)),
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.repo.persist_on_start",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.repo.persist_item",
        AsyncMock(return_value=False),
    )

    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    session.get = AsyncMock(return_value=MagicMock(cancel_requested=False))
    session.commit = AsyncMock()
    monkeypatch.setattr(
        "miramedia.encode.preview_worker._background_sessionmaker",
        lambda: MagicMock(return_value=session),
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker._sleep",
        AsyncMock(),
    )

    stop = asyncio.Event()
    asyncio.run(_run_claimed(stop, uuid.uuid4(), preview_id, token, None, 5, 30.0))


def test_preview_loop_exits_when_maintenance_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    session.commit = AsyncMock()
    monkeypatch.setattr(
        "miramedia.encode.preview_worker._background_sessionmaker",
        lambda: MagicMock(return_value=session),
    )
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.repo.sweep_maintenance",
        AsyncMock(side_effect=RuntimeError("maintenance failed")),
    )
    stop = asyncio.Event()
    with pytest.raises(RuntimeError, match="maintenance failed"):
        asyncio.run(run_encode_preview_loop(stop))


@pytest.mark.parametrize(
    "mode",
    ["renewal_error", "commit_error", "still_owner_false"],
)
def test_heartbeat_loss_sets_cancel_before_probe_release(
    monkeypatch: pytest.MonkeyPatch,
    mode: Literal["renewal_error", "commit_error", "still_owner_false"],
) -> None:
    asyncio.run(_run_heartbeat_loss_cancel_case(monkeypatch, mode=mode))


def test_heartbeat_cancel_request_propagates_to_preflight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _WorkerHarness(uuid.uuid4(), uuid.uuid4())
    harness.heartbeat = AsyncMock(return_value=(True, True))
    cancel_observed = False

    async def preflight_with_cancel(
        *_a: Any, cancel_event: asyncio.Event | None = None, **_k: Any
    ) -> PreflightRun:
        nonlocal cancel_observed
        harness.probes.started += 1
        harness.preflight_started.set()
        for _ in range(200):
            if cancel_event is not None and cancel_event.is_set():
                cancel_observed = True
                break
            await asyncio.sleep(0)
        harness.preflight_complete = True
        return harness.finished_run()

    harness.install(monkeypatch)
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.run_preflight",
        preflight_with_cancel,
    )
    asyncio.run(harness.run_claimed())
    assert cancel_observed
    harness.terminal_engine.assert_awaited()


def test_no_second_probe_after_ownership_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _WorkerHarness(uuid.uuid4(), uuid.uuid4())
    harness.preflight_second_gate = asyncio.Event()
    calls = 0

    async def heartbeat(*_a: Any, **_k: Any) -> tuple[bool, bool]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return True, False
        harness.preflight_second_gate.set()
        return False, False

    harness.heartbeat = AsyncMock(side_effect=heartbeat)

    async def multi_probe_preflight(
        *_a: Any, cancel_event=None, on_item=None, **_k: Any
    ) -> PreflightRun:
        harness.probes.started += 1
        harness.preflight_started.set()
        if harness.probes.started == 1:
            await asyncio.wait_for(
                harness.preflight_release.wait(), timeout=_TEST_TIMEOUT
            )
            if on_item is not None:
                await on_item(_item())
            if cancel_event is not None and cancel_event.is_set():
                return harness.finished_run()
            harness.probes.started += 1
            await asyncio.wait_for(
                harness.preflight_second_gate.wait(), timeout=_TEST_TIMEOUT
            )
            return harness.finished_run()
        msg = "probe should not restart after loss"
        raise AssertionError(msg)

    harness.install(monkeypatch)
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.run_preflight",
        multi_probe_preflight,
    )

    async def run() -> None:
        task = asyncio.create_task(harness.run_claimed())
        harness.preflight_release.set()
        await asyncio.wait_for(task, timeout=_TEST_TIMEOUT)

    asyncio.run(run())
    assert harness.probes.started <= 2
    harness.terminal_engine.assert_not_awaited()


def test_terminal_persist_skipped_when_lost_during_session_enter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _WorkerHarness(uuid.uuid4(), uuid.uuid4())
    terminal_entered = asyncio.Event()
    ownership_lost = asyncio.Event()

    async def heartbeat(*_a: Any, **_k: Any) -> tuple[bool, bool]:
        if terminal_entered.is_set():
            ownership_lost.set()
            return False, False
        return True, False

    harness.heartbeat = AsyncMock(side_effect=heartbeat)

    async def terminal_hook() -> None:
        terminal_entered.set()
        await asyncio.wait_for(ownership_lost.wait(), timeout=_TEST_TIMEOUT)

    harness.terminal_enter_hook = terminal_hook
    harness.install(monkeypatch)

    async def run() -> None:
        task = asyncio.create_task(harness.run_claimed())
        await asyncio.wait_for(harness.preflight_started.wait(), timeout=_TEST_TIMEOUT)
        await asyncio.sleep(0)
        harness.preflight_release.set()
        await asyncio.wait_for(task, timeout=_TEST_TIMEOUT)

    asyncio.run(run())
    harness.terminal_engine.assert_not_awaited()


def test_parent_stop_cancels_heartbeat_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _WorkerHarness(uuid.uuid4(), uuid.uuid4())
    heartbeat_live = asyncio.Event()
    heartbeat_gate = asyncio.Event()
    heartbeat_cleanup_done = asyncio.Event()
    heartbeat_task: asyncio.Task[Any] | None = None
    real_gather = asyncio.gather
    real_create_task = preview_worker.asyncio.create_task

    async def live_heartbeat(*_a: Any, **_k: Any) -> tuple[bool, bool]:
        heartbeat_live.set()
        await heartbeat_gate.wait()
        return True, False

    harness.heartbeat = AsyncMock(side_effect=live_heartbeat)
    harness.install(monkeypatch)

    async def gather_hook(*aws: Any, **kwargs: Any) -> Any:
        result = await real_gather(*aws, **kwargs)
        if kwargs.get("return_exceptions"):
            heartbeat_cleanup_done.set()
        return result

    def create_task_hook(coro: Any, *args: Any, **kwargs: Any) -> asyncio.Task[Any]:
        nonlocal heartbeat_task
        task = real_create_task(coro, *args, **kwargs)
        qualname = getattr(coro, "__qualname__", "")
        if "heartbeat_loop" in qualname:
            heartbeat_task = task
        return task

    monkeypatch.setattr(preview_worker.asyncio, "gather", gather_hook)
    monkeypatch.setattr(preview_worker.asyncio, "create_task", create_task_hook)

    async def blocked_preflight(*_a: Any, **_k: Any) -> PreflightRun:
        harness.probes.started += 1
        harness.preflight_started.set()
        await asyncio.Event().wait()
        return harness.finished_run()

    monkeypatch.setattr(
        "miramedia.encode.preview_worker.run_preflight",
        blocked_preflight,
    )

    stop = asyncio.Event()

    async def run() -> None:
        worker = asyncio.create_task(
            _run_claimed(
                stop,
                uuid.uuid4(),
                harness.preview_id,
                harness.token,
                None,
                5,
                30.0,
            )
        )
        await asyncio.wait_for(harness.preflight_started.wait(), timeout=_TEST_TIMEOUT)
        await asyncio.wait_for(heartbeat_live.wait(), timeout=_TEST_TIMEOUT)
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker
        assert heartbeat_task is not None
        assert heartbeat_task.done()
        assert heartbeat_task.cancelled()
        assert heartbeat_cleanup_done.is_set()

    asyncio.run(run())
    harness.terminal_engine.assert_not_awaited()


def test_worker_error_failure_persist_skipped_after_heartbeat_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = _WorkerHarness(uuid.uuid4(), uuid.uuid4())
    harness.heartbeat = AsyncMock(side_effect=RuntimeError("hb fail"))
    harness.install(monkeypatch)

    async def failing_preflight(*_a: Any, **_k: Any) -> PreflightRun:
        harness.probes.started += 1
        harness.preflight_started.set()
        await asyncio.wait_for(harness.preflight_release.wait(), timeout=_TEST_TIMEOUT)
        msg = "probe blew up"
        raise ValueError(msg)

    monkeypatch.setattr(
        "miramedia.encode.preview_worker.run_preflight",
        failing_preflight,
    )

    async def run() -> None:
        task = asyncio.create_task(harness.run_claimed())
        await asyncio.wait_for(harness.preflight_started.wait(), timeout=_TEST_TIMEOUT)
        await asyncio.sleep(0)
        harness.preflight_release.set()
        await asyncio.wait_for(task, timeout=_TEST_TIMEOUT)

    asyncio.run(run())
    harness.terminal_failure.assert_not_awaited()
