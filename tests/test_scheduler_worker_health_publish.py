"""DB-free lifecycle tests for scheduler worker health publication."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

import miramedia.startup as startup
from miramedia.scheduler_leadership import SchedulerLeadership
from miramedia.scheduler_worker_health import (
    ensure_health_candidate_token,
    finish_scheduler_health_startup,
    publish_running,
    publish_starting_on_leadership,
    publish_terminal_health,
    run_health_publisher,
)


class _FakeSession:
    def __init__(self) -> None:
        self.executed: list[object] = []
        self.committed = False

    async def execute(self, stmt, params=None):
        self.executed.append((stmt, params))
        return MagicMock()

    async def commit(self) -> None:
        self.committed = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


@pytest.fixture
def ctx() -> startup.SchedulerContext:
    return startup.SchedulerContext()


def test_publish_running_skips_without_token(ctx: startup.SchedulerContext) -> None:
    async def _run() -> None:
        await publish_running(ctx)

    asyncio.run(_run())


def test_publish_running_updates_when_token_set(
    ctx: startup.SchedulerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _FakeSession()
    maker = MagicMock(return_value=session)
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.SessionLocalBackground",
        maker,
    )

    async def _run() -> None:
        ctx.health_token = uuid4()
        ctx.task_runtime_task = asyncio.create_task(asyncio.sleep(60))
        await publish_running(ctx)
        ctx.task_runtime_task.cancel()
        try:
            await ctx.task_runtime_task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())
    assert session.committed
    assert session.executed


def test_health_publisher_failure_does_not_stop_workers(
    ctx: startup.SchedulerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _boom(_ctx):
        msg = "db down"
        raise RuntimeError(msg)

    monkeypatch.setattr(
        "miramedia.scheduler_worker_health._heartbeat_transaction",
        _boom,
    )
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.HEARTBEAT_INTERVAL_SECONDS",
        0.01,
    )
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.LEADERSHIP_CHECK_TIMEOUT_SECONDS",
        1.0,
    )

    async def _run() -> None:
        ctx.health_token = uuid4()
        ctx.health_heartbeats_enabled = True
        ctx.task_runtime_task = asyncio.create_task(asyncio.sleep(60))
        task = asyncio.create_task(run_health_publisher(ctx))
        await asyncio.sleep(0.05)
        ctx.health_heartbeats_enabled = False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert not ctx.task_runtime_task.done()
        ctx.task_runtime_task.cancel()

    asyncio.run(_run())


def test_shutdown_awaits_publisher_before_terminal_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    ctx = startup.SchedulerContext()
    ctx.health_token = uuid4()
    ctx.brokers_started = []

    async def slow_publisher() -> None:
        order.append("publisher_start")
        try:
            await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            order.append("publisher_cancelled")
            raise

    async def fake_terminal(_ctx):
        order.append("terminal")

    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.publish_terminal_health",
        fake_terminal,
    )

    async def _run() -> None:
        publisher = asyncio.create_task(slow_publisher())
        ctx.health_publisher_task = publisher
        ctx.health_heartbeats_enabled = True
        await startup._shutdown_scheduler_workers_impl(ctx)

    asyncio.run(_run())
    assert "terminal" in order
    if "publisher_start" in order:
        assert order.index("terminal") > order.index("publisher_start")


def test_record_failure_sets_role_without_async_write(
    ctx: startup.SchedulerContext,
) -> None:
    ctx._scheduler_stopping = False
    worker_task: asyncio.Task[None] | None = None

    async def _finish() -> None:
        nonlocal worker_task
        worker_task = asyncio.create_task(asyncio.sleep(60))
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
        ctx.encode_worker_task = worker_task

    asyncio.run(_finish())
    assert worker_task is not None
    recorded = startup._record_scheduler_worker_failure(
        ctx, {worker_task}, embedded=False
    )
    assert recorded
    assert ctx.health_failed_role == "encode"
    assert ctx.health_stop_reason == "fail_stop"


def test_publish_terminal_respects_started_roles(
    ctx: startup.SchedulerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _FakeSession()
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.SessionLocalBackground",
        MagicMock(return_value=session),
    )
    ctx.health_token = uuid4()
    ctx.health_started_roles = {"tasks"}

    async def _run() -> None:
        await publish_terminal_health(ctx)

    asyncio.run(_run())
    assert session.committed


def test_supervisor_bounds_failed_role_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = startup.SchedulerContext()
    ctx._scheduler_stopping = False

    async def slow_publish(_ctx):
        await asyncio.sleep(10)

    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.publish_failed_role",
        slow_publish,
    )
    monkeypatch.setattr(
        "miramedia.scheduler_leadership.LEADERSHIP_CHECK_TIMEOUT_SECONDS",
        0.05,
    )
    shutdown = AsyncMock()

    async def _run() -> None:
        async def boom() -> None:
            msg = "boom"
            raise RuntimeError(msg)

        ctx.encode_worker_task = asyncio.create_task(boom())
        try:
            await ctx.encode_worker_task
        except RuntimeError:
            pass
        with patch.object(startup, "shutdown_scheduler_workers", shutdown):
            await startup._supervise_scheduler_workers(ctx)

    asyncio.run(_run())
    shutdown.assert_awaited()


def test_nonleader_shutdown_does_not_write_rows(
    ctx: startup.SchedulerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _FakeSession()
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.SessionLocalBackground",
        MagicMock(return_value=session),
    )

    async def _run() -> None:
        await startup._shutdown_scheduler_workers_impl(ctx)

    asyncio.run(_run())
    assert not session.executed


def _leader_ctx(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[startup.SchedulerContext, SchedulerLeadership]:
    ctx = startup.SchedulerContext()
    leadership = SchedulerLeadership(
        connection=MagicMock(name="pinned_connection"),
        is_leader=True,
    )
    ctx.scheduler_leadership = leadership
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.HEARTBEAT_INTERVAL_SECONDS",
        0.01,
    )
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.LEADERSHIP_CHECK_TIMEOUT_SECONDS",
        1.0,
    )
    return ctx, leadership


def test_startup_starts_publisher_before_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, leadership = _leader_ctx(monkeypatch)
    attempts = 0

    async def flaky_confirm(_connection, _candidate):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            msg = "read failed"
            raise RuntimeError(msg)
        return True, 7

    monkeypatch.setattr(
        "miramedia.scheduler_worker_health._try_confirm_or_bump",
        flaky_confirm,
    )

    async def _run() -> None:
        await publish_starting_on_leadership(leadership, ctx)
        assert ctx.health_token is None
        candidate = ensure_health_candidate_token(ctx)
        ctx.loop_task = asyncio.create_task(asyncio.sleep(60))
        await finish_scheduler_health_startup(leadership, ctx)
        assert ctx.health_publisher_task is not None
        deadline = asyncio.get_event_loop().time() + 2.0
        while ctx.health_token is None:
            if asyncio.get_event_loop().time() > deadline:
                msg = "health token not confirmed in time"
                raise AssertionError(msg)
            await asyncio.sleep(0.01)
        assert ctx.health_token == candidate
        assert ctx.health_epoch == 7
        ctx.health_heartbeats_enabled = False
        publisher = ctx.health_publisher_task
        assert publisher is not None
        publisher.cancel()
        try:
            await publisher
        except asyncio.CancelledError:
            pass
        ctx.loop_task.cancel()
        try:
            await ctx.loop_task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())


def test_confirmed_token_skips_pool_heartbeat_on_same_tick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, leadership = _leader_ctx(monkeypatch)
    heartbeats: list[str] = []
    attempts = 0

    async def track_heartbeat(_ctx):
        heartbeats.append("pool")

    monkeypatch.setattr(
        "miramedia.scheduler_worker_health._heartbeat_transaction",
        track_heartbeat,
    )

    confirmed = asyncio.Event()

    async def confirm_and_signal(_connection, _candidate):
        nonlocal attempts
        attempts += 1
        confirmed.set()
        return True, 3

    monkeypatch.setattr(
        "miramedia.scheduler_worker_health._try_confirm_or_bump",
        confirm_and_signal,
    )

    async def _run() -> None:
        assert ctx.health_token is None
        ctx.health_heartbeats_enabled = True
        ctx.scheduler_leadership = leadership
        ctx.loop_task = asyncio.create_task(asyncio.sleep(60))
        task = asyncio.create_task(run_health_publisher(ctx))
        await asyncio.wait_for(confirmed.wait(), timeout=2.0)
        await asyncio.sleep(0)
        assert ctx.health_token is not None
        assert attempts == 1
        assert heartbeats == []
        ctx.health_heartbeats_enabled = False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        ctx.loop_task.cancel()
        try:
            await ctx.loop_task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())
    assert heartbeats == []


def test_bump_without_readback_confirms_on_later_tick_without_second_bump(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, leadership = _leader_ctx(monkeypatch)
    bump_calls = 0

    async def bump_then_fail_readback(_connection, _candidate):
        nonlocal bump_calls
        bump_calls += 1
        if bump_calls == 1:
            return False, None
        return True, 11

    monkeypatch.setattr(
        "miramedia.scheduler_worker_health._try_confirm_or_bump",
        bump_then_fail_readback,
    )

    async def _run() -> None:
        await publish_starting_on_leadership(leadership, ctx)
        assert ctx.health_token is None
        assert bump_calls == 1
        candidate = ensure_health_candidate_token(ctx)
        ctx.loop_task = asyncio.create_task(asyncio.sleep(60))
        await finish_scheduler_health_startup(leadership, ctx)
        deadline = asyncio.get_event_loop().time() + 2.0
        while ctx.health_token is None:
            if asyncio.get_event_loop().time() > deadline:
                msg = "candidate not confirmed"
                raise AssertionError(msg)
            await asyncio.sleep(0.01)
        assert ctx.health_token == candidate
        assert bump_calls == 2
        ctx.health_heartbeats_enabled = False
        publisher = ctx.health_publisher_task
        assert publisher is not None
        publisher.cancel()
        try:
            await publisher
        except asyncio.CancelledError:
            pass
        ctx.loop_task.cancel()
        try:
            await ctx.loop_task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())


def test_retry_times_out_while_io_lock_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, leadership = _leader_ctx(monkeypatch)
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.LEADERSHIP_CHECK_TIMEOUT_SECONDS",
        0.05,
    )
    confirm_calls = 0

    async def slow_confirm(_connection, _candidate):
        nonlocal confirm_calls
        confirm_calls += 1
        return True, 1

    monkeypatch.setattr(
        "miramedia.scheduler_worker_health._try_confirm_or_bump",
        slow_confirm,
    )

    async def _run() -> None:
        async def _hold_lock() -> None:
            async with leadership.io_lock:
                await asyncio.sleep(10)

        holder = asyncio.create_task(_hold_lock())
        await asyncio.sleep(0.02)
        await publish_starting_on_leadership(leadership, ctx)
        holder.cancel()
        try:
            await holder
        except asyncio.CancelledError:
            pass
        assert ctx.health_token is None
        assert confirm_calls == 0
        await publish_starting_on_leadership(leadership, ctx)
        assert ctx.health_token is not None
        assert confirm_calls == 1

    asyncio.run(_run())


def test_shutdown_cancels_retry_blocked_on_io_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, leadership = _leader_ctx(monkeypatch)
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.LEADERSHIP_CHECK_TIMEOUT_SECONDS",
        2.0,
    )

    async def _run() -> None:
        await leadership.io_lock.acquire()
        ctx.health_heartbeats_enabled = True
        publisher = asyncio.create_task(run_health_publisher(ctx))
        await asyncio.sleep(0.03)
        ctx.health_heartbeats_enabled = False
        publisher.cancel()
        try:
            await publisher
        except asyncio.CancelledError:
            pass
        leadership.io_lock.release()
        assert ctx.health_token is None

    asyncio.run(_run())


def test_retry_stops_when_leadership_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, leadership = _leader_ctx(monkeypatch)
    confirm_calls = 0

    async def counting_confirm(_connection, _candidate):
        nonlocal confirm_calls
        confirm_calls += 1
        return True, 2

    monkeypatch.setattr(
        "miramedia.scheduler_worker_health._try_confirm_or_bump",
        counting_confirm,
    )

    async def _run() -> None:
        leadership.is_leader = False
        ctx.health_heartbeats_enabled = True
        task = asyncio.create_task(run_health_publisher(ctx))
        await asyncio.sleep(0.05)
        ctx.health_heartbeats_enabled = False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())
    assert confirm_calls == 0
    assert ctx.health_token is None
