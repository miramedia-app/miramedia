"""Jellyfin adapter tests (fixture JSON and mock transport, no live server)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime

import httpx2
import pytest

from miramedia.viewing_sync.jellyfin.client import (
    JellyfinClient,
    JellyfinError,
    _auth_header,
    jellyfin_item_to_event,
)
from miramedia.viewing_sync.redact import redact_secret_text

TEST_API_KEY = "test-api-key"
JELLYFIN_BASE = "http://127.0.0.1:8096"


def _json_response(
    payload: object,
    *,
    status_code: int = 200,
    content: bytes | None = None,
) -> httpx2.Response:
    request = httpx2.Request("GET", JELLYFIN_BASE)
    if content is not None:
        return httpx2.Response(status_code, content=content, request=request)
    return httpx2.Response(status_code, json=payload, request=request)


def _make_client(
    handler: Callable[[httpx2.Request], httpx2.Response],
    *,
    api_key: str = TEST_API_KEY,
) -> JellyfinClient:
    client = JellyfinClient(
        url=JELLYFIN_BASE,
        api_key=api_key,
        timeout_seconds=5,
    )
    client._client.close()
    client._client = httpx2.Client(
        base_url=JELLYFIN_BASE,
        headers={
            "Accept": "application/json",
            "Authorization": _auth_header(api_key),
        },
        transport=httpx2.MockTransport(handler),
        timeout=5,
    )
    return client


def test_auth_header_uses_mediabrowser_token() -> None:
    header = _auth_header("secret-key")
    assert 'Token="secret-key"' in header
    assert 'Client="MiraMedia"' in header


def test_jellyfin_item_to_event_converts_ticks() -> None:
    raw = {
        "Id": "item-1",
        "Type": "Movie",
        "Name": "Example",
        "ProductionYear": 2020,
        "RunTimeTicks": 100_000 * 10_000,
        "ProviderIds": {"Imdb": "tt123"},
        "UserData": {
            "PlaybackPositionTicks": 50_000 * 10_000,
            "Played": True,
            "PlayCount": 1,
            "LastPlayedDate": "2026-01-01T00:00:00Z",
        },
    }
    event = jellyfin_item_to_event(raw, connector_user_id="user-1")
    assert event is not None
    assert event.position_ms == 50_000
    assert event.duration_ms == 100_000
    assert event.payload_digest


def test_jellyfin_item_without_play_signal_is_dropped() -> None:
    raw = {
        "Id": "item-2",
        "Type": "Movie",
        "ProviderIds": {"Imdb": "tt123"},
        "UserData": {"Played": False, "PlayCount": 0, "PlaybackPositionTicks": 0},
    }
    assert jellyfin_item_to_event(raw, connector_user_id="user-1") is None


def test_redact_secret_text_masks_api_key() -> None:
    text = "request failed Authorization: MediaBrowser Token=abc123"
    redacted = redact_secret_text(text, api_key="abc123")
    assert "abc123" not in redacted
    assert "***" in redacted


def test_iter_user_items_paginates_until_total_and_empty_batch() -> None:
    calls: list[int] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        start_index = int(request.url.params["startIndex"])
        calls.append(start_index)
        if start_index == 0:
            return _json_response(
                {
                    "Items": [{"Id": "a"}, {"Id": "b"}],
                    "TotalRecordCount": 5,
                }
            )
        if start_index == 2:
            return _json_response(
                {
                    "Items": [{"Id": "c"}],
                    "TotalRecordCount": 5,
                }
            )
        return _json_response({"Items": [], "TotalRecordCount": 5})

    client = _make_client(handler)
    try:
        items = client.iter_user_items("user-1")
    finally:
        client.close()

    assert [item["Id"] for item in items] == ["a", "b", "c"]
    assert calls == [0, 2, 3]


def test_iter_user_items_stops_at_items_older_than_the_last_read() -> None:
    """The server has no date filter, so the read goes from new to old and stops."""
    since = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)
    dates = ["2026-03-16T00:00:00Z", "2026-03-15T00:00:00Z", "2026-03-10T00:00:00Z"]
    requests: list[httpx2.QueryParams] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request.url.params)
        items = [{"Id": day, "UserData": {"LastPlayedDate": day}} for day in dates]
        return _json_response({"Items": items, "TotalRecordCount": 500})

    client = _make_client(handler)
    try:
        items = client.iter_user_items("user-1", min_last_played_date=since)
    finally:
        client.close()

    assert [item["Id"] for item in items] == dates[:2]
    assert len(requests) == 1
    assert requests[0]["sortBy"] == "DatePlayed"
    assert requests[0]["sortOrder"] == "Descending"


def test_series_provider_ids_uses_one_form_of_the_id() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.params["ids"] == "aabb"
        return _json_response(
            {"Items": [{"Id": "AABB", "ProviderIds": {"Tvdb": "77"}}]}
        )

    client = _make_client(handler)
    try:
        found = client.series_provider_ids("user-1", ["aa-bb", "AABB"])
    finally:
        client.close()

    assert found == {"aabb": {"tvdb": "77"}}


@pytest.mark.parametrize("retry_status", [408, 429, 500, 502, 503, 504])
def test_request_retries_once_on_retryable_status_then_succeeds(
    retry_status: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[int] = []
    sleeps: list[float] = []

    def handler(_request: httpx2.Request) -> httpx2.Response:
        attempts.append(1)
        if len(attempts) == 1:
            return _json_response({"error": "busy"}, status_code=retry_status)
        return _json_response([{"Id": "user-1", "Name": "Alice"}])

    monkeypatch.setattr(
        "miramedia.viewing_sync.jellyfin.client.time.sleep",
        lambda seconds: sleeps.append(seconds),
    )

    client = _make_client(handler)
    try:
        users = client.list_users()
    finally:
        client.close()

    assert len(attempts) == 2
    assert sleeps == [0.5]
    assert users[0].id == "user-1"


def test_request_raises_jellyfin_error_on_terminal_http_status() -> None:
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return _json_response({"Message": "missing"}, status_code=404)

    client = _make_client(handler)
    try:
        with pytest.raises(JellyfinError, match=r"HTTP 404") as exc_info:
            client.list_users()
    finally:
        client.close()

    assert TEST_API_KEY not in str(exc_info.value)


def test_request_raises_redacted_jellyfin_error_after_transport_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []

    def handler(_request: httpx2.Request) -> httpx2.Response:
        message = f"connect failed token={TEST_API_KEY}"
        raise httpx2.ConnectError(message, request=httpx2.Request("GET", JELLYFIN_BASE))

    monkeypatch.setattr(
        "miramedia.viewing_sync.jellyfin.client.time.sleep",
        lambda seconds: sleeps.append(seconds),
    )

    client = _make_client(handler)
    try:
        with pytest.raises(JellyfinError) as exc_info:
            client.list_users()
    finally:
        client.close()

    assert TEST_API_KEY not in str(exc_info.value)
    assert sleeps == [0.5, 1.0]


def test_request_returns_none_for_empty_body() -> None:
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return _json_response({}, content=b"")

    client = _make_client(handler)
    try:
        assert client._request("GET", "/Users") is None
    finally:
        client.close()


def test_request_propagates_json_decode_error_for_malformed_body() -> None:
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return _json_response({}, content=b"not-json")

    client = _make_client(handler)
    try:
        with pytest.raises(json.JSONDecodeError):
            client._request("GET", "/Users")
    finally:
        client.close()


def test_emby_uses_its_own_paths_and_token() -> None:
    client = JellyfinClient(url=JELLYFIN_BASE, api_key=TEST_API_KEY, server="emby")
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={"Items": [], "TotalRecordCount": 0})

    client._client = httpx2.Client(
        base_url=client._client.base_url,
        headers=client._client.headers,
        transport=httpx2.MockTransport(handler),
    )
    client.list_users()
    client.iter_user_items("u1")
    client.set_user_data("u1", "../x", {"Played": True})

    assert [request.url.raw_path.split(b"?")[0] for request in seen] == [
        b"/emby/Users/Query",
        b"/emby/Users/u1/Items",
        b"/emby/Users/u1/Items/..%2Fx/UserData",
    ]
    assert seen[1].headers["X-Emby-Token"] == TEST_API_KEY
    # Emby leaves the date out when the client does not ask for it.
    assert "UserDataLastPlayedDate" in seen[1].url.params["fields"]
