"""DB-free tests for scheduler advisory leadership."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import sys
import types
from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, patch

import pytest

import miramedia.startup as startup
from miramedia.advisory_locks import SCHEDULER_ADVISORY_LOCK_KEY
from miramedia.scheduler_leadership import (
    SchedulerLeadership,
    acquire_scheduler_leadership,
    advisory_lock_halves,
    release_scheduler_leadership,
    run_leadership_monitor,
    verify_scheduler_leadership,
)


class FakeConnection:
    def __init__(
        self,
        *,
        acquired: bool = True,
        fail_unlock: bool = False,
        backend_pid: int = 42,
        holds_lock: bool = True,
    ):
        self.acquired = acquired
        self.fail_unlock = fail_unlock
        self.backend_pid = backend_pid
        self.holds_lock = holds_lock
        self.statements: list[str] = []
        self.invalidated = False
        self.closed = False
        self.in_transaction = False
        self.lock_depth = 0
        self.commit_calls = 0
        self.isolation_level = None

    async def execution_options(self, **kwargs):
        self.isolation_level = kwargs.get("isolation_level")
        return self

    def _note_statement(self) -> None:
        if self.isolation_level != "AUTOCOMMIT":
            self.in_transaction = True

    async def scalar(self, statement, _params=None):
        sql = str(statement)
        self.statements.append(sql)
        self._note_statement()
        if "pg_try_advisory_lock" in sql:
            if self.acquired:
                self.lock_depth += 1
                return True
            return False
        if "pg_backend_pid" in sql:
            return self.backend_pid
        if "pg_advisory_unlock" in sql:
            if self.fail_unlock:
                msg = "unlock failed"
                raise RuntimeError(msg)
            self.lock_depth = max(0, self.lock_depth - 1)
            return True
        if "pg_locks" in sql:
            return self.holds_lock
        raise AssertionError(sql)

    async def commit(self) -> None:
        self.commit_calls += 1
        self.in_transaction = False

    async def invalidate(self) -> None:
        self.invalidated = True

    async def close(self) -> None:
        self.closed = True
        self.in_transaction = False


class FakeEngine:
    def __init__(self, connection: FakeConnection):
        self.connection = connection

    async def connect(self):
        return self.connection


def test_advisory_lock_halves_match_postgresql_split() -> None:
    classid, objid = advisory_lock_halves(SCHEDULER_ADVISORY_LOCK_KEY)
    assert classid == SCHEDULER_ADVISORY_LOCK_KEY >> 32
    assert objid == SCHEDULER_ADVISORY_LOCK_KEY & 0xFFFFFFFF


def test_acquire_uses_autocommit_and_leaves_no_open_transaction() -> None:
    connection = FakeConnection()
    with patch(
        "miramedia.scheduler_leadership.database.get_engine",
        return_value=FakeEngine(connection),
    ):

        async def run() -> None:
            leadership = await acquire_scheduler_leadership()
            assert leadership.is_leader
            assert leadership.connection is connection
            assert leadership.backend_pid == 42
            assert connection.isolation_level == "AUTOCOMMIT"
            assert connection.commit_calls == 0
            assert not connection.in_transaction
            assert connection.lock_depth == 1

        asyncio.run(run())


def test_acquire_contended_closes_without_unlock() -> None:
    connection = FakeConnection(acquired=False)
    with patch(
        "miramedia.scheduler_leadership.database.get_engine",
        return_value=FakeEngine(connection),
    ):

        async def run() -> None:
            leadership = await acquire_scheduler_leadership()
            assert not leadership.is_leader
            assert leadership.connection is None

        asyncio.run(run())
    assert connection.closed
    assert not any("advisory_unlock" in sql for sql in connection.statements)


def test_acquire_exception_invalidates_when_lock_may_have_succeeded() -> None:
    connection = FakeConnection()

    async def failing_scalar(statement, _params=None):
        sql = str(statement)
        connection.statements.append(sql)
        if "pg_try_advisory_lock" in sql:
            connection.lock_depth += 1
            msg = "connection dropped"
            raise RuntimeError(msg)

    connection.scalar = failing_scalar  # type: ignore[method-assign]
    with patch(
        "miramedia.scheduler_leadership.database.get_engine",
        return_value=FakeEngine(connection),
    ):

        async def run() -> None:
            with pytest.raises(RuntimeError, match="connection dropped"):
                await acquire_scheduler_leadership()

        asyncio.run(run())
    assert connection.invalidated
    assert connection.closed


def test_acquire_cancellation_during_lock_invalidates_and_closes() -> None:
    connection = FakeConnection()
    lock_started = asyncio.Event()
    release_lock_wait = asyncio.Event()

    async def slow_scalar(statement, _params=None):
        sql = str(statement)
        connection.statements.append(sql)
        connection._note_statement()
        if "pg_try_advisory_lock" in sql:
            connection.lock_depth += 1
            lock_started.set()
            await release_lock_wait.wait()
            return True
        if "pg_backend_pid" in sql:
            return connection.backend_pid
        raise AssertionError(sql)

    connection.scalar = slow_scalar  # type: ignore[method-assign]
    with patch(
        "miramedia.scheduler_leadership.database.get_engine",
        return_value=FakeEngine(connection),
    ):

        async def run() -> None:
            task = asyncio.create_task(acquire_scheduler_leadership())
            await lock_started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(run())
    assert connection.invalidated
    assert connection.closed


def test_release_unlock_failure_invalidates() -> None:
    connection = FakeConnection(fail_unlock=True)
    leadership = SchedulerLeadership(
        connection=connection, is_leader=True, backend_pid=42
    )

    async def run() -> None:
        await release_scheduler_leadership(leadership)

    asyncio.run(run())
    assert connection.invalidated
    assert connection.closed


def test_verify_does_not_stack_advisory_locks() -> None:
    connection = FakeConnection()
    connection.isolation_level = "AUTOCOMMIT"
    leadership = SchedulerLeadership(
        connection=connection, is_leader=True, backend_pid=42
    )

    async def run() -> None:
        assert await verify_scheduler_leadership(leadership)
        assert await verify_scheduler_leadership(leadership)

    asyncio.run(run())
    try_locks = [s for s in connection.statements if "try_advisory_lock" in s]
    assert not try_locks
    assert not connection.in_transaction


def test_verify_rejects_changed_backend_pid() -> None:
    connection = FakeConnection(backend_pid=99)
    leadership = SchedulerLeadership(
        connection=connection, is_leader=True, backend_pid=42
    )

    async def run() -> None:
        assert not await verify_scheduler_leadership(leadership)

    asyncio.run(run())


def test_monitor_invokes_on_lost_when_verification_fails() -> None:
    leadership = SchedulerLeadership(connection=None, is_leader=True, backend_pid=42)
    lost = asyncio.Event()

    async def on_lost() -> None:
        lost.set()

    async def instant_wait(_seconds: float) -> None:
        return

    async def fake_verify(_leadership: SchedulerLeadership) -> bool:
        return False

    async def run() -> None:
        with patch(
            "miramedia.scheduler_leadership.verify_scheduler_leadership",
            fake_verify,
        ):
            await run_leadership_monitor(
                leadership,
                on_lost,
                check_interval=0.01,
                check_timeout=1.0,
                wait=instant_wait,
            )

    asyncio.run(run())
    assert lost.is_set()


def test_leadership_loss_stops_scheduler_tasks_embedded() -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        ctx.encode_worker_stop = asyncio.Event()

        async def encode_worker() -> None:
            await ctx.encode_worker_stop.wait()

        encode_task = asyncio.create_task(encode_worker())
        ctx.encode_worker_task = encode_task
        ctx.task_runtime_stop = asyncio.Event()

        async def runtime(stop: asyncio.Event) -> None:
            await stop.wait()

        ctx.task_runtime_task = asyncio.create_task(runtime(ctx.task_runtime_stop))

        await startup.handle_scheduler_leadership_lost(ctx, embedded=True)

        assert ctx._scheduler_stopped
        assert encode_task.done()
        assert ctx.task_runtime_stop.is_set()
        assert ctx.task_runtime_task.done()

    asyncio.run(run())


def test_shutdown_scheduler_workers_is_idempotent() -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        ctx.encode_worker_stop = asyncio.Event()
        await startup.shutdown_scheduler_workers(ctx)
        await startup.shutdown_scheduler_workers(ctx)
        assert ctx._scheduler_workers_shutdown

    asyncio.run(run())


def test_shutdown_scheduler_workers_signals_runtime_before_encode_await() -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        ctx.encode_worker_stop = asyncio.Event()
        ctx.task_runtime_stop = asyncio.Event()
        encode_started = asyncio.Event()

        async def blocked_encode() -> None:
            encode_started.set()
            await asyncio.Event().wait()

        ctx.encode_worker_task = asyncio.create_task(blocked_encode())
        await encode_started.wait()

        shutdown_task = asyncio.create_task(startup.shutdown_scheduler_workers(ctx))
        for _ in range(50):
            if ctx.task_runtime_stop.is_set() and ctx.encode_worker_stop.is_set():
                break
            await asyncio.sleep(0)
        assert ctx.task_runtime_stop.is_set()
        assert ctx.encode_worker_stop.is_set()
        assert not shutdown_task.done()
        ctx.encode_worker_task.cancel()
        try:
            await ctx.encode_worker_task
        except asyncio.CancelledError:
            pass
        await shutdown_task

    asyncio.run(run())


def test_shutdown_scheduler_workers_awaits_encode_before_lock_release() -> None:
    order: list[str] = []

    async def run() -> None:
        ctx = startup.SchedulerContext()
        ctx.encode_worker_stop = asyncio.Event()

        async def slow_encode() -> None:
            try:
                await asyncio.sleep(0.05)
            finally:
                order.append("encode_done")

        ctx.encode_worker_task = asyncio.create_task(slow_encode())
        connection = FakeConnection()
        ctx.scheduler_leadership = SchedulerLeadership(
            connection=connection, is_leader=True, backend_pid=42
        )

        async def track_release(leadership: SchedulerLeadership) -> None:
            order.append("release")
            await release_scheduler_leadership(leadership)

        with patch(
            "miramedia.scheduler_leadership.release_scheduler_leadership",
            side_effect=track_release,
        ):
            ctx.encode_worker_stop.set()
            await startup.shutdown_scheduler_workers(ctx)

        assert order == ["encode_done", "release"]

    asyncio.run(run())


def test_run_joins_monitor_when_workers_finish_before_lost_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    import miramedia.scheduler_entrypoint as entrypoint
    import miramedia.startup as startup_mod

    main_stub = types.ModuleType("miramedia.main")
    main_stub.app = object()
    monkeypatch.setitem(sys.modules, "miramedia.main", main_stub)

    tail_before_lost = asyncio.Event()
    release_tail = asyncio.Event()
    monitor_tasks: list[asyncio.Task[object]] = []

    real_shutdown = startup_mod.shutdown_scheduler_workers

    async def handle_with_tail(
        ctx: startup_mod.SchedulerContext, *, embedded: bool
    ) -> None:
        assert embedded is False
        await real_shutdown(ctx)
        tail_before_lost.set()
        await release_tail.wait()

    async def fake_runtime(stop: asyncio.Event) -> None:
        await stop.wait()

    async def fake_encode(stop: asyncio.Event) -> None:
        await stop.wait()

    async def fake_encode_preview(stop: asyncio.Event) -> None:
        await stop.wait()

    async def fake_start_postgres_event_bridge() -> bool:
        return False

    async def fake_start_notification_delivery_health() -> None:
        return None

    async def fake_start_committed_settings_runtime() -> None:
        return None

    async def fake_shutdown_scheduler_settings_runtime(**_kwargs: object) -> None:
        return None

    def patched_start_monitor(
        ctx: startup_mod.SchedulerContext, *, on_lost=None
    ) -> None:
        async def runner() -> None:
            if on_lost is not None:
                await on_lost()

        task = asyncio.create_task(runner())
        ctx.leadership_monitor_task = task
        monitor_tasks.append(task)

    monkeypatch.setattr("miramedia.database.init_engine", lambda *_a, **_k: None)
    monkeypatch.setattr("miramedia.logging.attach_db_handler", lambda: None)
    monkeypatch.setattr(
        "miramedia.scheduler_leadership.acquire_scheduler_leadership",
        AsyncMock(
            return_value=SchedulerLeadership(
                connection=None, is_leader=True, backend_pid=1
            )
        ),
    )
    monkeypatch.setattr(
        "miramedia.startup.handle_scheduler_leadership_lost", handle_with_tail
    )
    monkeypatch.setattr("miramedia.startup.run_task_runtime", fake_runtime)
    monkeypatch.setattr("miramedia.encode.worker.run_encode_worker_loop", fake_encode)
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.run_encode_preview_loop",
        fake_encode_preview,
    )
    monkeypatch.setattr(
        "miramedia.startup.start_notification_delivery_health",
        fake_start_notification_delivery_health,
    )
    monkeypatch.setattr(
        "miramedia.startup.start_postgres_event_bridge",
        fake_start_postgres_event_bridge,
    )
    monkeypatch.setattr(
        "miramedia.startup.start_committed_settings_runtime",
        fake_start_committed_settings_runtime,
    )
    monkeypatch.setattr(
        "miramedia.startup.shutdown_scheduler_settings_runtime",
        fake_shutdown_scheduler_settings_runtime,
    )
    monkeypatch.setattr(
        "miramedia.config.MiraMediaConfig",
        lambda: type("Cfg", (), {"database": object()})(),
    )
    monkeypatch.setattr(
        "miramedia.startup.start_scheduler_leadership_monitor", patched_start_monitor
    )

    async def run() -> None:
        entry_task = asyncio.create_task(entrypoint._run())
        tail_task = asyncio.create_task(tail_before_lost.wait())
        test_owned: list[asyncio.Task[object]] = [entry_task, tail_task]
        try:
            done, _pending = await asyncio.wait_for(
                asyncio.wait(
                    {entry_task, tail_task},
                    return_when=asyncio.FIRST_COMPLETED,
                ),
                timeout=5.0,
            )
            if entry_task in done:
                if entry_task.cancelled():
                    msg = "entrypoint cancelled before monitor tail"
                    raise AssertionError(msg)
                exc = entry_task.exception()
                if exc is not None:
                    raise exc
                early_code = entry_task.result()
                msg = f"entrypoint exited before monitor tail (code={early_code})"
                raise AssertionError(msg)
            assert tail_task in done
            assert not entry_task.done()
            release_tail.set()
            code = await asyncio.wait_for(entry_task, timeout=5.0)
            assert code == 1
            assert monitor_tasks
            assert not monitor_tasks[0].cancelled()
        finally:
            release_tail.set()
            for task in test_owned:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*test_owned, return_exceptions=True)

    asyncio.run(run())


def test_backend_start_cancellation_reaps_process(tmp_path, monkeypatch) -> None:
    from uuid import uuid4

    from miramedia.encode.backends.abstract_encode_backend import EncodeWork
    from miramedia.encode.backends.native import NativeEncodeBackend

    source = tmp_path / "source.mkv"
    source.write_bytes(b"src")
    working = tmp_path / "out.mkv"
    working.write_bytes(b"")

    class FakeProcess:
        returncode = None
        stderr = None

        def terminate(self) -> None:
            self.returncode = -15

        async def wait(self) -> int:
            self.returncode = 0
            return 0

    process = FakeProcess()
    monkeypatch.setattr(
        asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=process),
    )
    real_create_task = asyncio.create_task
    task_calls = 0

    def cancel_on_reader_task(coro):
        nonlocal task_calls
        task_calls += 1
        if task_calls == 1:
            coro.close()
            raise asyncio.CancelledError
        return real_create_task(coro)

    monkeypatch.setattr(asyncio, "create_task", cancel_on_reader_task)

    backend = NativeEncodeBackend(executable="/bin/echo")
    work = EncodeWork(
        uuid4(),
        source,
        working,
        {
            "target_video_codec": "h264",
            "preset": "medium",
            "crf": 20,
            "target_container": "mp4",
        },
        1080,
        1000,
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(backend.start(work))
    assert process.returncode is not None


def _park_scheduler_workers(
    ctx: startup.SchedulerContext,
    *,
    preview: Callable[[], Awaitable[None]] | None = None,
    encode: Callable[[], Awaitable[None]] | None = None,
    runtime: Callable[[], Awaitable[None]] | None = None,
) -> None:
    ctx.task_runtime_stop = asyncio.Event()
    ctx.encode_worker_stop = asyncio.Event()
    ctx.encode_preview_worker_stop = asyncio.Event()

    async def wait_until(event: asyncio.Event) -> None:
        await event.wait()

    if runtime is None:
        ctx.task_runtime_task = asyncio.create_task(wait_until(ctx.task_runtime_stop))
    else:
        ctx.task_runtime_task = asyncio.create_task(runtime())
    if encode is None:
        ctx.encode_worker_task = asyncio.create_task(wait_until(ctx.encode_worker_stop))
    else:
        ctx.encode_worker_task = asyncio.create_task(encode())
    if preview is None:
        ctx.encode_preview_worker_task = asyncio.create_task(
            wait_until(ctx.encode_preview_worker_stop)
        )
    else:
        ctx.encode_preview_worker_task = asyncio.create_task(preview())


def test_expected_shutdown_is_not_a_worker_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        _park_scheduler_workers(ctx)
        ctx.supervisor_task = asyncio.create_task(
            startup._supervise_scheduler_workers(ctx)
        )
        with caplog.at_level(logging.ERROR):
            await startup.shutdown_scheduler_workers(ctx)
        assert ctx.supervisor_task.done()
        assert not ctx.supervisor_task.cancelled()
        assert ctx.encode_worker_task is not None
        assert ctx.encode_worker_task.done()
        assert not ctx.encode_worker_task.cancelled()
        assert "unexpectedly" not in caplog.text

    asyncio.run(run())


def test_startup_kick_completion_is_not_a_worker_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        _park_scheduler_workers(ctx)

        async def kick() -> None:
            return None

        ctx.startup_kick_task = asyncio.create_task(kick())
        ctx.supervisor_task = asyncio.create_task(
            startup._supervise_scheduler_workers(ctx)
        )
        await ctx.startup_kick_task
        assert not ctx.supervisor_task.done()
        assert ctx._scheduler_workers_shutdown is False
        with caplog.at_level(logging.ERROR):
            await startup.shutdown_scheduler_workers(ctx)
        assert ctx.supervisor_task.done()
        assert "unexpectedly" not in caplog.text

    asyncio.run(run())


def test_supervisor_stops_work_when_preview_exits(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()

        async def preview_fails() -> None:
            msg = "maintenance failed"
            raise RuntimeError(msg)

        _park_scheduler_workers(ctx, preview=preview_fails)

        async def subscriber() -> None:
            await asyncio.Event().wait()

        subscriber_task = asyncio.create_task(subscriber())
        startup._startup_tasks.add(subscriber_task)
        subscriber_task.add_done_callback(startup._startup_tasks.discard)
        ctx.supervisor_task = asyncio.create_task(
            startup._supervise_scheduler_workers(ctx)
        )
        try:
            with caplog.at_level(logging.ERROR):
                await asyncio.wait_for(ctx.supervisor_task, timeout=2)
            assert ctx._scheduler_workers_shutdown
            assert ctx.task_runtime_task is not None
            assert ctx.task_runtime_task.done()
            assert ctx.encode_worker_task is not None
            assert ctx.encode_worker_task.done()
            assert not ctx.encode_worker_task.cancelled()
            assert not subscriber_task.done()
            assert "preview worker" in caplog.text
            assert "RuntimeError" in caplog.text
            assert "API remains available" in caplog.text
        finally:
            if not subscriber_task.done():
                subscriber_task.cancel()
                await asyncio.gather(subscriber_task, return_exceptions=True)
            startup._startup_tasks.discard(subscriber_task)

    asyncio.run(run())


def test_cleanup_logs_worker_class_without_exception_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    marker = "SELECT secret_marker FROM pg_authid"

    async def run() -> None:
        ctx = startup.SchedulerContext()

        async def encode() -> None:
            raise RuntimeError(marker)

        async def kick() -> None:
            raise RuntimeError(marker)

        _park_scheduler_workers(ctx, encode=encode)
        ctx.startup_kick_task = asyncio.create_task(kick())
        assert ctx.encode_worker_task is not None
        await asyncio.wait({ctx.encode_worker_task, ctx.startup_kick_task})
        with caplog.at_level(logging.DEBUG):
            await startup.shutdown_scheduler_workers(ctx)
        assert marker not in caplog.text
        for record in caplog.records:
            assert marker not in record.getMessage()
            if record.exc_info is not None and record.exc_info[1] is not None:
                assert marker not in str(record.exc_info[1])
        assert "RuntimeError" in caplog.text
        assert "encode worker" in caplog.text
        assert "startup kick" in caplog.text
        assert "was never retrieved" not in caplog.text

    asyncio.run(run())


def test_cancelled_worker_is_scheduler_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        _park_scheduler_workers(ctx)
        ctx.supervisor_task = asyncio.create_task(
            startup._supervise_scheduler_workers(ctx)
        )
        assert ctx.encode_worker_task is not None
        ctx.encode_worker_task.cancel()
        with caplog.at_level(logging.ERROR):
            await asyncio.wait_for(ctx.supervisor_task, timeout=2)
        assert "encode worker" in caplog.text
        assert "cancelled" in caplog.text
        assert ctx._scheduler_workers_shutdown

    asyncio.run(run())


def test_leadership_monitor_shutdown_has_no_wait_cycle(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        _park_scheduler_workers(ctx)
        ctx.supervisor_task = asyncio.create_task(
            startup._supervise_scheduler_workers(ctx)
        )

        async def monitor() -> None:
            await startup.handle_scheduler_leadership_lost(ctx, embedded=True)

        ctx.leadership_monitor_task = asyncio.create_task(monitor())
        with caplog.at_level(logging.ERROR):
            await asyncio.wait_for(ctx.leadership_monitor_task, timeout=2)
            await asyncio.wait_for(ctx.supervisor_task, timeout=2)
        assert not ctx.leadership_monitor_task.cancelled()
        assert ctx._scheduler_workers_shutdown
        assert ctx.encode_worker_task is not None
        assert not ctx.encode_worker_task.cancelled()
        assert "unexpectedly" not in caplog.text

    asyncio.run(run())


def test_api_shutdown_joins_supervisor() -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        _park_scheduler_workers(ctx)
        ctx.supervisor_task = asyncio.create_task(
            startup._supervise_scheduler_workers(ctx)
        )
        await asyncio.wait_for(startup.shutdown_startup(ctx), timeout=2)
        assert ctx.supervisor_task.done()
        assert not ctx.supervisor_task.cancelled()
        assert ctx._scheduler_workers_shutdown

    asyncio.run(run())


def test_concurrent_shutdown_callers_share_one_cleanup() -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        encode_ready = asyncio.Event()
        release_encode = asyncio.Event()
        runtime_exits = 0

        async def encode() -> None:
            assert ctx.encode_worker_stop is not None
            await ctx.encode_worker_stop.wait()
            encode_ready.set()
            await release_encode.wait()

        async def runtime() -> None:
            nonlocal runtime_exits
            assert ctx.task_runtime_stop is not None
            await ctx.task_runtime_stop.wait()
            runtime_exits += 1

        _park_scheduler_workers(ctx, encode=encode, runtime=runtime)
        connection = FakeConnection()
        ctx.scheduler_leadership = SchedulerLeadership(
            connection=connection, is_leader=True, backend_pid=42
        )
        first = asyncio.create_task(startup.shutdown_scheduler_workers(ctx))
        await asyncio.wait_for(encode_ready.wait(), timeout=2)
        second = asyncio.create_task(startup.shutdown_scheduler_workers(ctx))
        await asyncio.sleep(0)
        assert not first.done()
        assert not second.done()
        release_encode.set()
        await asyncio.wait_for(asyncio.gather(first, second), timeout=2)
        assert runtime_exits == 1
        assert ctx.task_runtime_task is not None
        assert ctx.task_runtime_task.done()
        assert connection.lock_depth == 0
        assert connection.closed

    asyncio.run(run())


def test_cancelled_shutdown_caller_drains_shared_cleanup() -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        encode_ready = asyncio.Event()
        release_encode = asyncio.Event()

        async def encode() -> None:
            assert ctx.encode_worker_stop is not None
            await ctx.encode_worker_stop.wait()
            encode_ready.set()
            await release_encode.wait()

        _park_scheduler_workers(ctx, encode=encode)
        caller = asyncio.create_task(startup.shutdown_scheduler_workers(ctx))
        await asyncio.wait_for(encode_ready.wait(), timeout=2)
        caller.cancel()
        await asyncio.sleep(0)
        assert not caller.done()
        release_encode.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(caller, timeout=2)
        assert ctx._scheduler_workers_shutdown
        assert ctx.encode_worker_task is not None
        assert ctx.encode_worker_task.done()
        assert not ctx.encode_worker_task.cancelled()

    asyncio.run(run())


def test_mixed_shutdown_callers_have_no_wait_cycle() -> None:
    async def run() -> None:
        ctx = startup.SchedulerContext()
        encode_ready = asyncio.Event()
        release_encode = asyncio.Event()
        runtime_exits = 0

        async def encode() -> None:
            assert ctx.encode_worker_stop is not None
            await ctx.encode_worker_stop.wait()
            encode_ready.set()
            await release_encode.wait()

        async def runtime() -> None:
            nonlocal runtime_exits
            assert ctx.task_runtime_stop is not None
            await ctx.task_runtime_stop.wait()
            runtime_exits += 1

        _park_scheduler_workers(ctx, encode=encode, runtime=runtime)
        ctx.supervisor_task = asyncio.create_task(
            startup._supervise_scheduler_workers(ctx)
        )

        async def monitor() -> None:
            await startup.handle_scheduler_leadership_lost(ctx, embedded=True)

        ctx.leadership_monitor_task = asyncio.create_task(monitor())
        api = asyncio.create_task(startup.shutdown_scheduler_workers(ctx))
        await asyncio.wait_for(encode_ready.wait(), timeout=2)
        api.cancel()
        api_two = asyncio.create_task(startup.shutdown_scheduler_workers(ctx))
        release_encode.set()
        await asyncio.wait_for(ctx.leadership_monitor_task, timeout=2)
        await asyncio.wait_for(ctx.supervisor_task, timeout=2)
        await asyncio.wait_for(api_two, timeout=2)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(api, timeout=2)
        assert runtime_exits == 1
        assert not ctx.leadership_monitor_task.cancelled()
        assert ctx.encode_worker_task is not None
        assert not ctx.encode_worker_task.cancelled()

    asyncio.run(run())


class _DedicatedObs:
    def __init__(self) -> None:
        self.order: list[str] = []
        self.encode_cancelled = False
        self.runtime_stops = 0


def _patch_dedicated_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
    obs: _DedicatedObs,
    *,
    failing_slot: str | None,
    fail_mode: str,
    monitor_mode: str,
) -> None:
    main_stub = types.ModuleType("miramedia.main")
    main_stub.app = object()
    monkeypatch.setitem(sys.modules, "miramedia.main", main_stub)

    async def fake_runtime(stop: asyncio.Event) -> None:
        if failing_slot == "task runtime":
            if fail_mode == "raise":
                msg = "task runtime failed"
                raise RuntimeError(msg)
            return
        await stop.wait()
        obs.runtime_stops += 1

    def fake_encode(stop: asyncio.Event) -> Awaitable[None]:
        if failing_slot == "encode startup":
            msg = "encode startup failed"
            raise RuntimeError(msg)

        async def _run() -> None:
            if failing_slot == "encode worker":
                if fail_mode == "raise":
                    msg = "encode failed"
                    raise RuntimeError(msg)
                return
            try:
                await stop.wait()
            except asyncio.CancelledError:
                obs.encode_cancelled = True
                raise
            obs.order.append("encode_done")

        return _run()

    async def fake_encode_preview(stop: asyncio.Event) -> None:
        if failing_slot == "preview worker":
            if fail_mode == "raise":
                msg = "maintenance failed"
                raise RuntimeError(msg)
            return
        await stop.wait()

    async def track_release(leadership: SchedulerLeadership) -> None:
        obs.order.append("release")
        await release_scheduler_leadership(leadership)

    def patched_start_monitor(ctx: startup.SchedulerContext, *, on_lost=None) -> None:
        async def runner() -> None:
            if monitor_mode == "lose" and on_lost is not None:
                await on_lost()
                return
            await asyncio.Event().wait()

        ctx.leadership_monitor_task = asyncio.create_task(runner())

    monkeypatch.setattr("miramedia.database.init_engine", lambda *_a, **_k: None)
    monkeypatch.setattr("miramedia.logging.attach_db_handler", lambda: None)
    monkeypatch.setattr(
        "miramedia.scheduler_leadership.acquire_scheduler_leadership",
        AsyncMock(
            return_value=SchedulerLeadership(
                connection=FakeConnection(), is_leader=True, backend_pid=1
            )
        ),
    )
    monkeypatch.setattr("miramedia.startup.run_task_runtime", fake_runtime)
    monkeypatch.setattr("miramedia.encode.worker.run_encode_worker_loop", fake_encode)
    monkeypatch.setattr(
        "miramedia.encode.preview_worker.run_encode_preview_loop",
        fake_encode_preview,
    )
    monkeypatch.setattr(
        "miramedia.startup.start_notification_delivery_health",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "miramedia.startup.start_postgres_event_bridge",
        AsyncMock(return_value=False),
    )
    monkeypatch.setattr(
        "miramedia.startup.start_committed_settings_runtime",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "miramedia.startup.shutdown_scheduler_settings_runtime",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "miramedia.config.MiraMediaConfig",
        lambda: type("Cfg", (), {"database": object()})(),
    )
    monkeypatch.setattr(
        "miramedia.startup.start_scheduler_leadership_monitor",
        patched_start_monitor,
    )
    monkeypatch.setattr(
        "miramedia.scheduler_leadership.release_scheduler_leadership",
        track_release,
    )


@pytest.mark.parametrize(
    "failing_slot",
    [
        "task runtime",
        "encode worker",
        "preview worker",
    ],
)
def test_dedicated_worker_exception_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failing_slot: str,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    obs = _DedicatedObs()
    _patch_dedicated_entrypoint(
        monkeypatch,
        obs,
        failing_slot=failing_slot,
        fail_mode="raise",
        monitor_mode="idle",
    )

    async def run() -> None:
        with caplog.at_level(logging.ERROR):
            code = await asyncio.wait_for(entrypoint._run(), timeout=5)
        assert code == 1
        assert failing_slot in caplog.text
        assert "RuntimeError" in caplog.text
        # The runtime was stopped by the shared cleanup unless it was the failure.
        assert obs.runtime_stops == (0 if failing_slot == "task runtime" else 1)
        assert obs.encode_cancelled is False
        if failing_slot != "encode worker":
            assert obs.order.index("encode_done") < obs.order.index("release")

    asyncio.run(run())


def test_dedicated_worker_return_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    obs = _DedicatedObs()
    _patch_dedicated_entrypoint(
        monkeypatch,
        obs,
        failing_slot="preview worker",
        fail_mode="return",
        monitor_mode="idle",
    )

    async def run() -> None:
        with caplog.at_level(logging.ERROR):
            code = await asyncio.wait_for(entrypoint._run(), timeout=5)
        assert code == 1
        assert "preview worker" in caplog.text
        assert "returned" in caplog.text
        assert obs.encode_cancelled is False
        assert obs.order.index("encode_done") < obs.order.index("release")

    asyncio.run(run())


def test_dedicated_leadership_loss_is_not_a_worker_failure(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    obs = _DedicatedObs()
    _patch_dedicated_entrypoint(
        monkeypatch,
        obs,
        failing_slot=None,
        fail_mode="raise",
        monitor_mode="lose",
    )

    async def run() -> None:
        with caplog.at_level(logging.ERROR):
            code = await asyncio.wait_for(entrypoint._run(), timeout=5)
        assert code == 1
        assert "unexpectedly" not in caplog.text
        assert obs.encode_cancelled is False
        assert obs.order.index("encode_done") < obs.order.index("release")
        assert obs.runtime_stops == 1

    asyncio.run(run())


def test_dedicated_leadership_loss_racing_worker_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    obs = _DedicatedObs()
    _patch_dedicated_entrypoint(
        monkeypatch,
        obs,
        failing_slot="preview worker",
        fail_mode="return",
        monitor_mode="lose",
    )

    async def run() -> None:
        code = await asyncio.wait_for(entrypoint._run(), timeout=5)
        assert code == 1
        assert obs.runtime_stops == 1
        assert obs.encode_cancelled is False

    asyncio.run(run())


def test_dedicated_startup_failure_before_full_worker_set(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    obs = _DedicatedObs()
    _patch_dedicated_entrypoint(
        monkeypatch,
        obs,
        failing_slot="encode startup",
        fail_mode="raise",
        monitor_mode="idle",
    )

    async def run() -> None:
        with caplog.at_level(logging.ERROR):
            code = await asyncio.wait_for(entrypoint._run(), timeout=5)
        assert code == 1
        assert "unexpectedly" not in caplog.text
        assert obs.runtime_stops == 1

    asyncio.run(run())


def test_operator_stop_does_not_mask_worker_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from unittest.mock import AsyncMock, patch

    import miramedia.scheduler_entrypoint as entrypoint
    import miramedia.startup as startup

    leak = "operator-stop-leak-xyzzy"

    async def failing_encode() -> None:
        raise RuntimeError(leak)

    async def run() -> int:
        ctx = startup.SchedulerContext()
        ctx.encode_worker_task = asyncio.create_task(failing_encode())
        try:
            await ctx.encode_worker_task
        except RuntimeError:
            pass
        operator_stop = asyncio.Event()
        operator_stop.set()
        wait_operator = asyncio.create_task(operator_stop.wait())
        wait_lost = asyncio.create_task(asyncio.Event().wait())
        with patch.object(
            startup,
            "shutdown_scheduler_workers",
            AsyncMock(return_value=None),
        ):
            return await entrypoint._join_after_first_scheduler_wait(
                ctx,
                exit_code=0,
                wait_lost=wait_lost,
                wait_operator=wait_operator,
                done={ctx.encode_worker_task, wait_operator},
            )

    with caplog.at_level(logging.ERROR):
        code = asyncio.run(run())
    assert code == 1
    assert leak not in caplog.text
    assert "encode worker" in caplog.text
    assert "RuntimeError" in caplog.text


def test_a_standby_takes_over_and_gets_the_lock_back_after_a_loss(monkeypatch) -> None:
    free = SchedulerLeadership(connection=None, is_leader=True, backend_pid=1)
    held = SchedulerLeadership(connection=None, is_leader=False)
    answers = [held, OSError("database restart"), held, free, free]
    runs: list[startup.SchedulerContext] = []
    lose = asyncio.Event()
    leading = asyncio.Event()

    async def acquire() -> SchedulerLeadership:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return dataclasses.replace(answer)

    async def start_workers(ctx: startup.SchedulerContext) -> None:
        assert not ctx._scheduler_stopped
        assert not ctx._scheduler_workers_shutdown
        runs.append(ctx)
        leading.set()

    async def monitor(_leadership: SchedulerLeadership, on_lost) -> None:
        await lose.wait()
        lose.clear()
        await on_lost()

    monkeypatch.setattr(
        "miramedia.scheduler_leadership.acquire_scheduler_leadership", acquire
    )
    monkeypatch.setattr(
        "miramedia.scheduler_leadership.run_leadership_monitor", monitor
    )
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.publish_starting_on_leadership", AsyncMock()
    )
    monkeypatch.setattr(startup, "start_scheduler_workers", start_workers)
    monkeypatch.setattr(startup, "LEADERSHIP_RETRY_SECONDS", 0)

    async def run() -> None:
        ctx = startup.SchedulerContext()
        lost = await startup.lead_embedded_scheduler(ctx)
        assert lost is None
        startup.keep_leading(ctx, lost)
        await asyncio.wait_for(leading.wait(), 5)
        assert not answers[1:]
        leading.clear()
        lose.set()
        await asyncio.wait_for(leading.wait(), 5)
        assert len(runs) == 2
        assert ctx.standby_task is not None
        ctx.standby_task.cancel()
        await startup.shutdown_scheduler_workers(ctx)

    asyncio.run(run())
