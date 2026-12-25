"""Owned work settles before caller cancellation propagates."""

from __future__ import annotations

import asyncio

import anyio
import pytest

from miramedia import owned_tasks
from miramedia.owned_tasks import wait_owned


def _owned_work(
    *, error: Exception | None = None
) -> tuple[asyncio.Task[str], asyncio.Event]:
    release = asyncio.Event()

    async def work() -> str:
        await release.wait()
        if error is not None:
            raise error
        return "done"

    return asyncio.create_task(work()), release


async def _turns() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


def test_returns_work_result() -> None:
    async def run() -> None:
        work, release = _owned_work()
        release.set()
        assert await wait_owned(work) == "done"

    asyncio.run(run())


def test_raises_work_error() -> None:
    async def run() -> None:
        error = OSError("disk failed")
        work, release = _owned_work(error=error)
        release.set()
        with pytest.raises(OSError, match="disk failed") as exc_info:
            await wait_owned(work)
        assert exc_info.value is error

    asyncio.run(run())


def test_caller_cancelled_once_raises_original_after_work_settles() -> None:
    async def run() -> None:
        work, release = _owned_work()
        waiter = asyncio.create_task(wait_owned(work))
        await _turns()
        waiter.cancel("stop")
        await _turns()
        assert not waiter.done()
        release.set()
        with pytest.raises(asyncio.CancelledError) as exc_info:
            await waiter
        assert exc_info.value.args == ("stop",)
        assert work.result() == "done"

    asyncio.run(run())


def test_caller_cancelled_repeatedly_raises_first_cancellation() -> None:
    async def run() -> None:
        work, release = _owned_work()
        waiter = asyncio.create_task(wait_owned(work))
        await _turns()
        waiter.cancel("first")
        await _turns()
        waiter.cancel("second")
        await _turns()
        assert not waiter.done()
        release.set()
        with pytest.raises(asyncio.CancelledError) as exc_info:
            await waiter
        assert exc_info.value.args == ("first",)
        assert work.result() == "done"

    asyncio.run(run())


def test_work_error_during_cancellation_is_cause() -> None:
    async def run() -> None:
        error = OSError("disk failed")
        work, release = _owned_work(error=error)
        waiter = asyncio.create_task(wait_owned(work))
        await _turns()
        waiter.cancel("stop")
        await _turns()
        release.set()
        with pytest.raises(asyncio.CancelledError) as exc_info:
            await waiter
        assert exc_info.value.args == ("stop",)
        assert exc_info.value.__cause__ is error

    asyncio.run(run())


def test_cancelled_work_during_caller_cancellation_raises_caller_cancellation() -> None:
    async def run() -> None:
        work, _release = _owned_work()
        waiter = asyncio.create_task(wait_owned(work))
        await _turns()
        waiter.cancel("stop")
        await _turns()
        work.cancel()
        with pytest.raises(asyncio.CancelledError) as exc_info:
            await waiter
        assert exc_info.value.args == ("stop",)
        assert work.cancelled()

    asyncio.run(run())


def test_cancelled_work_without_caller_cancellation_raises_cancelled() -> None:
    async def run() -> None:
        work, _release = _owned_work()
        waiter = asyncio.create_task(wait_owned(work))
        await _turns()
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert waiter.cancelling() == 0

    asyncio.run(run())


def test_outer_timeout_and_outside_cancel_raise_cancelled_not_timeout() -> None:
    async def run() -> None:
        work, release = _owned_work()
        timeouts: list[asyncio.Timeout] = []

        async def target() -> None:
            async with asyncio.timeout(None) as timeout:
                timeouts.append(timeout)
                await wait_owned(work)

        caller = asyncio.create_task(target())
        await _turns()
        timeouts[0].reschedule(asyncio.get_running_loop().time() - 1)
        caller.cancel("outside")
        await _turns()
        assert not caller.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert work.done()

    asyncio.run(run())


def test_outer_timeout_alone_raises_timeout() -> None:
    async def run() -> None:
        work, release = _owned_work()
        timeouts: list[asyncio.Timeout] = []

        async def target() -> None:
            async with asyncio.timeout(None) as timeout:
                timeouts.append(timeout)
                await wait_owned(work)

        caller = asyncio.create_task(target())
        await _turns()
        timeouts[0].reschedule(asyncio.get_running_loop().time() - 1)
        await _turns()
        assert not caller.done()
        release.set()
        with pytest.raises(TimeoutError):
            await caller
        assert work.done()

    asyncio.run(run())


def test_task_group_sibling_failure_keeps_outside_cancel() -> None:
    async def run() -> None:
        work, release = _owned_work()
        fail = asyncio.Event()

        async def sibling() -> None:
            await fail.wait()
            msg = "sibling failed"
            raise ValueError(msg)

        async def target() -> str:
            try:
                async with asyncio.TaskGroup() as group:
                    group.create_task(sibling())
                    await wait_owned(work)
            except* ValueError:
                pass
            await asyncio.sleep(0)
            return "outside cancel lost"

        caller = asyncio.create_task(target())
        await _turns()
        fail.set()
        caller.cancel("outside")
        await _turns()
        assert not caller.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert work.done()

    asyncio.run(run())


def test_task_group_sibling_failure_alone_raises_group() -> None:
    async def run() -> None:
        work, release = _owned_work()
        fail = asyncio.Event()

        async def sibling() -> None:
            await fail.wait()
            msg = "sibling failed"
            raise ValueError(msg)

        async def target() -> str:
            try:
                async with asyncio.TaskGroup() as group:
                    group.create_task(sibling())
                    await wait_owned(work)
            except* ValueError:
                pass
            await asyncio.sleep(0)
            return "continued"

        caller = asyncio.create_task(target())
        await _turns()
        fail.set()
        await _turns()
        assert not caller.done()
        release.set()
        assert await caller == "continued"
        assert work.done()

    asyncio.run(run())


def test_anyio_cancel_scope_catches_its_cancellation_after_work_settles() -> None:
    async def run() -> None:
        work, release = _owned_work()
        scope = anyio.CancelScope()

        async def target() -> str:
            with scope:
                await wait_owned(work)
            return "after scope"

        caller = asyncio.create_task(target())
        await _turns()
        scope.cancel()
        await _turns()
        assert not caller.done()
        release.set()
        assert await caller == "after scope"
        assert scope.cancelled_caught
        assert work.result() == "done"

    asyncio.run(run())


def test_anyio_move_on_after_catches_its_cancellation_after_work_settles() -> None:
    async def run() -> None:
        work, release = _owned_work()
        scopes: list[anyio.CancelScope] = []

        async def target() -> str:
            with anyio.move_on_after(0) as scope:
                scopes.append(scope)
                await wait_owned(work)
            return "after scope"

        caller = asyncio.create_task(target())
        await _turns()
        assert not caller.done()
        release.set()
        assert await caller == "after scope"
        assert scopes[0].cancelled_caught
        assert work.result() == "done"

    asyncio.run(run())


def test_long_work_with_a_label_is_reported(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(owned_tasks, "REPORT_SECONDS", 0.01)

    async def run() -> None:
        work, release = _owned_work()
        asyncio.get_running_loop().call_later(0.05, release.set)
        assert await wait_owned(work, label="The deletion of a file") == "done"

    asyncio.run(run())
    assert "The deletion of a file still runs" in caplog.text
