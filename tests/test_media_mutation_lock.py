from __future__ import annotations

import asyncio
import re
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import httpx2
import pytest

from miramedia.config import LibraryItem, NamingConfig
from miramedia.exceptions import ConflictError
from miramedia.media_mutation_lock import (
    media_lock_key,
    media_mutation_lock,
    media_mutation_locks,
    mutate_media_files,
)
from miramedia.shows.schemas import Episode, EpisodeId, EpisodeNumber
from tests.fakes import build_movie_service, build_show_service
from tests.fakes.repositories import (
    FakeMovieRepository,
    FakeShowRepository,
    make_movie,
    make_show,
)


@pytest.fixture(autouse=True)
def _media_locks_without_postgres() -> None:
    """These tests use the real locks on a fake engine."""


@pytest.fixture(autouse=True)
def _slots_of_this_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "miramedia.media_mutation_lock._mutation_slots", asyncio.Semaphore(4)
    )


class FakeConnection:
    def __init__(self, *, acquired: bool = True, fail_unlock: bool = False):
        self.acquired = acquired
        self.fail_unlock = fail_unlock
        self.statements: list[str] = []
        self.invalidated = False
        self.closed = False
        self.isolation_level = None

    async def execution_options(self, **kwargs):
        self.isolation_level = kwargs.get("isolation_level")
        return self

    async def scalar(self, statement, _params):
        sql = str(statement)
        self.statements.append(sql)
        if "try_advisory_lock" in sql:
            return self.acquired
        if self.fail_unlock:
            raise RuntimeError
        return True

    async def invalidate(self):
        self.invalidated = True

    async def close(self):
        self.closed = True


class FakeEngine:
    def __init__(self, connection):
        self.connection = connection

    async def connect(self):
        return self.connection


def test_logical_media_lock_is_stable_and_title_scoped():
    first = uuid4()
    assert media_lock_key("movie", first) == media_lock_key("movie", first)
    assert media_lock_key("movie", first) != media_lock_key("episode", first)
    assert media_lock_key("movie", first) != media_lock_key("movie", uuid4())


def test_busy_media_lock_returns_without_waiting():
    connection = FakeConnection(acquired=False)
    with patch("miramedia.database.engine", FakeEngine(connection)):

        async def run():
            async with media_mutation_lock("movie", uuid4()) as acquired:
                assert acquired is False

        asyncio.run(run())
    assert connection.closed
    assert connection.isolation_level == "AUTOCOMMIT"
    assert not any("advisory_unlock" in sql for sql in connection.statements)


def test_lock_is_released_after_error_and_cancellation():
    for error in (RuntimeError("boom"), asyncio.CancelledError()):
        connection = FakeConnection()
        with patch("miramedia.database.engine", FakeEngine(connection)):

            async def run(error=error):
                async with media_mutation_lock("movie", uuid4()) as acquired:
                    assert acquired
                    raise error

            try:
                asyncio.run(run())
            except (RuntimeError, asyncio.CancelledError):
                pass
        assert any("advisory_unlock" in sql for sql in connection.statements)
        assert connection.closed


def test_uncertain_unlock_invalidates_connection():
    connection = FakeConnection(fail_unlock=True)
    with patch("miramedia.database.engine", FakeEngine(connection)):

        async def run():
            async with media_mutation_lock("movie", uuid4()):
                pass

        asyncio.run(run())
    assert connection.invalidated
    assert connection.closed


class SharedLockConnection(FakeConnection):
    """A session of a lock server. Closing it does not release its locks."""

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.keys: set[int] = set()

    async def scalar(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        held, changed = self.engine.held, self.engine.changed
        async with changed:
            if "advisory_unlock_all" in sql:
                await self._release(set(self.keys))
                return None
            key = params["key"]
            if "advisory_unlock" in sql:
                await self._release({key})
                return True
            if "try_advisory_lock" in sql and key in held:
                return False
            await self._acquire(key)
            return True

    async def exec_driver_sql(self, sql):
        """Run the block that locks each array element in storage order."""
        self.statements.append(sql)
        assert "FOREACH" in sql
        assert "pg_advisory_lock(" in sql
        keys = re.search(r"'\{([-\d,]+)\}'", sql)
        assert keys
        async with self.engine.changed:
            for key in keys[1].split(","):
                await self._acquire(int(key))

    async def _acquire(self, key):
        self.engine.lock_calls = len(self.statements)
        await self.engine.changed.wait_for(lambda: key not in self.engine.held)
        self.engine.held.add(key)
        self.keys.add(key)

    async def _release(self, keys):
        self.engine.on_release()
        self.engine.held -= keys
        self.keys -= keys
        self.engine.changed.notify_all()

    async def invalidate(self):
        await super().invalidate()
        async with self.engine.changed:
            await self._release(set(self.keys))

    async def close(self):
        await super().close()
        self.engine.open_connections -= 1
        self.engine.pool.release()


class SharedLockEngine:
    def __init__(self, pool_size: int = 40):
        self.pool = asyncio.Semaphore(pool_size)
        self.lock_calls = 0
        self.held: set[int] = set()
        self.changed = asyncio.Condition()
        self.open_connections = 0
        self.most_connections = 0
        self.on_release: Callable[[], None] = lambda: None

    async def connect(self):
        await self.pool.acquire()
        self.open_connections += 1
        self.most_connections = max(self.most_connections, self.open_connections)
        return SharedLockConnection(self)


def test_prune_and_encode_contend_on_same_title_but_not_other_titles():
    engine = SharedLockEngine()
    movie_id = uuid4()
    other_movie_id = uuid4()
    with patch("miramedia.database.engine", engine):

        async def run():
            async with media_mutation_lock("movie", movie_id) as prune_acquired:
                async with media_mutation_lock("movie", movie_id) as encode_acquired:
                    assert prune_acquired
                    assert not encode_acquired
                async with media_mutation_lock(
                    "movie", other_movie_id
                ) as other_acquired:
                    assert other_acquired

        asyncio.run(run())
    assert not engine.held


def test_holders_of_all_and_of_one_episode_do_not_deadlock():
    engine = SharedLockEngine()
    episodes = [uuid4() for _ in range(20)]
    completed = []

    async def hold(name, lock):
        async with lock:
            await asyncio.sleep(0)
        completed.append(name)

    async def run():
        async with asyncio.timeout(5):
            await asyncio.gather(
                *(
                    task
                    for turn in range(10)
                    for task in (
                        hold(
                            "all",
                            media_mutation_locks([("episode", e) for e in episodes]),
                        ),
                        hold(
                            "all",
                            media_mutation_locks(
                                [("episode", e) for e in reversed(episodes)]
                            ),
                        ),
                        hold(
                            "one",
                            media_mutation_lock("episode", episodes[turn], wait=True),
                        ),
                    )
                )
            )

    with patch("miramedia.database.engine", engine):
        asyncio.run(run())
    assert len(completed) == 30
    assert not engine.held


def test_repeated_media_id_is_locked_and_released_once():
    engine = SharedLockEngine()
    episode = uuid4()

    async def run():
        async with (
            asyncio.timeout(1),
            media_mutation_locks([("episode", episode)] * 2),
        ):
            assert engine.held == {media_lock_key("episode", episode)}

    with patch("miramedia.database.engine", engine):
        asyncio.run(run())
    assert not engine.held


def test_cancelled_wait_gives_back_the_locks_that_it_already_has():
    engine = SharedLockEngine()
    first, second = sorted(
        (uuid4(), uuid4()), key=lambda item: media_lock_key("episode", item)
    )

    async def run():
        async with media_mutation_lock("episode", second):
            with pytest.raises(TimeoutError):
                async with (
                    asyncio.timeout(0.05),
                    media_mutation_locks([("episode", first), ("episode", second)]),
                ):
                    pytest.fail("the second lock is busy")
            assert engine.held == {media_lock_key("episode", second)}

    with patch("miramedia.database.engine", engine):
        asyncio.run(run())
    assert not engine.held
    assert engine.open_connections == 0


def test_locks_of_a_long_show_need_one_round_trip():
    engine = SharedLockEngine()
    episodes = [uuid4() for _ in range(600)]

    async def run():
        async with media_mutation_locks([("episode", e) for e in episodes]):
            assert len(engine.held) == 600

    with patch("miramedia.database.engine", engine):
        asyncio.run(run())
    assert engine.lock_calls == 1
    assert not engine.held


def test_parallel_mutations_leave_pool_connections_for_their_own_work():
    engine = SharedLockEngine(pool_size=10)

    async def mutate():
        async with asyncio.timeout(1), engine.pool:
            await asyncio.sleep(0.001)

    async def run():
        async with asyncio.timeout(5):
            await asyncio.gather(
                *(
                    mutate_media_files(RequestSession(), "movie", [uuid4()], mutate)
                    for _ in range(40)
                )
            )

    with patch("miramedia.database.engine", engine):
        asyncio.run(run())
    assert engine.most_connections < 10
    assert not engine.held


def test_mutation_without_a_free_slot_is_a_conflict(monkeypatch):
    engine = SharedLockEngine()
    monkeypatch.setattr("miramedia.media_mutation_lock.MEDIA_LOCK_WAIT_SECONDS", 0.05)
    changed = []

    async def run():
        finish = asyncio.Event()

        async def change():
            changed.append(1)

        def start(mutate):
            return asyncio.create_task(
                mutate_media_files(RequestSession(), "movie", [uuid4()], mutate)
            )

        running = [start(finish.wait) for _ in range(4)]
        await asyncio.sleep(0)
        with pytest.raises(ConflictError):
            await start(change)
        assert not changed
        finish.set()
        await asyncio.gather(*running)
        await start(change)

    with patch("miramedia.database.engine", engine):
        asyncio.run(run())
    assert changed == [1]
    assert engine.open_connections == 0


class RequestSession:
    """Record whether the request holds a database transaction."""

    def __init__(self) -> None:
        self.transaction_open = False

    async def commit(self) -> None:
        self.transaction_open = False

    async def rollback(self) -> None:
        self.transaction_open = False

    async def close(self) -> None:
        self.transaction_open = False


class MovieRepository(FakeMovieRepository):
    def __init__(self) -> None:
        super().__init__()
        self.db = RequestSession()

    async def get_movie_by_id(self, *, movie_id):
        self.db.transaction_open = True
        movie = await super().get_movie_by_id(movie_id=movie_id)
        return movie.model_copy() if movie else None

    async def get_torrents_by_movie_id(self, *, movie_id):
        return self.torrents_by_movie.get(movie_id, [])

    async def get_movie_file_by_id(self, file_id):
        return self.movie_files.get(file_id)

    async def delete_movie(self, movie_id):
        self.movies.pop(movie_id, None)

    async def delete_movie_file(self, file_id):
        self.movie_files.pop(file_id, None)

    async def set_movie_library(self, *, movie_id, library):
        self.movies[movie_id].library = library


class ShowRepository(FakeShowRepository):
    def __init__(self) -> None:
        super().__init__()
        self.db = RequestSession()

    async def get_episode_file_by_id(self, file_id):
        self.db.transaction_open = True
        return self.episode_files.get(file_id)

    async def get_show_by_id(self, *, show_id):
        self.db.transaction_open = True
        show = await super().get_show_by_id(show_id=show_id)
        return show.model_copy() if show else None

    async def get_season(self, *, season_id):
        self.db.transaction_open = True
        return await super().get_season(season_id=season_id)

    async def get_torrents_by_show_id(self, *, show_id):
        return self.torrents_by_show.get(show_id, [])

    async def delete_show(self, *, show_id):
        self.shows.pop(show_id, None)

    async def set_show_library(self, *, show_id, library):
        self.shows[show_id].library = library

    async def get_episode(self, episode_id):
        return self.episodes[episode_id]

    async def get_season_by_episode(self, episode_id):
        return next(
            season
            for season in self.seasons.values()
            if any(episode.id == episode_id for episode in season.episodes)
        )

    async def delete_episode_file(self, file_id):
        self.episode_files.pop(file_id, None)


class Library:
    """One movie and one episode on disk, behind the real routes and services."""

    def __init__(self, tmp_path: Path) -> None:
        self.engine = SharedLockEngine()
        self.default = tmp_path / "movies"
        self.other = tmp_path / "other"
        self.movie = make_movie()
        self.movies = MovieRepository()
        self.movies.add_movie(self.movie)
        self.movie_service = build_movie_service(movie_repo=self.movies)[0]
        self.show = make_show()
        self.episode_id = self.show.seasons[0].episodes[0].id
        self.shows = ShowRepository()
        self.shows.add_show(self.show)
        self.show_service = build_show_service(show_repo=self.shows)[0]
        self.config = SimpleNamespace(
            misc=SimpleNamespace(
                movie_directory=self.default,
                movie_libraries=[LibraryItem(name="Other", path=str(self.other))],
                show_directory=tmp_path / "shows",
                show_libraries=[LibraryItem(name="Other", path=str(self.other))],
                naming=NamingConfig(),
            )
        )

    def movie_video(self, library: Path | None = None) -> Path:
        folder = self.movie_service._folder_name(self.movie)
        return (library or self.default) / folder / "title.mkv"

    def show_video(self) -> Path:
        season = self.show_service.get_root_season_directory(self.show, 1)
        return season / "title.mkv"

    def set_episode_count(self, count: int) -> None:
        season = self.show.seasons[0]
        season.episodes = [
            Episode(id=EpisodeId(uuid4()), number=EpisodeNumber(n + 1), title="Episode")
            for n in range(count)
        ]
        self.shows.episodes.clear()
        self.shows.add_show(self.show)

    def add_file(self, files: dict, video: Path, **owner: UUID) -> UUID:
        file_id = uuid4()
        files[file_id] = SimpleNamespace(
            id=file_id, torrent_id=None, source_info_hash=None, quality=None, **owner
        )
        write_video(video)
        return file_id


def write_video(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")


@pytest.fixture
def library(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    override_dependency: Callable[[Callable, object], None],
) -> Library:
    from miramedia.auth.users import current_active_user, current_superuser
    from miramedia.database import get_session
    from miramedia.movies.dependencies import get_movie_service
    from miramedia.shows.dependencies import get_show_service

    lib = Library(tmp_path)

    async def no_session():
        yield None

    override_dependency(get_session, no_session)
    override_dependency(current_active_user, lambda: None)
    override_dependency(current_superuser, lambda: None)
    override_dependency(get_movie_service, lambda: lib.movie_service)
    override_dependency(get_show_service, lambda: lib.show_service)
    for module in ("movies.service", "shows.service", "naming"):
        monkeypatch.setattr(f"miramedia.{module}.MiraMediaConfig", lambda: lib.config)
    for module, stems in (("movies.service", "movie"), ("shows.files", "episode")):
        service = f"miramedia.{module}"
        monkeypatch.setattr(
            f"{service}.{stems}_file_stem_candidates",
            lambda *_args, **_kwargs: ["title"],
        )
        monkeypatch.setattr(f"{service}.NameParts.from_row", lambda _row: None)
    monkeypatch.setattr("miramedia.media_state.refresh_media_state", AsyncMock())
    monkeypatch.setattr("miramedia.database.engine", lib.engine)
    return lib


def run_with_client(
    scenario: Callable[[httpx2.AsyncClient], Awaitable[None]],
) -> None:
    from miramedia.main import app

    async def run() -> None:
        async with (
            asyncio.timeout(10),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://testserver/api/v1",
            ) as client,
        ):
            await scenario(client)

    asyncio.run(run())


def delete_movie_case(lib: Library) -> tuple[Any, ...]:
    write_video(lib.movie_video())
    url = f"/movies/{lib.movie.id}?delete_files_on_disk=true"
    return "DELETE", url, 204, ("movie", lib.movie.id), lib.movie_video(), lib.movies


def move_movie_case(lib: Library) -> tuple[Any, ...]:
    write_video(lib.movie_video())
    url = f"/movies/{lib.movie.id}/move-library?target_library=Other"
    return "POST", url, 200, ("movie", lib.movie.id), lib.movie_video(), lib.movies


def delete_movie_file_case(lib: Library) -> tuple[Any, ...]:
    video = lib.movie_video()
    file_id = lib.add_file(lib.movies.movie_files, video, movie_id=lib.movie.id)
    url = f"/movies/{lib.movie.id}/files/{file_id}"
    return "DELETE", url, 204, ("movie", lib.movie.id), video, lib.movies


def delete_episode_file_case(lib: Library) -> tuple[Any, ...]:
    video = lib.show_video()
    file_id = lib.add_file(lib.shows.episode_files, video, episode_id=lib.episode_id)
    url = f"/episodes/files/{file_id}"
    return "DELETE", url, 204, ("episode", lib.episode_id), video, lib.shows


def show_case(lib: Library, method: str, url: str, success: int) -> tuple[Any, ...]:
    """Another holder has the lock of the last episode only."""
    lib.set_episode_count(3)
    video = lib.show_video()
    write_video(video)
    last = lib.show.seasons[0].episodes[-1].id
    return method, url, success, ("episode", last), video, lib.shows


def delete_show_case(lib: Library) -> tuple[Any, ...]:
    url = f"/shows/{lib.show.id}?delete_files_on_disk=true"
    return show_case(lib, "DELETE", url, 204)


def move_show_case(lib: Library) -> tuple[Any, ...]:
    url = f"/shows/{lib.show.id}/move-library?target_library=Other"
    return show_case(lib, "POST", url, 200)


def delete_season_case(lib: Library) -> tuple[Any, ...]:
    return show_case(lib, "DELETE", f"/seasons/{lib.show.seasons[0].id}", 204)


ROUTES = pytest.mark.parametrize(
    "case",
    [
        delete_movie_case,
        move_movie_case,
        delete_movie_file_case,
        delete_episode_file_case,
        delete_show_case,
        move_show_case,
        delete_season_case,
    ],
)


@ROUTES
def test_route_waits_for_media_lock_before_it_changes_files(library, case):
    method, url, success, lock, video, repository = case(library)
    left_open: list[bool] = []

    async def scenario(client):
        async with media_mutation_lock(*lock) as acquired:
            assert acquired
            request = asyncio.create_task(client.request(method, url))
            await asyncio.sleep(0.2)
            assert video.exists()
            assert not request.done()
            assert not repository.db.transaction_open
        library.engine.on_release = lambda: left_open.append(
            repository.db.transaction_open
        )
        response = await request
        assert response.status_code == success, response.text

    run_with_client(scenario)
    assert not video.exists()
    assert not library.engine.held
    # The next holder must see the committed result.
    assert left_open == [False]


@ROUTES
def test_route_answers_conflict_when_media_lock_stays_busy(library, case, monkeypatch):
    method, url, _success, lock, video, _repository = case(library)
    monkeypatch.setattr("miramedia.media_mutation_lock.MEDIA_LOCK_WAIT_SECONDS", 0.05)

    async def scenario(client):
        async with media_mutation_lock(*lock):
            response = await client.request(method, url)
        assert response.status_code == 409

    run_with_client(scenario)
    assert video.exists()
    assert not library.engine.held


def test_delete_after_wait_uses_the_library_that_a_move_set(library):
    write_video(library.movie_video())
    moved = library.movie_video(library.other)

    async def scenario(client):
        async with media_mutation_lock("movie", library.movie.id):
            request = asyncio.create_task(
                client.delete(f"/movies/{library.movie.id}?delete_files_on_disk=true")
            )
            await asyncio.sleep(0.2)
            write_video(moved)
            library.movies.movies[library.movie.id].library = "Other"
        assert (await request).status_code == 204

    run_with_client(scenario)
    assert not moved.exists()


@pytest.mark.parametrize("episodes", [0, 600])
@pytest.mark.parametrize("case", [delete_show_case, move_show_case, delete_season_case])
def test_show_routes_need_one_lock_connection_for_any_size(library, case, episodes):
    method, url, success, _lock, video, _repository = case(library)
    library.set_episode_count(episodes)

    async def scenario(client):
        response = await client.request(method, url)
        assert response.status_code == success, response.text

    run_with_client(scenario)
    assert not video.exists()
    assert library.engine.most_connections == 1
    assert library.engine.open_connections == 0
    assert not library.engine.held


def test_wait_for_many_busy_episodes_has_one_total_limit(library, monkeypatch):
    method, url, _success, _lock, video, _repository = delete_show_case(library)
    monkeypatch.setattr("miramedia.media_mutation_lock.MEDIA_LOCK_WAIT_SECONDS", 0.3)
    keys = sorted(
        media_lock_key("episode", episode.id)
        for episode in library.show.seasons[0].episodes
    )

    async def release_one_by_one():
        # Each wait is shorter than the limit. The sum is longer.
        for key in keys:
            await asyncio.sleep(0.2)
            async with library.engine.changed:
                library.engine.held.discard(key)
                library.engine.changed.notify_all()

    async def scenario(client):
        library.engine.held.update(keys)
        response, _ = await asyncio.gather(
            client.request(method, url), release_one_by_one()
        )
        assert response.status_code == 409

    run_with_client(scenario)
    assert video.exists()
    assert not library.engine.held


def test_failed_move_releases_media_lock(library):
    write_video(library.movie_video())

    async def scenario(client):
        response = await client.post(
            f"/movies/{library.movie.id}/move-library?target_library=Unknown"
        )
        assert response.status_code == 400

    run_with_client(scenario)
    assert not library.engine.held


def test_cancelled_move_keeps_media_lock_until_files_settle(library, monkeypatch):
    write_video(library.movie_video())
    started, finish = threading.Event(), threading.Event()
    link_tree = library.movie_service._link_tree

    def slow_link_tree(*args):
        started.set()
        assert finish.wait(5)
        return link_tree(*args)

    monkeypatch.setattr(library.movie_service, "_link_tree", slow_link_tree)

    async def scenario(client):
        request = asyncio.create_task(
            client.post(f"/movies/{library.movie.id}/move-library?target_library=Other")
        )
        try:
            assert await asyncio.to_thread(started.wait, 5)
            assert not library.movies.db.transaction_open
            request.cancel()
            await asyncio.sleep(0.05)
            async with media_mutation_lock("movie", library.movie.id) as acquired:
                assert not acquired
        finally:
            finish.set()
        with pytest.raises(asyncio.CancelledError):
            await request
        async with media_mutation_lock("movie", library.movie.id) as acquired:
            assert acquired

    run_with_client(scenario)
    assert library.movie_video(library.other).exists()
    assert not library.movie_video().exists()
