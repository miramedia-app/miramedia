"""PostgreSQL: plays go to Jellyfin or Emby one time, and no loop starts."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from sqlalchemy import select

from miramedia.config import MiraMediaConfig
from miramedia.playback.models import MediaWatchState, PlaybackProgress
from miramedia.shows.models import Episode, Season
from miramedia.viewing_sync.jellyfin import client as jellyfin
from miramedia.viewing_sync.service import ViewingSyncService
from tests.integration.builders import insert_movie_file, insert_show_episode_file

pytestmark = pytest.mark.integration

_NOW = datetime.now(UTC).replace(microsecond=0)
_MINUTE = 60_000


class FakeServer:
    """The parts of the Jellyfin and Emby API that viewing sync uses."""

    def __init__(self, user: str, items: list[dict], *, emby: bool) -> None:
        self.user, self.emby = user, emby
        self.items = {item["Id"]: item for item in items}
        self.writes: list[tuple[str, dict]] = []
        self.fails = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if self.emby:
            assert request.headers["X-Emby-Token"] == "key"
            assert path.startswith("/emby/")
            path = path.removeprefix("/emby")
        else:
            assert 'Token="key"' in request.headers["Authorization"]
        if request.method == "POST":
            return self._write(path, request)
        if path in {"/Users", "/Users/Query"}:
            users = [{"Id": self.user, "Name": "Ada"}]
            return httpx2.Response(200, json={"Items": users} if self.emby else users)
        assert path == (f"/Users/{self.user}/Items" if self.emby else "/Items")
        query = request.url.params
        rows = list(self.items.values())
        if "ids" in query:
            rows = [row for row in rows if row["Id"] in query["ids"].split(",")]
        if "includeItemTypes" in query:
            types = query["includeItemTypes"].split(",")
            rows = [row for row in rows if row["Type"] in types]
        if "parentId" in query:
            rows = [row for row in rows if row.get("SeriesId") == query["parentId"]]
        if query.get("sortBy") == "DatePlayed":
            rows.sort(
                key=lambda row: row["UserData"].get("LastPlayedDate") or "",
                reverse=True,
            )
        start = int(query.get("startIndex", 0))
        return httpx2.Response(
            200, json={"Items": rows[start:], "TotalRecordCount": len(rows)}
        )

    def _write(self, path: str, request: httpx2.Request) -> httpx2.Response:
        if self.fails:
            return httpx2.Response(403)
        parts = path.strip("/").split("/")
        if self.emby:
            assert parts[:3] == ["Users", self.user, "Items"]
        else:
            assert parts[0] == "UserItems"
            assert request.url.params["userId"] == self.user
        data = json.loads(request.content)
        self.writes.append((parts[-2], data))
        self.items[parts[-2]]["UserData"].update(data)
        return httpx2.Response(200, json={})


@pytest.fixture
def connect(monkeypatch):
    cfg = MiraMediaConfig().viewing_sync
    open_client = jellyfin.JellyfinClient.__init__

    def configure(server: FakeServer, user_id: uuid.UUID) -> None:
        def init(self, **kwargs) -> None:
            open_client(self, **kwargs)
            self._client = httpx2.Client(
                base_url=self._client.base_url,
                headers=self._client.headers,
                transport=httpx2.MockTransport(server),
            )

        monkeypatch.setattr(jellyfin.JellyfinClient, "__init__", init)
        for name in ("enabled", "push_plays", "apply_progress", "apply_watched"):
            monkeypatch.setattr(cfg, name, True)
        monkeypatch.setattr(
            cfg.jellyfin, "server", "emby" if server.emby else "jellyfin"
        )
        monkeypatch.setattr(cfg.jellyfin, "url", "http://127.0.0.1:8096")
        monkeypatch.setattr(cfg.jellyfin, "api_key", "key")
        monkeypatch.setattr(cfg.jellyfin, "user_map", {server.user: str(user_id)})

    return configure


def _item(kind: str, provider_ids: dict[str, str], **values: object) -> dict:
    return {
        "Id": uuid.uuid4().hex,
        "Type": kind,
        "Name": kind,
        "RunTimeTicks": 90 * _MINUTE * 10_000,
        "ProviderIds": provider_ids,
        "UserData": {"Played": False, "PlayCount": 0, "PlaybackPositionTicks": 0},
        **values,
    }


async def _add_user(db) -> uuid.UUID:
    from miramedia.auth.db import User

    user_id = uuid.uuid4()
    db.add(
        User(
            id=user_id,
            email=f"{user_id.hex}@example.test",
            hashed_password="x",
            is_active=True,
            is_verified=True,
        )
    )
    await db.flush()
    return user_id


async def _poll(db):
    metrics = await ViewingSyncService(db).poll_once()
    await db.commit()
    assert metrics is not None
    return metrics


@pytest.mark.parametrize("emby", [False, True])
def test_plays_go_to_the_server_one_time(db, run_async, connect, emby: bool) -> None:
    async def body() -> None:
        user_id = await _add_user(db)
        movie, movie_file = await insert_movie_file(db)
        show, episode_file = await insert_show_episode_file(db)
        movie.imdb_id, show.imdb_id = "tt9000001", "tt9000002"
        season, episode = (
            await db.execute(
                select(Season.number, Episode.number)
                .join(Episode, Episode.season_id == Season.id)
                .where(Episode.id == episode_file.episode_id)
            )
        ).one()
        db.add_all(
            [
                MediaWatchState(
                    user_id=user_id,
                    movie_id=movie.id,
                    watched=True,
                    source="manual",
                    watched_at=_NOW - timedelta(hours=2),
                ),
                PlaybackProgress(
                    user_id=user_id,
                    episode_file_id=episode_file.id,
                    position_ms=20 * _MINUTE,
                    duration_ms=90 * _MINUTE,
                    completed=False,
                    updated_at=_NOW - timedelta(hours=1),
                ),
            ]
        )
        await db.commit()
        assert movie_file is not None

        film = _item("Movie", {"Imdb": "tt9000001"})
        other = _item("Movie", {"Imdb": "tt9999999"})
        series = _item("Series", {"Imdb": "tt9000002"})
        part = _item(
            "Episode",
            {},
            SeriesId=series["Id"],
            ParentIndexNumber=season,
            IndexNumber=episode,
        )
        server = FakeServer(uuid.uuid4().hex, [film, other, series, part], emby=emby)
        connect(server, user_id)

        assert (await _poll(db)).pushed == 2
        written = dict(server.writes)
        assert written.keys() == {film["Id"], part["Id"]}
        assert written[film["Id"]]["Played"] is True
        assert written[part["Id"]]["PlaybackPositionTicks"] == 20 * _MINUTE * 10_000
        assert "Played" not in written[part["Id"]]

        # The next run reads the new values back. Neither side changes.
        metrics = await _poll(db)
        assert (metrics.pushed, metrics.applied) == (0, 0)
        assert len(server.writes) == 2

        # A newer play in the server comes to MiraMedia and does not go back.
        part["UserData"].update(
            PlaybackPositionTicks=30 * _MINUTE * 10_000,
            LastPlayedDate=(_NOW - timedelta(minutes=10)).isoformat(),
        )
        metrics = await _poll(db)
        assert (metrics.pushed, metrics.applied) == (0, 1)
        assert len(server.writes) == 2

    run_async(body())


def test_a_refused_write_is_sent_again(db, run_async, connect) -> None:
    async def body() -> None:
        user_id = await _add_user(db)
        movie, _file = await insert_movie_file(db)
        movie.imdb_id = "tt9000003"
        db.add(
            MediaWatchState(
                user_id=user_id,
                movie_id=movie.id,
                watched=True,
                source="derived",
                watched_at=_NOW,
            )
        )
        await db.commit()
        film = _item("Movie", {"Imdb": "tt9000003"})
        server = FakeServer(uuid.uuid4().hex, [film], emby=False)
        connect(server, user_id)

        server.fails = True
        metrics = await _poll(db)
        assert (metrics.pushed, metrics.push_errors) == (0, 1)
        server.fails = False
        assert (await _poll(db)).pushed == 1

    run_async(body())
