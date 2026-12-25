"""Regression: dashboard event stream emits proxy keep-alive on a 15-second schedule."""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

import httpx2
import pytest
from sse_starlette.sse import EventSourceResponse, ServerSentEvent

from miramedia.auth.db import User
from miramedia.auth.transports import SESSION_COOKIE_NAME
from miramedia.auth.users import (
    current_active_user,
    get_jwt_strategy,
    get_user_manager,
    invalidate_auth_cache,
)
from miramedia.database import get_session
from miramedia.events.bus import Event, EventBus
from miramedia.main import app
from tests.fakes.auth import MemoryUserDatabase

_events_router = sys.modules["miramedia.events.router"]
event_stream = _events_router.event_stream

_EXPECTED_KEEPALIVE_INTERVAL_SEC = 15.0


def _body_text(chunks: list[bytes]) -> str:
    return b"".join(chunks).decode("utf-8")


def _has_ready_event(text: str) -> bool:
    return "event: ready" in text and "data: {}" in text


def _is_keepalive_body(body: bytes) -> bool:
    return any(line.startswith(": ping") for line in body.decode("utf-8").split("\r\n"))


def _keepalive_comment_lines(text: str) -> list[str]:
    return [line for line in text.split("\r\n") if line.startswith(": ping")]


@pytest.fixture
def heartbeat_schedule_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[[], float]:
    """Virtual schedule time advanced only on ping-interval sleeps (not 0.5s watcher polls)."""
    schedule_sec = 0.0

    async def sleep(seconds: float) -> None:
        nonlocal schedule_sec
        if float(seconds) >= 1.0:
            schedule_sec += float(seconds)
        await asyncio.sleep(0)

    monkeypatch.setattr("sse_starlette.sse.anyio.sleep", sleep)
    return lambda: schedule_sec


def _assert_first_keepalive_at_fifteen_seconds(
    schedule_at_first_keepalive: float | None,
) -> None:
    assert schedule_at_first_keepalive is not None, (
        "expected a keep-alive SSE comment on the idle stream"
    )
    assert schedule_at_first_keepalive == _EXPECTED_KEEPALIVE_INTERVAL_SEC


async def _build_event_source_response(
    *,
    bus: EventBus,
    release: AsyncMock,
    ping: float,
) -> EventSourceResponse:
    sub_id, q = await bus.subscribe()
    await release(MagicMock())

    async def gen():
        try:
            yield ServerSentEvent(event="ready", data="{}")
            async for ev in bus.stream(sub_id, q):
                yield ServerSentEvent(
                    event=ev.type,
                    data=json.dumps(ev.data, default=str),
                )
        finally:
            await bus.unsubscribe(sub_id)

    return EventSourceResponse(gen(), ping=ping)


async def _drive_idle_event_stream(
    *,
    bus: EventBus,
    monkeypatch: pytest.MonkeyPatch,
    schedule_clock: Callable[[], float],
    ping: float | None = None,
) -> tuple[list[bytes], EventBus, float | None]:
    release = AsyncMock()
    monkeypatch.setattr(_events_router, "get_event_bus", lambda: bus)
    monkeypatch.setattr(_events_router, "release_session_before_external_io", release)

    if ping is None:
        response = await event_stream(db=MagicMock(), user=MagicMock())
    else:
        response = await _build_event_source_response(
            bus=bus, release=release, ping=ping
        )

    chunks: list[bytes] = []
    disconnect = asyncio.Event()
    keepalive_seen = asyncio.Event()
    first_keepalive_schedule_sec: float | None = None

    async def send(message: dict) -> None:
        nonlocal first_keepalive_schedule_sec
        if message["type"] == "http.response.body":
            body = message.get("body") or b""
            if body:
                chunks.append(body)
                if first_keepalive_schedule_sec is None and _is_keepalive_body(body):
                    first_keepalive_schedule_sec = schedule_clock()
                    keepalive_seen.set()

    async def receive() -> dict:
        await disconnect.wait()
        return {"type": "http.disconnect"}

    scope = {
        "type": "http",
        "asgi": {"spec_version": "2.3", "version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": "/stream",
        "raw_path": b"/stream",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
        "root_path": "",
    }

    stream_task = asyncio.create_task(response(scope, receive, send))
    try:
        await asyncio.wait_for(keepalive_seen.wait(), timeout=2)
    except TimeoutError:
        pytest.fail("timed out waiting for keep-alive on the SSE stream")
    finally:
        disconnect.set()
        await asyncio.wait_for(stream_task, timeout=2)

    if ping is None:
        release.assert_awaited_once()
    return chunks, bus, first_keepalive_schedule_sec


@pytest.mark.anyio
async def test_idle_stream_emits_keepalive_at_fifteen_seconds(
    monkeypatch: pytest.MonkeyPatch,
    heartbeat_schedule_clock: Callable[[], float],
) -> None:
    bus = EventBus()
    chunks, _bus, schedule_at_keepalive = await _drive_idle_event_stream(
        bus=bus,
        monkeypatch=monkeypatch,
        schedule_clock=heartbeat_schedule_clock,
    )

    text = _body_text(chunks)
    assert _has_ready_event(text)
    assert _keepalive_comment_lines(text)
    _assert_first_keepalive_at_fifteen_seconds(schedule_at_keepalive)


@pytest.mark.anyio
@pytest.mark.parametrize("wrong_ping", [20, 15000])
async def test_non_fifteen_second_ping_misses_keepalive_schedule(
    monkeypatch: pytest.MonkeyPatch,
    heartbeat_schedule_clock: Callable[[], float],
    wrong_ping: float,
) -> None:
    bus = EventBus()
    _chunks, _bus, schedule_at_keepalive = await _drive_idle_event_stream(
        bus=bus,
        monkeypatch=monkeypatch,
        schedule_clock=heartbeat_schedule_clock,
        ping=wrong_ping,
    )

    with pytest.raises(AssertionError):
        _assert_first_keepalive_at_fifteen_seconds(schedule_at_keepalive)


@pytest.mark.anyio
async def test_disconnect_unsubscribes_without_bus_events(
    monkeypatch: pytest.MonkeyPatch,
    heartbeat_schedule_clock: Callable[[], float],
) -> None:
    bus = EventBus()
    assert not bus._subscribers

    _chunks, _bus, _schedule_at_keepalive = await _drive_idle_event_stream(
        bus=bus,
        monkeypatch=monkeypatch,
        schedule_clock=heartbeat_schedule_clock,
    )

    assert not bus._subscribers


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("busy", "superuser"),
    [(False, False), (True, False), (True, True)],
    ids=["idle", "busy", "busy-superuser"],
)
async def test_stream_ends_so_a_disabled_user_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    override_dependency: Callable[[Callable, object], None],
    busy: bool,
    superuser: bool,
) -> None:
    bus = EventBus()
    monkeypatch.setattr(_events_router, "get_event_bus", lambda: bus)
    user = User(
        id=uuid.uuid4(),
        email="viewer@example.com",
        hashed_password="",
        is_active=True,
        is_verified=True,
        is_superuser=superuser,
    )
    override_dependency(get_session, lambda: AsyncMock())
    override_dependency(
        get_user_manager,
        lambda: MagicMock(
            get=AsyncMock(return_value=user), user_db=MemoryUserDatabase()
        ),
    )
    token = await get_jwt_strategy().write_token(user)

    loop = asyncio.get_running_loop()
    real_time = loop.time
    skipped = 0.0
    monkeypatch.setattr(loop, "time", lambda: real_time() + skipped)

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://testserver",
        cookies={SESSION_COOKIE_NAME: token},
    ) as client:
        # The transport returns the answer only after the stream ends.
        stream = asyncio.create_task(client.get("/api/v1/events/stream"))
        try:
            while not bus._subscribers:
                assert not stream.done(), "the stream did not open"
                await asyncio.sleep(0)
            user.is_active = False
            invalidate_auth_cache(user.id)

            while not stream.done() and skipped < 600:
                skipped += 5
                if busy:
                    bus.publish(Event(type="torrent.refresh"))
                    bus.publish(Event(type="notification.updated"))
                for _ in range(20):
                    await asyncio.sleep(0)

            assert stream.done(), "the stream is still open after ten minutes"
            assert skipped >= 60, "the stream must not make the browser reconnect often"
            response = stream.result()
            assert response.status_code == 200
            assert _has_ready_event(response.text)
            assert ("event: notification.updated" in response.text) is busy
            assert ("event: torrent.refresh" in response.text) is superuser
            assert not bus._subscribers

            reconnect = await client.get("/api/v1/events/stream")
            assert reconnect.status_code == 401
            assert not bus._subscribers
        finally:
            stream.cancel()
            await asyncio.gather(stream, return_exceptions=True)
            invalidate_auth_cache(user.id)


@pytest.mark.anyio
async def test_cancel_before_the_stream_starts_leaves_no_subscription(
    monkeypatch: pytest.MonkeyPatch,
    override_dependency: Callable[[Callable, object], None],
) -> None:
    bus = EventBus()
    monkeypatch.setattr(_events_router, "get_event_bus", lambda: bus)
    releasing = asyncio.Event()

    async def commit() -> None:
        releasing.set()
        await asyncio.Event().wait()

    override_dependency(current_active_user, lambda: MagicMock())
    override_dependency(get_session, lambda: AsyncMock(commit=commit))

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        request = asyncio.create_task(client.get("/api/v1/events/stream"))
        await asyncio.wait_for(releasing.wait(), timeout=5)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request

    assert not bus._subscribers


@pytest.mark.anyio
async def test_disconnect_before_the_first_byte_leaves_no_subscription(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bus = EventBus()
    monkeypatch.setattr(_events_router, "get_event_bus", lambda: bus)
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        await asyncio.sleep(0)
        sent.append(message)

    response = await event_stream(db=AsyncMock(), user=MagicMock())
    scope = {"type": "http", "method": "GET", "asgi": {"spec_version": "2.3"}}
    await asyncio.wait_for(response(scope, receive, send), timeout=5)

    assert not sent
    assert not bus._subscribers
