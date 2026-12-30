"""Unit tests for startup teardown lifecycle."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import miramedia.settings.reload as settings_reload
import miramedia.startup as startup
import miramedia.streams.transcode as transcode
from miramedia.streams.transcode import shutdown_hls_transcode
from miramedia.torrents.backends.native import NativeDownloadClient


def test_shutdown_startup_cancels_outstanding_startup_tasks() -> None:
    async def run() -> None:
        started = asyncio.Event()

        async def long_running() -> None:
            started.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(long_running())
        startup._startup_tasks.add(task)
        task.add_done_callback(startup._startup_tasks.discard)
        await started.wait()

        await startup.shutdown_startup(
            startup.SchedulerContext(),
        )

        assert task.cancelled()

    asyncio.run(run())


def test_shutdown_startup_is_idempotent_within_one_context() -> None:
    stop_calls = 0
    original_stop = settings_reload.stop_settings_revision_subscriber

    async def counting_stop() -> None:
        nonlocal stop_calls
        stop_calls += 1
        await original_stop()

    async def run() -> None:
        ctx = startup.SchedulerContext()
        with patch.object(
            settings_reload,
            "stop_settings_revision_subscriber",
            counting_stop,
        ):
            await startup.shutdown_startup(ctx)
            await startup.shutdown_startup(ctx)
        assert stop_calls == 1

    asyncio.run(run())


def test_two_sequential_contexts_each_shutdown_subscriber() -> None:
    stop_calls = 0
    original_stop = settings_reload.stop_settings_revision_subscriber

    async def counting_stop() -> None:
        nonlocal stop_calls
        stop_calls += 1
        await original_stop()

    async def run() -> None:
        with patch.object(
            settings_reload,
            "stop_settings_revision_subscriber",
            counting_stop,
        ):
            await startup.shutdown_startup(startup.SchedulerContext())
            await startup.shutdown_startup(startup.SchedulerContext())
        assert stop_calls == 2

    asyncio.run(run())


def test_concurrent_shutdown_for_same_context_stops_subscriber_once() -> None:
    stop_calls = 0
    entered = asyncio.Event()
    release = asyncio.Event()
    original_stop = settings_reload.stop_settings_revision_subscriber

    async def gated_stop() -> None:
        nonlocal stop_calls
        stop_calls += 1
        entered.set()
        await release.wait()
        await original_stop()

    async def run() -> None:
        ctx = startup.SchedulerContext()
        with patch.object(
            settings_reload,
            "stop_settings_revision_subscriber",
            gated_stop,
        ):
            first = asyncio.create_task(startup.shutdown_startup(ctx))
            await entered.wait()
            second = asyncio.create_task(startup.shutdown_startup(ctx))
            release.set()
            await asyncio.gather(first, second)
        assert stop_calls == 1

    asyncio.run(run())


def test_cancelled_shutdown_leaves_context_retryable() -> None:
    calls = 0

    async def flaky_shutdown(
        _ctx: startup.SchedulerContext,
    ) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise asyncio.CancelledError
        return False

    async def run() -> None:
        ctx = startup.SchedulerContext()
        with patch.object(startup, "_shutdown_startup_impl", flaky_shutdown):
            first = asyncio.create_task(startup.shutdown_startup(ctx))
            await asyncio.sleep(0)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            assert ctx._shutdown_complete is False

            await startup.shutdown_startup(ctx)

        assert calls == 2
        assert ctx._shutdown_complete is True

    asyncio.run(run())


def test_cancelled_shutdown_allows_waiting_caller_to_finish_cleanup() -> None:
    calls = 0
    entered = asyncio.Event()
    release = asyncio.Event()

    async def gated_shutdown(
        _ctx: startup.SchedulerContext,
    ) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            await release.wait()
            raise asyncio.CancelledError
        return False

    async def run() -> None:
        ctx = startup.SchedulerContext()
        with patch.object(startup, "_shutdown_startup_impl", gated_shutdown):
            first = asyncio.create_task(startup.shutdown_startup(ctx))
            await entered.wait()
            second = asyncio.create_task(startup.shutdown_startup(ctx))
            release.set()

            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            await second

            assert calls == 1
            assert ctx._shutdown_complete is False

            await startup.shutdown_startup(ctx)

            assert calls == 2
            assert ctx._shutdown_complete is True

    asyncio.run(run())


def test_permanent_shutdown_failure_runs_one_pass_and_returns() -> None:
    calls = 0

    async def always_failing_shutdown(
        _ctx: startup.SchedulerContext,
    ) -> bool:
        nonlocal calls
        calls += 1
        return True

    async def run() -> None:
        ctx = startup.SchedulerContext()
        with patch.object(startup, "_shutdown_startup_impl", always_failing_shutdown):
            await startup.shutdown_startup(ctx)

        assert calls == 1
        assert ctx._shutdown_complete is False

    asyncio.run(run())


def test_failed_shutdown_waiter_does_not_trigger_second_pass() -> None:
    calls = 0
    entered = asyncio.Event()
    release = asyncio.Event()

    async def gated_failing_shutdown(
        _ctx: startup.SchedulerContext,
    ) -> bool:
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return True

    async def run() -> None:
        ctx = startup.SchedulerContext()
        with patch.object(startup, "_shutdown_startup_impl", gated_failing_shutdown):
            owner = asyncio.create_task(startup.shutdown_startup(ctx))
            await entered.wait()
            waiter = asyncio.create_task(startup.shutdown_startup(ctx))
            release.set()
            await asyncio.gather(owner, waiter)

        assert calls == 1
        assert ctx._shutdown_complete is False

    asyncio.run(run())


def test_shutdown_startup_settles_owned_hls_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "hls-cache"
    monkeypatch.setenv("MIRAMEDIA_HLS_CACHE", str(cache))
    transcode._inflight.clear()
    transcode._warm_tasks.clear()
    transcode._readiness_tasks.clear()

    encode_settled = asyncio.Event()

    async def _stub_encode(_src: Path, _key: str, _tmp: Path) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            encode_settled.set()

    monkeypatch.setattr(transcode, "_encode_hls", _stub_encode)

    async def _run() -> None:
        source = tmp_path / "movie.mkv"
        source.write_bytes(b"x")
        warm = asyncio.create_task(transcode.ensure_hls_playlist(source))
        transcode.schedule_hls_warm(source)
        # The checks before the encode run in threads.
        async with asyncio.timeout(5):
            while not transcode._inflight:  # noqa: ASYNC110 -- the product code has no event
                await asyncio.sleep(0.001)
        await startup.shutdown_startup(startup.SchedulerContext())
        assert transcode._inflight == {}
        assert transcode._warm_tasks == set()
        assert transcode._readiness_tasks == set()
        assert warm.cancelled() or warm.done()
        await shutdown_hls_transcode()
        assert transcode._hls_shutdown_pass is None

    asyncio.run(_run())


def test_shutdown_hls_transcode_surfaces_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    cache = tmp_path / "hls-cache"
    monkeypatch.setenv("MIRAMEDIA_HLS_CACHE", str(cache))
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    transcode._inflight.clear()
    transcode._warm_tasks.clear()
    transcode._readiness_tasks.clear()
    transcode._hls_cleanup_errors.clear()
    spawned = threading.Event()

    class HoldPopen:
        def __init__(self, cmd: list[str], **_kwargs: object) -> None:
            self.args = cmd
            self.return_holder = None
            self._returncode: int | None = None
            self.stderr = None
            self._done = threading.Event()
            spawned.set()

        def poll(self) -> int | None:
            return self._returncode

        def wait(self) -> int:
            if self._returncode is None:
                self._done.wait(timeout=5)
            return self._returncode if self._returncode is not None else 0

        def terminate(self) -> None:
            self._returncode = -15
            self._done.set()

        def kill(self) -> None:
            self._returncode = -9
            self._done.set()

    monkeypatch.setattr(transcode.subprocess, "Popen", HoldPopen)
    real_rmtree = transcode.shutil.rmtree

    def _rmtree(path: object, *args: object, **kwargs: object) -> None:
        if ".tmp-" in getattr(path, "name", ""):
            if kwargs.get("ignore_errors"):
                return
            msg = "cleanup failed"
            raise OSError(msg)
        real_rmtree(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(transcode.shutil, "rmtree", _rmtree)

    async def _run() -> None:
        source = tmp_path / "movie.mkv"
        source.write_bytes(b"x")
        waiter = asyncio.create_task(transcode.ensure_hls_playlist(source))
        # Registration precedes directory creation. Only a spawned process
        # enters the cleanup path that this test makes fail.
        assert await asyncio.to_thread(spawned.wait, 2)
        encode_task = transcode._inflight[transcode.cache_key_for(source)].task
        ctx = startup.SchedulerContext()
        await startup.shutdown_startup(ctx)
        assert ctx._shutdown_complete is False
        assert transcode._hls_shutdown_active is False
        assert transcode._hls_shutdown_pass is None
        assert encode_task.done()
        if encode_task.cancelled():
            outcome: BaseException = asyncio.CancelledError()
        else:
            outcome = encode_task.exception() or RuntimeError("missing outcome")
        assert isinstance(outcome, asyncio.CancelledError)
        await startup.shutdown_startup(ctx)
        assert ctx._shutdown_complete is True
        if not waiter.done():
            waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter

    asyncio.run(_run())


def test_shutdown_hls_transcode_is_idempotent() -> None:
    async def _run() -> None:
        first = asyncio.create_task(shutdown_hls_transcode())
        second = asyncio.create_task(shutdown_hls_transcode())
        await asyncio.gather(first, second)
        assert transcode._hls_shutdown_pass is None
        assert transcode._hls_shutdown_active is False

    asyncio.run(_run())


def test_later_shutdown_retries_after_failed_pass() -> None:
    calls = 0

    async def recoverable_shutdown(
        _ctx: startup.SchedulerContext,
    ) -> bool:
        nonlocal calls
        calls += 1
        return calls == 1

    async def run() -> None:
        ctx = startup.SchedulerContext()
        with patch.object(startup, "_shutdown_startup_impl", recoverable_shutdown):
            await startup.shutdown_startup(ctx)
            assert ctx._shutdown_complete is False

            await startup.shutdown_startup(ctx)

        assert calls == 2
        assert ctx._shutdown_complete is True

    asyncio.run(run())


def test_cancel_during_worker_shutdown_still_runs_later_steps() -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    steps: list[str] = []

    async def workers(_ctx: startup.SchedulerContext) -> None:
        entered.set()
        await release.wait()
        steps.append("workers")

    async def hls() -> None:
        steps.append("hls")

    async def settings() -> None:
        steps.append("settings")

    async def run() -> None:
        ctx = startup.SchedulerContext()
        with (
            patch.object(startup, "_shutdown_scheduler_workers_impl", workers),
            patch.object(transcode, "shutdown_hls_transcode", hls),
            patch.object(
                settings_reload, "stop_settings_revision_subscriber", settings
            ),
        ):
            caller = asyncio.create_task(startup.shutdown_startup(ctx))
            await entered.wait()
            caller.cancel("original")
            await asyncio.sleep(0)
            release.set()
            with pytest.raises(asyncio.CancelledError) as exc_info:
                await caller
        assert exc_info.value.args == ("original",)
        assert steps == ["workers", "hls", "settings"]

    asyncio.run(run())


def test_native_shutdown_after_task_runtime_executor_teardown() -> None:
    """Workers stop first; native ``to_thread`` must work after real DBOS teardown."""

    import tempfile
    import threading
    from pathlib import Path

    from dbos import DBOS

    import miramedia.task_runtime as task_runtime
    from tests.test_task_runtime import (
        _sqlite_task_runtime_patches,
        _wait_for_dbos_launch,
    )

    native_ran = threading.Event()

    async def noop() -> None:
        return None

    async def run() -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "dbos.sqlite"
            with _sqlite_task_runtime_patches(db_path):
                ctx = startup.SchedulerContext()
                ctx.task_runtime_stop = asyncio.Event()
                ctx.task_runtime_task = asyncio.create_task(
                    task_runtime.run_task_runtime(ctx.task_runtime_stop),
                    name="task-runtime",
                )
                await _wait_for_dbos_launch()

                with (
                    patch.object(NativeDownloadClient, "running", MagicMock()),
                    patch.object(NativeDownloadClient, "stop", native_ran.set),
                    patch(
                        "miramedia.notifications.delivery_health.close_delivery_health_mailbox",
                        noop,
                    ),
                    patch.object(transcode, "shutdown_hls_transcode", noop),
                    patch.object(
                        settings_reload, "stop_settings_revision_subscriber", noop
                    ),
                    patch(
                        "miramedia.torrents.manager.reset_download_manager",
                        lambda: None,
                    ),
                    patch("miramedia.task_runtime.close_task_client", lambda: None),
                    patch(
                        "miramedia.indexers.sites.base.close_http_client", lambda: None
                    ),
                    patch(
                        "miramedia.metadata.backends.native.close_ipv4_session",
                        lambda: None,
                    ),
                ):
                    failed = await startup._shutdown_startup_impl(ctx)

                assert not failed
                assert native_ran.wait(timeout=5)

    try:
        asyncio.run(run())
    finally:
        DBOS.destroy(destroy_registry=True)


def test_repeated_cancel_runs_every_step_and_raises_first_cancellation() -> None:
    hls_entered = asyncio.Event()
    hls_release = asyncio.Event()
    settings_entered = asyncio.Event()
    settings_release = asyncio.Event()
    steps: list[str] = []

    async def hls() -> None:
        hls_entered.set()
        await hls_release.wait()
        steps.append("hls")

    async def settings() -> None:
        settings_entered.set()
        await settings_release.wait()
        steps.append("settings")

    async def run() -> None:
        ctx = startup.SchedulerContext()
        ctx._scheduler_workers_shutdown = True
        with (
            patch.object(NativeDownloadClient, "running", MagicMock()),
            patch.object(NativeDownloadClient, "stop", lambda: steps.append("native")),
            patch.object(transcode, "_shutdown_hls_impl", hls),
            patch.object(
                settings_reload, "stop_settings_revision_subscriber", settings
            ),
        ):
            caller = asyncio.create_task(startup.shutdown_startup(ctx))
            await hls_entered.wait()
            caller.cancel("original")
            await asyncio.sleep(0)
            hls_release.set()
            await settings_entered.wait()
            caller.cancel("second")
            await asyncio.sleep(0)
            settings_release.set()
            with pytest.raises(asyncio.CancelledError) as exc_info:
                await caller
        assert exc_info.value.args == ("original",)
        assert steps == ["hls", "settings", "native"]
        assert ctx._shutdown_complete is True

    asyncio.run(run())


def test_hung_step_is_abandoned_and_later_steps_still_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(startup, "SHUTDOWN_STEP_TIMEOUT_SECONDS", 0.01)
    release = asyncio.Event()
    steps: list[str] = []

    async def hung_hls() -> None:
        # Ignores cancellation, like a step that settles owned work first.
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                steps.append("hls cancelled")

    async def settings() -> None:
        steps.append("settings")

    async def run() -> None:
        ctx = startup.SchedulerContext()
        ctx._scheduler_workers_shutdown = True
        with (
            patch.object(NativeDownloadClient, "running", MagicMock()),
            patch.object(NativeDownloadClient, "stop", lambda: steps.append("native")),
            patch.object(transcode, "_shutdown_hls_impl", hung_hls),
            patch.object(
                settings_reload, "stop_settings_revision_subscriber", settings
            ),
        ):
            # Watchdog only: without step deadlines the pass waits for it.
            watchdog = asyncio.get_running_loop().call_later(30, release.set)
            try:
                await startup.shutdown_startup(ctx)
                assert not release.is_set()
                assert steps == ["settings", "native"]
                assert ctx._shutdown_complete is False
            finally:
                watchdog.cancel()
                release.set()
                if startup._abandoned_shutdown_steps:
                    await asyncio.wait(set(startup._abandoned_shutdown_steps))

    asyncio.run(run())
