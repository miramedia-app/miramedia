"""The plays of Trakt as events (mock transport, no network)."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx2
import pytest

from miramedia.viewing_sync.schemas import MediaKind
from miramedia.viewing_sync.trakt import client as trakt

EPISODE = {
    "type": "episode",
    "watched_at": "2026-05-01T20:00:00.000Z",
    "episode": {
        "season": 1,
        "number": 7,
        "title": "Seven",
        "runtime": 20,
        "ids": {"trakt": 70, "imdb": "tt70", "tvdb": 700},
    },
    "show": {
        "title": "Elaine",
        "year": 1914,
        "ids": {"trakt": 7, "imdb": "tt7", "tmdb": 77, "tvdb": None},
    },
}


def _client(monkeypatch: pytest.MonkeyPatch, *answers: httpx2.Response):
    waits: list[float] = []
    monkeypatch.setattr(trakt.time, "sleep", waits.append)
    requests: list[httpx2.Request] = []
    queue = list(answers)

    def answer(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return queue.pop(0)

    client = trakt.TraktClient("client", "token")
    client._client = httpx2.Client(transport=httpx2.MockTransport(answer))
    return client, requests, waits


def test_an_episode_is_found_by_its_show() -> None:
    event = trakt.trakt_item_to_event(EPISODE, connector_user_id="u")
    assert event is not None
    assert event.media_kind == MediaKind.episode
    assert event.provider_ids == {"imdb": "tt7", "tmdb": "77"}
    assert (event.season_number, event.episode_number) == (1, 7)
    assert event.remote_played
    assert event.connector_item_id == "episode:70"


def test_a_percentage_becomes_a_position() -> None:
    raw = {
        "type": "movie",
        "progress": 12.5,
        "paused_at": "2026-05-01T20:00:00.000Z",
        "movie": {"title": "A", "year": 1920, "runtime": 80, "ids": {"trakt": 1}},
    }
    event = trakt.trakt_item_to_event(raw, connector_user_id="u")
    assert event is not None
    assert (event.position_ms, event.duration_ms) == (600_000, 4_800_000)
    assert not event.remote_played


def test_a_watched_title_wins_over_a_paused_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paused = {
        **EPISODE,
        "watched_at": None,
        "progress": 10,
        "paused_at": "2026-06-01T20:00:00.000Z",
    }
    client, requests, _ = _client(
        monkeypatch,
        httpx2.Response(200, json=[EPISODE]),
        httpx2.Response(200, json=[]),
        httpx2.Response(200, json=[paused]),
        httpx2.Response(200, json=[]),
    )
    events = trakt.read_events(client, "u", datetime(2026, 4, 1, tzinfo=UTC))
    assert [event.remote_played for event in events] == [True]
    assert requests[0].url.params["start_at"] == "2026-04-01T00:00:00.000Z"
    # Trakt cannot count the pages, so an empty page ends the list.
    assert [r.url.params["page"] for r in requests] == ["1", "2", "1", "2"]


def test_the_client_waits_when_trakt_is_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, waits = _client(
        monkeypatch,
        httpx2.Response(429, headers={"Retry-After": "12"}),
        httpx2.Response(200, json=[]),
    )
    assert list(client.iter_history(None)) == []
    assert waits == [12]


@pytest.mark.parametrize("status", [404, 409, 410, 418])
def test_a_refused_code_ends_the_connection(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    client, _, _ = _client(monkeypatch, httpx2.Response(status))
    with pytest.raises(trakt.TraktCodeRejectedError):
        client.poll_device("code")
