"""Postgres event-bridge retry characterization tests (DB-free).

Uses fake asyncpg connections to prove pending events survive reconnects.
Delivery is at-least-once within a live process — duplicate NOTIFY at the
ack boundary is tolerated because listeners re-fetch via REST.

Idle-disconnect tests call termination listeners directly. Installed asyncpg
0.32 schedules those callbacks with ``call_soon``; the direct call makes
queue delivery and disconnect ready in one turn, with no elapsed-time wait.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from unittest.mock import patch

import pytest

from miramedia.events import bus as event_bus
from miramedia.events.bus import Event, EventBus

_PG_NOTIFY_FAILURE = "simulated pg_notify failure"
_HANG_GUARD_S = 2
_HELPER_TASK_PREFIX = "miramedia-event-bridge"


class _FakeConn:
    """In-memory asyncpg connection.

    ``terminate`` matches the supported listener contract: invoke each
    termination callback with the connection, then drop the registration.
    """

    def __init__(self, *, fail_execute: bool = False) -> None:
        self.fail_execute = fail_execute
        self.execute_payloads: list[str] = []
        self.closed = False
        self.channel_listeners: list[tuple[str, object]] = []
        self.termination_listeners: list[object] = []

    async def add_listener(self, channel: str, callback: object) -> None:
        self.channel_listeners.append((channel, callback))

    async def remove_listener(self, channel: str, callback: object) -> None:
        self.channel_listeners = [
            item for item in self.channel_listeners if item != (channel, callback)
        ]

    def add_termination_listener(self, callback: object) -> None:
        self.termination_listeners.append(callback)

    def remove_termination_listener(self, callback: object) -> None:
        try:
            self.termination_listeners.remove(callback)
        except ValueError:
            pass

    def terminate(self) -> None:
        listeners = list(self.termination_listeners)
        self.termination_listeners.clear()
        for callback in listeners:
            callback(self)

    async def execute(self, _query: str, _channel: str, payload: str) -> None:
        self.execute_payloads.append(payload)
        if self.fail_execute:
            raise RuntimeError(_PG_NOTIFY_FAILURE)

    async def close(self) -> None:
        self.closed = True
        self.terminate()


def _live_helper_tasks() -> list[asyncio.Task[object]]:
    return [
        task
        for task in asyncio.all_tasks()
        if task.get_name().startswith(_HELPER_TASK_PREFIX) and not task.done()
    ]


class _ConnectHarness:
    def __init__(self, on_connect: Callable[[_FakeConn], None] | None = None) -> None:
        self.connections: list[_FakeConn] = []
        self.first_listening = asyncio.Event()
        self.second_listening = asyncio.Event()
        self._on_connect = on_connect

    async def connect(self, _dsn: str) -> _FakeConn:
        conn = _FakeConn()
        self.connections.append(conn)
        original = conn.add_listener

        async def add_listener(channel: str, callback: object) -> None:
            await original(channel, callback)
            if len(self.connections) == 1:
                self.first_listening.set()
            elif len(self.connections) == 2:
                self.second_listening.set()

        conn.add_listener = add_listener  # type: ignore[method-assign]
        if self._on_connect is not None:
            self._on_connect(conn)
        return conn


def _bind_execute(
    conn: _FakeConn,
    delivered: asyncio.Event,
    *,
    disconnect_on_execute: bool,
) -> None:
    async def execute(
        _query: str,
        _channel: str,
        payload: str,
        _conn: _FakeConn = conn,
    ) -> None:
        _conn.execute_payloads.append(payload)
        if disconnect_on_execute:
            _conn.terminate()
            raise RuntimeError(_PG_NOTIFY_FAILURE)
        delivered.set()

    conn.execute = execute  # type: ignore[method-assign]


async def _cancel_bridge(task: asyncio.Task[object]) -> None:
    if not task.done():
        task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _live_helper_tasks() == []


@pytest.mark.anyio
async def test_bridge_retries_pending_event_after_execute_failure() -> None:
    bus = EventBus()
    bus._loop = asyncio.get_running_loop()
    bus._outbound = asyncio.Queue()

    event = Event(type="retry.test", data={"id": "1"})
    bus._outbound.put_nowait(event)
    expected_payload = bus._encode_notify_payload(event)

    connect_count = 0
    all_payloads: list[str] = []
    delivered = asyncio.Event()

    async def fake_connect(_dsn: str) -> _FakeConn:
        nonlocal connect_count
        connect_count += 1
        conn = _FakeConn(fail_execute=(connect_count == 1))

        async def execute(_query: str, _channel: str, payload: str) -> None:
            all_payloads.append(payload)
            if conn.fail_execute:
                raise RuntimeError(_PG_NOTIFY_FAILURE)
            delivered.set()

        conn.execute = execute  # type: ignore[method-assign]
        return conn

    async def fake_sleep(_delay: float) -> None:
        return None

    with (
        patch("asyncpg.connect", fake_connect),
        patch("asyncio.sleep", fake_sleep),
    ):
        task = asyncio.create_task(bus._run_postgres_bridge("fake-dsn", "ch"))
        try:
            await asyncio.wait_for(delivered.wait(), timeout=2)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    assert connect_count == 2
    assert len(all_payloads) == 2
    assert all_payloads[0] == expected_payload
    assert all_payloads[1] == expected_payload
    assert bus._outbound.empty()


@pytest.mark.anyio
async def test_bridge_clears_pending_and_delivers_next_event() -> None:
    bus = EventBus()
    bus._loop = asyncio.get_running_loop()
    bus._outbound = asyncio.Queue()

    first = Event(type="first.event", data={"n": 1})
    second = Event(type="second.event", data={"n": 2})
    bus._outbound.put_nowait(first)
    bus._outbound.put_nowait(second)

    delivered_types: list[str] = []
    both_delivered = asyncio.Event()

    async def fake_connect(_dsn: str) -> _FakeConn:
        conn = _FakeConn()

        async def execute(_query: str, _channel: str, payload: str) -> None:
            parsed = json.loads(payload)
            delivered_types.append(parsed["type"])
            if len(delivered_types) == 2:
                both_delivered.set()

        conn.execute = execute  # type: ignore[method-assign]
        return conn

    with patch("asyncpg.connect", fake_connect):
        task = asyncio.create_task(bus._run_postgres_bridge("fake-dsn", "ch"))
        try:
            await asyncio.wait_for(both_delivered.wait(), timeout=2)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    assert delivered_types == ["first.event", "second.event"]
    assert bus._outbound.empty()


@pytest.mark.anyio
async def test_bridge_cancellation_exits_without_reconnect_loop() -> None:
    bus = EventBus()
    bus._loop = asyncio.get_running_loop()
    bus._outbound = asyncio.Queue()

    event = Event(type="cancel.test", data={})
    bus._outbound.put_nowait(event)

    connect_count = 0
    sleep_count = 0
    blocked_on_sleep = asyncio.Event()
    original_sleep = asyncio.sleep

    async def fake_connect(_dsn: str) -> _FakeConn:
        nonlocal connect_count
        connect_count += 1
        return _FakeConn(fail_execute=True)

    async def fake_sleep(_delay: float) -> None:
        nonlocal sleep_count
        sleep_count += 1
        blocked_on_sleep.set()
        await original_sleep(3600)

    with (
        patch("asyncpg.connect", fake_connect),
        patch("asyncio.sleep", fake_sleep),
    ):
        task = asyncio.create_task(bus._run_postgres_bridge("fake-dsn", "ch"))
        await asyncio.wait_for(blocked_on_sleep.wait(), timeout=2)
        assert _live_helper_tasks() == []
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert connect_count == 1
    assert sleep_count == 1
    assert _live_helper_tasks() == []


@pytest.mark.anyio
async def test_bridge_reconnects_after_idle_disconnect() -> None:
    bus = EventBus()
    bus._loop = asyncio.get_running_loop()
    bus._outbound = asyncio.Queue()
    harness = _ConnectHarness()

    with patch("asyncpg.connect", harness.connect):
        task = asyncio.create_task(bus._run_postgres_bridge("fake-dsn", "ch"))
        try:
            await asyncio.wait_for(harness.first_listening.wait(), _HANG_GUARD_S)
            assert harness.connections[0].termination_listeners, (
                "idle disconnect did not register a termination listener"
            )
            harness.connections[0].terminate()
            await asyncio.wait_for(harness.second_listening.wait(), _HANG_GUARD_S)
            assert len(harness.connections) == 2
            assert bus._outbound.empty()
            assert harness.connections[0].execute_payloads == []
            assert harness.connections[1].execute_payloads == []
            assert harness.connections[0].closed
        finally:
            await _cancel_bridge(task)

    assert _live_helper_tasks() == []
    for conn in harness.connections:
        assert conn.closed
        assert conn.channel_listeners == []
        assert conn.termination_listeners == []


@pytest.mark.anyio
async def test_bridge_keeps_dequeued_event_on_disconnect_race() -> None:
    bus = EventBus()
    bus._loop = asyncio.get_running_loop()
    bus._outbound = asyncio.Queue()
    event = Event(type="race.event", data={"id": "9"})
    expected = bus._encode_notify_payload(event)
    delivered = asyncio.Event()

    def on_connect(conn: _FakeConn) -> None:
        _bind_execute(conn, delivered, disconnect_on_execute=False)

    harness = _ConnectHarness(on_connect)

    with patch("asyncpg.connect", harness.connect):
        task = asyncio.create_task(bus._run_postgres_bridge("fake-dsn", "ch"))
        try:
            await asyncio.wait_for(harness.first_listening.wait(), _HANG_GUARD_S)
            assert harness.connections[0].termination_listeners, (
                "disconnect race has no termination listener"
            )
            # One turn: the queue item and the disconnect are both ready
            # before the bridge runs again. No sleep.
            bus._outbound.put_nowait(event)
            harness.connections[0].terminate()
            await asyncio.wait_for(delivered.wait(), _HANG_GUARD_S)
            assert harness.connections[0].execute_payloads == []
            assert harness.connections[1].execute_payloads == [expected]
            assert bus._outbound.empty()
        finally:
            await _cancel_bridge(task)


@pytest.mark.anyio
async def test_bridge_keeps_event_that_finishes_during_helper_cancel() -> None:
    """Queue get completes after the pre-cancel snapshot and before cleanup ends.

    The disconnect wins the wait. The event is taken only while helper
    tasks are still being cancelled. A snapshot from before that await
    misses it.
    """
    bus = EventBus()
    bus._loop = asyncio.get_running_loop()
    bus._outbound = asyncio.Queue()
    event = Event(type="race.during_cancel", data={"id": "3"})
    expected = bus._encode_notify_payload(event)
    delivered = asyncio.Event()
    original_cancel = event_bus._cancel_bridge_tasks
    injected = False

    def on_connect(conn: _FakeConn) -> None:
        _bind_execute(conn, delivered, disconnect_on_execute=False)

    harness = _ConnectHarness(on_connect)

    async def finish_get_during_cancel(
        *tasks: asyncio.Task[object],
    ) -> asyncio.CancelledError | None:
        nonlocal injected
        if not injected:
            injected = True
            get_task = next(
                task
                for task in tasks
                if task.get_name() == event_bus._OUTBOUND_WAIT_TASK_NAME
            )
            assert not get_task.done()
            assert bus._outbound is not None
            bus._outbound.put_nowait(event)
            flushed = asyncio.get_running_loop().create_future()
            asyncio.get_running_loop().call_soon(flushed.set_result, None)
            await flushed
            assert get_task.done()
            assert not get_task.cancelled()
            assert get_task.result() is event
            assert bus._outbound.empty()
        return await original_cancel(*tasks)

    with (
        patch("asyncpg.connect", harness.connect),
        patch.object(event_bus, "_cancel_bridge_tasks", finish_get_during_cancel),
    ):
        task = asyncio.create_task(bus._run_postgres_bridge("fake-dsn", "ch"))
        try:
            await asyncio.wait_for(harness.first_listening.wait(), _HANG_GUARD_S)
            harness.connections[0].terminate()
            await asyncio.wait_for(delivered.wait(), _HANG_GUARD_S)
            assert injected
            assert harness.connections[0].execute_payloads == []
            assert harness.connections[1].execute_payloads == [expected]
            assert bus._outbound.empty()
        finally:
            await _cancel_bridge(task)


@pytest.mark.anyio
async def test_bridge_retries_pending_event_when_disconnect_interrupts_send() -> None:
    bus = EventBus()
    bus._loop = asyncio.get_running_loop()
    bus._outbound = asyncio.Queue()
    event = Event(type="retry.disconnect", data={"id": "4"})
    expected = bus._encode_notify_payload(event)
    bus._outbound.put_nowait(event)
    delivered = asyncio.Event()
    connections: list[_FakeConn] = []

    async def fake_connect(_dsn: str) -> _FakeConn:
        conn = _FakeConn()
        connections.append(conn)
        _bind_execute(
            conn,
            delivered,
            disconnect_on_execute=(len(connections) == 1),
        )
        return conn

    async def fake_sleep(_delay: float) -> None:
        return None

    with (
        patch("asyncpg.connect", fake_connect),
        patch("asyncio.sleep", fake_sleep),
    ):
        task = asyncio.create_task(bus._run_postgres_bridge("fake-dsn", "ch"))
        try:
            await asyncio.wait_for(delivered.wait(), _HANG_GUARD_S)
        finally:
            await _cancel_bridge(task)

    assert len(connections) == 2
    assert connections[0].execute_payloads == [expected]
    assert connections[1].execute_payloads == [expected]
    assert bus._outbound.empty()


@pytest.mark.anyio
async def test_bridge_cancel_while_idle_leaves_no_helper_tasks() -> None:
    bus = EventBus()
    bus._loop = asyncio.get_running_loop()
    bus._outbound = asyncio.Queue()
    harness = _ConnectHarness()

    with patch("asyncpg.connect", harness.connect):
        task = asyncio.create_task(bus._run_postgres_bridge("fake-dsn", "ch"))
        try:
            await asyncio.wait_for(harness.first_listening.wait(), _HANG_GUARD_S)
            assert _live_helper_tasks(), "idle wait did not start helper tasks"
        finally:
            await _cancel_bridge(task)

    assert bus._outbound.empty()


@pytest.mark.anyio
async def test_stop_postgres_bridge_while_idle_leaves_no_helper_tasks() -> None:
    bus = EventBus()
    harness = _ConnectHarness()

    with patch("asyncpg.connect", harness.connect):
        await bus.start_postgres_bridge("fake-dsn", "ch")
        try:
            await asyncio.wait_for(harness.first_listening.wait(), _HANG_GUARD_S)
            assert _live_helper_tasks(), "idle wait did not start helper tasks"
            await bus.stop_postgres_bridge()
        finally:
            if bus._bridge_task is not None and not bus._bridge_task.done():
                await bus.stop_postgres_bridge()

    assert bus._bridge_task is None
    assert _live_helper_tasks() == []
    for conn in harness.connections:
        assert conn.closed
        assert conn.channel_listeners == []
        assert conn.termination_listeners == []
