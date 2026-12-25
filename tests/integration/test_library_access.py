"""PostgreSQL: a user with a library limit gets nothing about the other libraries."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia.auth.calendar_tokens import create_calendar_link
from miramedia.auth.db import User
from miramedia.auth.users import get_jwt_strategy, invalidate_auth_cache
from miramedia.config import MiraMediaConfig
from miramedia.database import get_session
from miramedia.file_status import ImportOutcome
from miramedia.main import app
from miramedia.movies import router as movies_router
from miramedia.movies.models import Movie, MovieFile
from miramedia.playback.models import MediaWatchState, PlaybackProgress
from miramedia.shows import router as shows_router
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.torrents.models import Torrent
from miramedia.torrents.schemas import Quality, TorrentStatus
from miramedia.watchlists.models import Watchlist, WatchlistItem

pytestmark = pytest.mark.integration
API = "/api/v1"
# These routes ask a server on the internet, or stream without an end.
_NOT_CALLED = re.compile(r"/(search|recommended|lookup/.*|stream|version)$")


@dataclass(frozen=True)
class Title:
    """One movie and one show of a library, with everything that belongs to them."""

    name: str
    movie: uuid.UUID
    movie_file: uuid.UUID
    show: uuid.UUID
    season: uuid.UUID
    episode: uuid.UUID
    watched_episode: uuid.UUID
    episode_file: uuid.UUID
    torrent: uuid.UUID

    def secrets(self) -> set[str]:
        ids = (
            self.movie,
            self.movie_file,
            self.show,
            self.season,
            self.episode,
            self.episode_file,
            self.torrent,
        )
        return {self.name, *(str(value) for value in ids)}


async def _title(
    db: AsyncSession, user: User, watchlist: Watchlist, name: str
) -> Title:
    title = Title(name, *(uuid.uuid4() for _ in range(8)))
    now = datetime.now(UTC)
    common = {"metadata_provider": "native", "library": name, "overview": ""}
    db.add_all(
        [
            Torrent(
                id=title.torrent,
                status=TorrentStatus.downloading,
                title=f"{name}.Release",
                quality=Quality.hd,
                hash=uuid.uuid4().hex + "0" * 8,
                usenet=False,
            ),
            Movie(
                id=title.movie,
                external_id=f"m-{name}",
                name=f"{name} Movie",
                year=1925,
                release_date=datetime.now(UTC).date() + timedelta(days=3),
                genres=[f"{name} genre"],
                **common,
            ),
            Show(
                id=title.show,
                external_id=f"s-{name}",
                name=f"{name} Show",
                year=1925,
                **common,
            ),
            Season(id=title.season, show_id=title.show, number=1),
            *(
                Episode(
                    id=episode_id,
                    season_id=title.season,
                    number=number,
                    title=f"{name} Episode",
                    air_date=datetime.now(UTC).date() + timedelta(days=2),
                )
                for number, episode_id in enumerate(
                    (title.watched_episode, title.episode), 1
                )
            ),
            MovieFile(
                id=title.movie_file,
                movie_id=title.movie,
                quality=Quality.hd,
                torrent_id=title.torrent,
                import_status=ImportOutcome.imported,
            ),
            EpisodeFile(
                id=title.episode_file,
                episode_id=title.episode,
                quality=Quality.hd,
                torrent_id=title.torrent,
                import_status=ImportOutcome.imported,
            ),
        ]
    )
    # These tables have no ORM relation that gives the order.
    await db.flush()
    db.add_all(
        [
            PlaybackProgress(
                user_id=user.id,
                movie_file_id=title.movie_file,
                position_ms=60_000,
                duration_ms=600_000,
                completed=False,
                updated_at=now,
            ),
            MediaWatchState(
                user_id=user.id,
                episode_id=title.watched_episode,
                watched=True,
                source="derived",
                watched_at=now,
            ),
            *(
                WatchlistItem(
                    watchlist_id=watchlist.id, position=position, **{kind: media_id}
                )
                for position, (kind, media_id) in enumerate(
                    (
                        ("movie_id", title.movie),
                        ("show_id", title.show),
                        ("episode_id", title.episode),
                    ),
                    0 if name == "Public" else 3,
                )
            ),
        ]
    )
    return title


class Client:
    def __init__(self, run_async: Callable, token: str) -> None:
        self._run = run_async
        self._headers = {"Authorization": f"Bearer {token}"}

    def __call__(self, method: str, path: str, **options) -> httpx2.Response:
        async def call() -> httpx2.Response:
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url="http://test"
            ) as client:
                return await client.request(
                    method, API + path, headers=self._headers, **options
                )

        return self._run(call())


@dataclass
class World:
    call: Client
    public: Title
    secret: Title
    watchlist: uuid.UUID
    calendar_secret: str


@pytest.fixture
def world(
    session_factory: async_sessionmaker[AsyncSession],
    run_async: Callable,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[World]:
    cfg = MiraMediaConfig()
    monkeypatch.setattr(cfg.watchlists.native, "enabled", True)
    monkeypatch.setattr(cfg.streams, "enabled", True)
    for module in (movies_router, shows_router):
        # The options of a user without a limit.
        monkeypatch.setitem(
            module._FACETS_CACHE,
            "all",
            {"libraries": ["Secret"], "genres": [], "decades": []},
        )

    async def session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as db:
            try:
                yield db
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    async def seed() -> World:
        async with session_factory() as db:
            user = User(
                id=uuid.uuid4(),
                email="limited@example.com",
                hashed_password="x",
                is_active=True,
                is_verified=True,
                movie_libraries=["Public"],
                show_libraries=["Public"],
            )
            watchlist = Watchlist(id=uuid.uuid4(), user_id=user.id, name="Mine")
            db.add_all([user, watchlist])
            await db.flush()
            public = await _title(db, user, watchlist, "Public")
            secret = await _title(db, user, watchlist, "Secret")
            await db.flush()
            _, calendar_secret = await create_calendar_link(
                db, user.id, name="Phone", expires_at=None
            )
            token = await get_jwt_strategy().write_token(user)
            await db.commit()
        client = Client(run_async, token)
        return World(client, public, secret, watchlist.id, calendar_secret)

    monkeypatch.setitem(app.dependency_overrides, get_session, session)
    invalidate_auth_cache()
    yield run_async(seed())
    invalidate_auth_cache()


def _values(title: Title, watchlist: uuid.UUID) -> dict[str, str]:
    return {
        "movie_id": str(title.movie),
        "show_id": str(title.show),
        "season_id": str(title.season),
        "episode_id": str(title.episode),
        "torrent_id": str(title.torrent),
        "file_id": str(title.movie_file),
        "media_id": str(title.movie),
        "media_kind": "movie",
        "watchlist_id": str(watchlist),
        "language": "en",
        "segment_name": "segment_00000.ts",
        "start": datetime.now(UTC).date().isoformat(),
        "end": (datetime.now(UTC).date() + timedelta(days=30)).isoformat(),
        "days": "30",
    }


def test_no_get_route_tells_about_a_hidden_library(world: World) -> None:
    called = 0
    for path, operations in app.openapi()["paths"].items():
        path = path.removeprefix(API)
        operation = operations.get("get")
        if operation is None or _NOT_CALLED.search(path) or "/api/v3" in path:
            continue
        names = {
            p["name"]
            for p in operation.get("parameters", [])
            if p["in"] == "path" or p.get("required")
        }
        answers = {}
        for title in (world.public, world.secret):
            values = _values(title, world.watchlist)
            if not names <= values.keys():
                break
            url = path.format(**values)
            query = {name: values[name] for name in names if f"{{{name}}}" not in path}
            answers[title.name] = world.call("GET", url, params=query)
        if len(answers) < 2:
            continue
        called += 1
        for answer in answers.values():
            assert answer.status_code != 500, f"{path}: {answer.text}"
            assert "Secret" not in answer.text, f"{path}: {answer.text}"
        # The caller sent the hidden IDs itself only in the other request.
        found = {s for s in world.secret.secrets() if s in answers["Public"].text}
        assert not found, f"{path}: {found}"
        titled = names & {
            "movie_id",
            "show_id",
            "season_id",
            "episode_id",
            "torrent_id",
        }
        if titled and answers["Secret"].status_code != 403:
            assert answers["Secret"].status_code == 404, f"{path}: {answers}"
    assert called > 40


def test_the_lists_have_the_other_library(world: World) -> None:
    call = world.call
    for path in (
        "/movies",
        "/shows",
        "/torrents",
        "/movies/facets",
        "/playback/continue",
        "/playback/watch-next",
        f"/watchlists/{world.watchlist}",
    ):
        answer = call("GET", path)
        assert answer.status_code == 200, path
        assert "Public" in answer.text, f"{path}: {answer.text}"
        assert "Secret" not in answer.text, f"{path}: {answer.text}"
    assert call("GET", "/movies").headers["X-Total-Count"] == "1"
    summary = call("GET", "/dashboard/summary").json()
    assert (summary["movies"], summary["shows"], summary["torrents"]) == (1, 1, 1)
    feed = call("GET", f"/calendar/feed/{world.calendar_secret}.ics").text
    assert "Public Movie" in feed
    assert "Secret" not in feed


def test_a_hidden_title_cannot_be_changed(world: World) -> None:
    call, secret = world.call, world.secret
    movie = {"media_kind": "movie", "media_id": str(secret.movie)}
    answers = [
        call("PUT", "/playback/watched", json={**movie, "watched": True}),
        call(
            "PUT",
            "/playback/progress",
            json={
                **movie,
                "file_id": str(secret.movie_file),
                "position_ms": 9000,
                "duration_ms": 90_000,
            },
        ),
        call(
            "PUT",
            "/playback/watched/show",
            json={"show_id": str(secret.show), "watched": True},
        ),
        call(
            "PUT",
            "/playback/watched/season",
            json={"show_id": str(secret.show), "season_number": 1, "watched": True},
        ),
    ]
    assert [answer.status_code for answer in answers] == [404] * 4, answers
    assert call("POST", "/movies", params={"movie_id": "m-Secret"}).status_code == 403

    batch = call("POST", "/seasons/files/batch", json=[str(secret.season)])
    assert str(secret.episode_file) not in batch.text, batch.text


def test_the_order_of_a_watchlist_can_change(world: World) -> None:
    path = f"/watchlists/{world.watchlist}"
    items = world.call("GET", path).json()["items"]
    order = [item["id"] for item in reversed(items)]
    answer = world.call("PUT", f"{path}/items/order", json={"item_ids": order})
    assert answer.status_code == 200, answer.text
    assert [item["id"] for item in answer.json()["items"]] == order
    refused = world.call(
        "POST",
        f"{path}/items",
        json={"media_kind": "movie", "media_id": str(world.secret.movie)},
    )
    assert refused.status_code == 404, refused.text


def test_only_an_administrator_changes_the_limit(
    world: World, db: AsyncSession, run_async: Callable
) -> None:
    answer = world.call("PATCH", "/users/me", json={"movie_libraries": None})
    assert answer.status_code == 200
    assert answer.json()["movie_libraries"] == ["Public"]

    async def add_admin() -> tuple[str, uuid.UUID]:
        admin = User(
            id=uuid.uuid4(),
            email="admin@example.com",
            hashed_password="x",
            is_active=True,
            is_verified=True,
            is_superuser=True,
            # A limit of an administrator has no effect.
            movie_libraries=[],
        )
        db.add(admin)
        await db.commit()
        return await get_jwt_strategy().write_token(admin), admin.id

    token, _ = run_async(add_admin())
    admin = Client(world.call._run, token)
    assert admin("GET", "/movies").headers["X-Total-Count"] == "2"
    limited = answer.json()["id"]
    changed = admin("PATCH", f"/users/{limited}", json={"movie_libraries": None})
    assert changed.json()["movie_libraries"] is None
    assert world.call("GET", "/movies").headers["X-Total-Count"] == "2"
    assert world.call("GET", "/shows").headers["X-Total-Count"] == "1"
