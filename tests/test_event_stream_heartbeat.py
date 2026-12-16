"""Regression: dashboard event stream emits proxy keep-alive on a 15-second schedule."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest
from sse_starlette.sse import EventSourceResponse, ServerSentEvent

from miramedia.events.bus import EventBus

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
        response = await event_stream(db=MagicMock())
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
