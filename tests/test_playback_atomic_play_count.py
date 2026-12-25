from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql

from miramedia.playback.models import WatchStateSource
from miramedia.playback.repository import (
    PlaybackRepository,
    _play_count_increment_statement,
    user_row_lock_statement,
)
from miramedia.playback.schemas import (
    MediaKind,
    PlaybackProgress,
    PlaybackProgressUpsert,
    WatchState,
)
from miramedia.playback.service import PlaybackService
from tests.fakes.repositories import FakePlaybackRepository


def test_play_count_increment_is_a_database_atomic_upsert() -> None:
    statement = _play_count_increment_statement(
        uuid4(), MediaKind.movie, uuid4(), datetime.now(UTC)
    )
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT" in sql
    assert "play_count = (media_watch_state.play_count +" in sql
    assert "play_count" in statement.compile(dialect=postgresql.dialect()).params
    assert statement.compile(dialect=postgresql.dialect()).params["play_count"] == 1


def test_manual_watch_insert_starts_with_one_play() -> None:
    result = MagicMock()
    result.scalar_one_or_none.return_value = uuid4()
    db = SimpleNamespace(execute=AsyncMock(return_value=result), commit=AsyncMock())
    repository = PlaybackRepository(db)
    repository._get_watch_state_row = AsyncMock(
        return_value=SimpleNamespace(play_count=1)
    )
    asyncio.run(
        repository.set_watched(
            user_id=uuid4(), media_kind=MediaKind.movie, media_id=uuid4(), watched=True
        )
    )
    statement = db.execute.await_args.args[0]
    params = statement.compile(dialect=postgresql.dialect()).params
    assert params["play_count"] == 1


def _movie_service(repo: FakePlaybackRepository) -> PlaybackService:
    movies = MagicMock()

    async def movie_file(_file_id: object) -> object:
        return object()

    movies.get_movie_file_by_id = movie_file
    return PlaybackService(repo, movies, MagicMock())


def _completion(file_id: object) -> PlaybackProgressUpsert:
    return PlaybackProgressUpsert(
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=95_000,
        duration_ms=100_000,
    )


def _partial(file_id: object) -> PlaybackProgressUpsert:
    return PlaybackProgressUpsert(
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=20_000,
        duration_ms=100_000,
    )


class _SplitReadRepository(FakePlaybackRepository):
    """Release both progress reads before either completion write."""

    def __init__(self) -> None:
        super().__init__()
        self._reads = asyncio.Barrier(2)
        self.split_reads = False

    async def get_progress(
        self,
        *,
        user_id: object,
        file_id: object,
        media_kind: MediaKind | None = None,
    ) -> PlaybackProgress | None:
        found = await super().get_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=media_kind,
        )
        if self.split_reads:
            await self._reads.wait()
        return found


def test_duplicate_first_completions_count_once() -> None:
    repo = _SplitReadRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=media_id
    )
    service = _movie_service(repo)
    repo.split_reads = True

    async def run() -> None:
        await asyncio.gather(
            service.upsert_progress(user_id=user_id, data=_completion(file_id)),
            service.upsert_progress(user_id=user_id, data=_completion(file_id)),
        )

    asyncio.run(run())
    key = repo._watch_key(user_id, MediaKind.movie, media_id)
    assert repo.watch_states[key].play_count == 1


def test_duplicate_completions_of_incomplete_row_count_once() -> None:
    repo = _SplitReadRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=media_id
    )
    repo.progress[repo._progress_key(user_id, file_id)] = PlaybackProgress(
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=20_000,
        duration_ms=100_000,
        completed=False,
        updated_at=datetime.now(UTC),
    )
    service = _movie_service(repo)
    repo.split_reads = True

    async def run() -> None:
        await asyncio.gather(
            service.upsert_progress(user_id=user_id, data=_completion(file_id)),
            service.upsert_progress(user_id=user_id, data=_completion(file_id)),
        )

    asyncio.run(run())
    key = repo._watch_key(user_id, MediaKind.movie, media_id)
    assert repo.watch_states[key].play_count == 1


def test_repeated_completed_updates_do_not_count() -> None:
    repo = _SplitReadRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=media_id
    )
    service = _movie_service(repo)

    async def run() -> None:
        await service.upsert_progress(user_id=user_id, data=_completion(file_id))
        repo.split_reads = True
        await asyncio.gather(
            service.upsert_progress(user_id=user_id, data=_completion(file_id)),
            service.upsert_progress(user_id=user_id, data=_completion(file_id)),
        )

    asyncio.run(run())
    key = repo._watch_key(user_id, MediaKind.movie, media_id)
    assert repo.watch_states[key].play_count == 1


def test_incomplete_to_complete_rewatch_counts_again() -> None:
    repo = FakePlaybackRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=media_id
    )
    service = _movie_service(repo)

    async def run() -> None:
        await service.upsert_progress(user_id=user_id, data=_completion(file_id))
        await service.upsert_progress(user_id=user_id, data=_partial(file_id))
        await service.upsert_progress(user_id=user_id, data=_completion(file_id))

    asyncio.run(run())
    key = repo._watch_key(user_id, MediaKind.movie, media_id)
    assert repo.watch_states[key].play_count == 2


def test_stale_progress_read_does_not_count_a_committed_completion() -> None:
    repo = FakePlaybackRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=media_id
    )
    progress_key = repo._progress_key(user_id, file_id)
    repo.progress[progress_key] = PlaybackProgress(
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=20_000,
        duration_ms=100_000,
        completed=False,
        updated_at=datetime.now(UTC),
    )
    watch_key = repo._watch_key(user_id, MediaKind.movie, media_id)

    async def stale_get_progress(
        *,
        user_id: object,
        file_id: object,
        media_kind: MediaKind | None = None,
    ) -> PlaybackProgress | None:
        found = repo.progress.get(repo._progress_key(user_id, file_id))
        if (
            found is not None
            and media_kind is not None
            and found.media_kind != media_kind
        ):
            found = None
        repo.progress[progress_key] = PlaybackProgress(
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
            updated_at=datetime.now(UTC),
        )
        repo.watch_states[watch_key] = WatchState(
            media_kind="movie",
            media_id=media_id,
            watched=True,
            source="derived",
            watched_at=datetime.now(UTC),
            play_count=1,
        )
        return found.model_copy() if found is not None else None

    repo.get_progress = stale_get_progress  # type: ignore[method-assign]
    service = _movie_service(repo)

    asyncio.run(service.upsert_progress(user_id=user_id, data=_completion(file_id)))
    assert repo.watch_states[watch_key].play_count == 1


def _sql(statement: object) -> str:
    compile_sql = getattr(statement, "compile", None)
    if compile_sql is None:
        return str(statement)
    return str(compile_sql(dialect=postgresql.dialect()))


class _Result:
    def __init__(self, value: object) -> None:
        self.value = value

    def scalar_one_or_none(self) -> object:
        return self.value

    def scalars(self) -> _Result:
        return self

    def first(self) -> object:
        return self.value

    def one(self) -> object:
        return self.value


class _RecordingSession:
    def __init__(self) -> None:
        self.statements: list[object] = []
        self.commits = 0
        self.commit_at: list[int] = []
        self.progress_row = SimpleNamespace(
            movie_file_id=uuid4(),
            episode_file_id=None,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
            updated_at=datetime.now(UTC),
        )
        self.watch_row = SimpleNamespace(
            source=WatchStateSource.manual,
            watched=True,
            watched_at=datetime.now(UTC),
            play_count=1,
            updated_at=datetime.now(UTC),
        )
        self.completed_value: bool | None = False

    async def execute(
        self, statement: object, *_args: object, **_kwargs: object
    ) -> _Result:
        self.statements.append(statement)
        sql = _sql(statement)
        if "FOR UPDATE" in sql:
            return _Result(uuid4())
        if "playback_progress" in sql and sql.startswith("INSERT"):
            return _Result(self.progress_row)
        if "movie_file.movie_id" in sql or "episode_file.episode_id" in sql:
            return _Result(uuid4())
        if sql.startswith("SELECT playback_progress.completed"):
            return _Result(self.completed_value)
        if "media_watch_state" in sql and sql.startswith("SELECT"):
            return _Result(self.watch_row)
        return _Result(None)

    async def commit(self) -> None:
        self.commits += 1
        self.commit_at.append(len(self.statements))

    async def flush(self) -> None:
        return None

    def sqls(self) -> list[str]:
        return [_sql(statement) for statement in self.statements]


def _assert_one_user_gate(session: _RecordingSession) -> None:
    sqls = session.sqls()
    locks = [sql for sql in sqls if "FOR UPDATE" in sql]
    assert locks == [sqls[0]]
    assert 'FROM "user"' in locks[0]
    assert session.commits == 1
    assert session.commit_at == [len(sqls)]


def test_user_row_lock_statement_is_for_update() -> None:
    sql = _sql(user_row_lock_statement(uuid4()))
    assert 'FROM "user"' in sql
    assert sql.strip().endswith("FOR UPDATE")


def test_upsert_gate_precedes_fresh_completion_read_until_commit() -> None:
    session = _RecordingSession()
    session.completed_value = True
    repository = PlaybackRepository(session)  # type: ignore[arg-type]
    file_id = uuid4()
    session.progress_row.movie_file_id = file_id

    asyncio.run(
        repository.upsert_progress(
            user_id=uuid4(),
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
        )
    )

    sqls = session.sqls()
    completed_at = next(
        index
        for index, sql in enumerate(sqls)
        if sql.startswith("SELECT playback_progress.completed")
    )
    insert_at = next(
        index
        for index, sql in enumerate(sqls)
        if "playback_progress" in sql and sql.startswith("INSERT")
    )
    assert completed_at < insert_at
    assert "play_count +" not in "\n".join(sqls)
    insert = session.statements[insert_at]
    assert insert.get_execution_options().get("populate_existing") is True
    _assert_one_user_gate(session)


def test_stale_derived_watch_row_cannot_overwrite_manual_state() -> None:
    session = _RecordingSession()
    session.watch_row = SimpleNamespace(
        source=WatchStateSource.derived,
        watched=True,
        watched_at=datetime.now(UTC),
        play_count=4,
        updated_at=datetime.now(UTC),
    )
    repository = PlaybackRepository(session)  # type: ignore[arg-type]

    async def execute(statement: object, *_args: object, **_kwargs: object) -> _Result:
        session.statements.append(statement)
        sql = _sql(statement)
        if "FOR UPDATE" in sql:
            return _Result(uuid4())
        if "playback_progress" in sql and sql.startswith("INSERT"):
            return _Result(session.progress_row)
        if "movie_file.movie_id" in sql:
            return _Result(uuid4())
        if sql.startswith("SELECT playback_progress.completed"):
            return _Result(False)
        if "media_watch_state" in sql and sql.startswith("SELECT"):
            if statement.get_execution_options().get("populate_existing") is True:
                session.watch_row.source = WatchStateSource.manual
            return _Result(session.watch_row)
        return _Result(None)

    session.execute = execute  # type: ignore[method-assign]
    asyncio.run(
        repository.upsert_progress(
            user_id=uuid4(),
            file_id=session.progress_row.movie_file_id,
            media_kind=MediaKind.movie,
            position_ms=20_000,
            duration_ms=100_000,
            completed=False,
        )
    )
    assert session.watch_row.source is WatchStateSource.manual
    assert session.watch_row.watched is True
    assert session.watch_row.play_count == 4
    _assert_one_user_gate(session)


def test_helpers_do_not_commit_or_lock_again() -> None:
    session = _RecordingSession()
    session.completed_value = False
    repository = PlaybackRepository(session)  # type: ignore[arg-type]
    locks = 0
    original_lock = repository._lock_user_row

    async def lock(user_id: object) -> None:
        nonlocal locks
        locks += 1
        await original_lock(user_id)  # type: ignore[arg-type]

    original_sync = repository._sync_derived_watch_state
    original_increment = repository._increment_play_count

    async def sync(**kwargs: object) -> None:
        assert session.commits == 0
        before = locks
        await original_sync(**kwargs)  # type: ignore[arg-type]
        assert locks == before
        assert session.commits == 0

    async def increment(*args: object, **kwargs: object) -> None:
        assert session.commits == 0
        before = locks
        await original_increment(*args, **kwargs)  # type: ignore[arg-type]
        assert locks == before
        assert session.commits == 0

    repository._lock_user_row = lock  # type: ignore[method-assign]
    repository._sync_derived_watch_state = sync  # type: ignore[method-assign]
    repository._increment_play_count = increment  # type: ignore[method-assign]
    asyncio.run(
        repository.upsert_progress(
            user_id=uuid4(),
            file_id=uuid4(),
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
        )
    )
    assert locks == 1
    _assert_one_user_gate(session)


def test_each_public_mutator_locks_the_user_before_its_write() -> None:
    user_id = uuid4()
    media_id = uuid4()
    file_id = uuid4()

    async def upsert(repository: PlaybackRepository) -> None:
        await repository.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=20_000,
            duration_ms=100_000,
            completed=False,
        )

    async def set_watched(repository: PlaybackRepository) -> None:
        await repository.set_watched(
            user_id=user_id,
            media_kind=MediaKind.movie,
            media_id=media_id,
            watched=True,
        )

    async def set_episodes(repository: PlaybackRepository) -> None:
        await repository.set_episodes_watched(
            user_id=user_id,
            episode_ids=[uuid4(), uuid4()],
            watched=True,
        )

    async def clear_override(repository: PlaybackRepository) -> None:
        await repository.clear_watched_override(
            user_id=user_id,
            media_kind=MediaKind.movie,
            media_id=media_id,
        )

    async def delete_one(repository: PlaybackRepository) -> None:
        await repository.delete_progress(user_id=user_id, file_id=file_id)

    async def delete_progress(repository: PlaybackRepository) -> None:
        await repository.delete_all_progress(user_id=user_id)

    async def delete_viewing(repository: PlaybackRepository) -> None:
        await repository.delete_all_viewing_state(user_id=user_id)

    calls = (
        upsert,
        set_watched,
        set_episodes,
        clear_override,
        delete_one,
        delete_progress,
        delete_viewing,
    )
    for call in calls:
        session = _RecordingSession()
        repository = PlaybackRepository(session)  # type: ignore[arg-type]
        asyncio.run(call(repository))
        _assert_one_user_gate(session)
        state_sql = session.sqls()[1]
        assert "FOR UPDATE" not in state_sql


def test_empty_episode_watch_does_not_lock() -> None:
    session = _RecordingSession()
    repository = PlaybackRepository(session)  # type: ignore[arg-type]
    asyncio.run(
        repository.set_episodes_watched(
            user_id=uuid4(),
            episode_ids=[],
            watched=True,
        )
    )
    assert session.statements == []
    assert session.commits == 0


def test_missing_user_row_does_not_mutate_without_the_gate() -> None:
    session = _RecordingSession()

    async def execute(statement: object, *_args: object, **_kwargs: object) -> _Result:
        session.statements.append(statement)
        return _Result(None)

    session.execute = execute  # type: ignore[method-assign]
    repository = PlaybackRepository(session)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="playback user row missing"):
        asyncio.run(
            repository.upsert_progress(
                user_id=uuid4(),
                file_id=uuid4(),
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
                completed=True,
            )
        )
    assert session.commits == 0
    assert len(session.statements) == 1
    assert "FOR UPDATE" in _sql(session.statements[0])


def _seed_movie(
    repo: FakePlaybackRepository, media_id: object, file_id: object
) -> None:
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=media_id
    )


def test_sibling_completions_share_one_user_gate_and_each_count() -> None:
    first = FakePlaybackRepository()
    second = FakePlaybackRepository(first.memory)
    user_id, media_id = uuid4(), uuid4()
    file_a, file_b = uuid4(), uuid4()
    _seed_movie(first, media_id, file_a)
    _seed_movie(first, media_id, file_b)
    entered = asyncio.Event()
    release = asyncio.Event()
    inside = 0
    max_inside = 0

    async def pause() -> None:
        nonlocal inside, max_inside
        inside += 1
        max_inside = max(max_inside, inside)
        entered.set()
        await release.wait()
        inside -= 1

    first.pause_after_gate_read = pause
    second.pause_after_gate_read = pause

    async def run() -> None:
        task_a = asyncio.create_task(
            first.upsert_progress(
                user_id=user_id,
                file_id=file_a,
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
                completed=True,
            )
        )
        await entered.wait()
        task_b = asyncio.create_task(
            second.upsert_progress(
                user_id=user_id,
                file_id=file_b,
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
                completed=True,
            )
        )
        for _ in range(8):
            await asyncio.sleep(0)
        assert task_b.done() is False
        assert max_inside == 1
        release.set()
        await task_a
        await task_b

    asyncio.run(run())
    key = first._watch_key(user_id, MediaKind.movie, media_id)
    assert first.watch_states[key].play_count == 2
    assert first.watch_states[key].watched is True
    assert first.gate_entries == [user_id]
    assert second.gate_entries == [user_id]


def test_two_users_do_not_share_the_playback_gate() -> None:
    first = FakePlaybackRepository()
    second = FakePlaybackRepository(first.memory)
    user_a, user_b = uuid4(), uuid4()
    media_a, media_b = uuid4(), uuid4()
    file_a, file_b = uuid4(), uuid4()
    _seed_movie(first, media_a, file_a)
    _seed_movie(first, media_b, file_b)
    release = asyncio.Event()
    inside = 0
    max_inside = 0

    async def pause() -> None:
        nonlocal inside, max_inside
        inside += 1
        max_inside = max(max_inside, inside)
        if inside == 2:
            release.set()
        await release.wait()
        inside -= 1

    first.pause_after_gate_read = pause
    second.pause_after_gate_read = pause

    async def run() -> None:
        await asyncio.wait_for(
            asyncio.gather(
                first.upsert_progress(
                    user_id=user_a,
                    file_id=file_a,
                    media_kind=MediaKind.movie,
                    position_ms=95_000,
                    duration_ms=100_000,
                    completed=True,
                ),
                second.upsert_progress(
                    user_id=user_b,
                    file_id=file_b,
                    media_kind=MediaKind.movie,
                    position_ms=95_000,
                    duration_ms=100_000,
                    completed=True,
                ),
            ),
            timeout=1,
        )

    asyncio.run(run())
    assert max_inside == 2
    assert first.memory.gates[user_a] is not first.memory.gates[user_b]
    assert (
        first.watch_states[
            first._watch_key(user_a, MediaKind.movie, media_a)
        ].play_count
        == 1
    )
    assert (
        second.watch_states[
            second._watch_key(user_b, MediaKind.movie, media_b)
        ].play_count
        == 1
    )


def test_cached_derived_row_does_not_overwrite_a_committed_manual_watch() -> None:
    stale = FakePlaybackRepository()
    manual = FakePlaybackRepository(stale.memory)
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(stale, media_id, file_id)
    key = stale._watch_key(user_id, MediaKind.movie, media_id)
    stale.watch_states[key] = WatchState(
        media_kind="movie",
        media_id=media_id,
        watched=True,
        source="derived",
        watched_at=datetime.now(UTC),
        play_count=3,
    )

    async def run() -> None:
        await stale.get_watched(
            user_id=user_id, media_kind=MediaKind.movie, media_id=media_id
        )
        await manual.set_watched(
            user_id=user_id,
            media_kind=MediaKind.movie,
            media_id=media_id,
            watched=False,
        )
        await stale.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=20_000,
            duration_ms=100_000,
            completed=False,
        )

    asyncio.run(run())
    assert stale.watch_states[key].source == "manual"
    assert stale.watch_states[key].watched is False
    assert stale.watch_states[key].play_count == 3


def test_manual_watch_after_incomplete_progress_keeps_count_history() -> None:
    repo = FakePlaybackRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(repo, media_id, file_id)

    async def run() -> None:
        await repo.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
        )
        await repo.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=20_000,
            duration_ms=100_000,
            completed=False,
        )
        await repo.set_watched(
            user_id=user_id,
            media_kind=MediaKind.movie,
            media_id=media_id,
            watched=True,
        )

    asyncio.run(run())
    state = repo.watch_states[repo._watch_key(user_id, MediaKind.movie, media_id)]
    assert state.source == "manual"
    assert state.watched is True
    assert state.play_count == 1


def test_full_delete_waits_for_the_first_progress_insert() -> None:
    writer = FakePlaybackRepository()
    deleter = FakePlaybackRepository(writer.memory)
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(writer, media_id, file_id)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause() -> None:
        entered.set()
        await release.wait()

    writer.pause_after_gate_read = pause

    async def run() -> None:
        task_w = asyncio.create_task(
            writer.upsert_progress(
                user_id=user_id,
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
                completed=True,
            )
        )
        await entered.wait()
        task_d = asyncio.create_task(deleter.delete_all_viewing_state(user_id=user_id))
        for _ in range(8):
            await asyncio.sleep(0)
        assert task_d.done() is False
        release.set()
        await task_w
        await task_d

    asyncio.run(run())
    assert writer._progress_key(user_id, file_id) not in writer.progress
    assert (
        writer._watch_key(user_id, MediaKind.movie, media_id) not in writer.watch_states
    )


def test_delete_then_first_insert_keeps_the_new_progress() -> None:
    repo = FakePlaybackRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(repo, media_id, file_id)

    async def run() -> None:
        await repo.delete_all_viewing_state(user_id=user_id)
        await repo.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
        )

    asyncio.run(run())
    assert repo.progress[repo._progress_key(user_id, file_id)].completed is True
    assert (
        repo.watch_states[
            repo._watch_key(user_id, MediaKind.movie, media_id)
        ].play_count
        == 1
    )


def test_single_file_delete_waits_for_progress_write() -> None:
    writer = FakePlaybackRepository()
    deleter = FakePlaybackRepository(writer.memory)
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(writer, media_id, file_id)
    writer.progress[writer._progress_key(user_id, file_id)] = PlaybackProgress(
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=20_000,
        duration_ms=100_000,
        completed=False,
        updated_at=datetime.now(UTC),
    )
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause() -> None:
        entered.set()
        await release.wait()

    writer.pause_after_gate_read = pause

    async def run() -> None:
        task_w = asyncio.create_task(
            writer.upsert_progress(
                user_id=user_id,
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
                completed=True,
            )
        )
        await entered.wait()
        task_d = asyncio.create_task(
            deleter.delete_progress(user_id=user_id, file_id=file_id)
        )
        for _ in range(8):
            await asyncio.sleep(0)
        assert task_d.done() is False
        release.set()
        await task_w
        await task_d

    asyncio.run(run())
    assert writer._progress_key(user_id, file_id) not in writer.progress


def test_progress_insert_after_single_file_delete_counts_once() -> None:
    repo = FakePlaybackRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(repo, media_id, file_id)

    async def run() -> None:
        await repo.delete_progress(user_id=user_id, file_id=file_id)
        await repo.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
        )

    asyncio.run(run())
    key = repo._watch_key(user_id, MediaKind.movie, media_id)
    assert repo.progress[repo._progress_key(user_id, file_id)].completed is True
    assert repo.watch_states[key].play_count == 1


def test_failed_write_rolls_back_and_releases_the_user_gate() -> None:
    repo = FakePlaybackRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(repo, media_id, file_id)
    repo.fail_before_commit = True

    async def run() -> None:
        with pytest.raises(RuntimeError, match="write failed"):
            await repo.upsert_progress(
                user_id=user_id,
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
                completed=True,
            )
        assert repo._progress_key(user_id, file_id) not in repo.progress
        repo.fail_before_commit = False
        await repo.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
        )

    asyncio.run(run())
    assert (
        repo.watch_states[
            repo._watch_key(user_id, MediaKind.movie, media_id)
        ].play_count
        == 1
    )


def test_cancelled_write_releases_the_user_gate() -> None:
    repo = FakePlaybackRepository()
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(repo, media_id, file_id)

    async def cancel() -> None:
        raise asyncio.CancelledError

    repo.pause_after_gate_read = cancel

    async def run() -> None:
        with pytest.raises(asyncio.CancelledError):
            await repo.upsert_progress(
                user_id=user_id,
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
                completed=True,
            )
        assert repo._progress_key(user_id, file_id) not in repo.progress
        await repo.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
        )

    asyncio.run(run())
    assert (
        repo.watch_states[
            repo._watch_key(user_id, MediaKind.movie, media_id)
        ].play_count
        == 1
    )


def test_episode_batch_acquires_the_user_gate_once() -> None:
    repo = FakePlaybackRepository()
    user_id = uuid4()

    async def run() -> None:
        await repo._acquire_user_gate(user_id)
        try:
            with pytest.raises(RuntimeError, match="nested playback user gate"):
                await repo._acquire_user_gate(user_id)
        finally:
            repo._release_user_gate()
        await repo.set_episodes_watched(
            user_id=user_id,
            episode_ids=[uuid4(), uuid4()],
            watched=True,
        )

    asyncio.run(run())
    assert repo.gate_entries == [user_id, user_id]


def test_repository_ignores_a_stale_cached_incomplete_row() -> None:
    stale = FakePlaybackRepository()
    other = FakePlaybackRepository(stale.memory)
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(stale, media_id, file_id)
    stale.progress[stale._progress_key(user_id, file_id)] = PlaybackProgress(
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=20_000,
        duration_ms=100_000,
        completed=False,
        updated_at=datetime.now(UTC),
    )

    async def run() -> None:
        cached = await stale.get_progress(
            user_id=user_id, file_id=file_id, media_kind=MediaKind.movie
        )
        assert cached is not None
        assert cached.completed is False
        await other.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
        )
        await stale.upsert_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
            completed=True,
        )

    asyncio.run(run())
    key = stale._watch_key(user_id, MediaKind.movie, media_id)
    assert stale.watch_states[key].play_count == 1


def _play_count_values(statement: object) -> list[object]:
    params = statement.compile(dialect=postgresql.dialect()).params
    return [
        value
        for key, value in params.items()
        if key == "play_count" or key.startswith("play_count_")
    ]


@pytest.mark.parametrize("media_kind", [MediaKind.movie, MediaKind.episode])
def test_clear_manual_override_sql_keeps_play_count(media_kind: MediaKind) -> None:
    session = _RecordingSession()
    repository = PlaybackRepository(session)  # type: ignore[arg-type]
    user_id, media_id = uuid4(), uuid4()
    asyncio.run(
        repository.clear_watched_override(
            user_id=user_id,
            media_kind=media_kind,
            media_id=media_id,
        )
    )
    sqls = session.sqls()
    assert not any(sql.startswith("DELETE") for sql in sqls)
    updates = [sql for sql in sqls if sql.startswith("UPDATE media_watch_state")]
    assert len(updates) == 1
    sql = updates[0]
    assert "play_count" not in sql
    assert "EXISTS" in sql
    assert "playback_progress.completed IS true" in sql
    assert "CASE WHEN" in sql
    if media_kind == MediaKind.movie:
        assert "movie_file" in sql
        assert "episode_file" not in sql
    else:
        assert "episode_file" in sql
        assert "movie_file" not in sql
    statement = next(
        item
        for item in session.statements
        if _sql(item).startswith("UPDATE media_watch_state")
    )
    params = statement.compile(dialect=postgresql.dialect()).params
    assert WatchStateSource.derived in params.values()
    assert WatchStateSource.manual in params.values()
    user_values = [value for key, value in params.items() if key.startswith("user_id")]
    media_values = [
        value
        for key, value in params.items()
        if key.startswith(("movie_id", "episode_id"))
    ]
    assert set(user_values) == {user_id}
    assert set(media_values) == {media_id}
    _assert_one_user_gate(session)


def _bulk_watch_insert(*, watched: bool) -> tuple[object, object]:
    session = _RecordingSession()
    repository = PlaybackRepository(session)  # type: ignore[arg-type]
    user_id = uuid4()
    asyncio.run(
        repository.set_episodes_watched(
            user_id=user_id,
            episode_ids=[uuid4(), uuid4()],
            watched=watched,
        )
    )
    statement = next(
        item
        for item in session.statements
        if _sql(item).startswith("INSERT") and "media_watch_state" in _sql(item)
    )
    _assert_one_user_gate(session)
    return statement, user_id


def test_bulk_watched_sql_sets_minimum_count_without_increment() -> None:
    statement, user_id = _bulk_watch_insert(watched=True)
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "greatest(media_watch_state.play_count, " in sql
    assert "play_count +" not in sql
    assert set(_play_count_values(statement)) == {1}
    assert compiled.params["greatest_1"] == 1
    user_values = [
        value for key, value in compiled.params.items() if key.startswith("user_id")
    ]
    assert set(user_values) == {user_id}


def test_bulk_unwatched_sql_does_not_overwrite_play_count() -> None:
    statement, user_id = _bulk_watch_insert(watched=False)
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    set_clause = sql.split("DO UPDATE SET", 1)[1]
    assert "play_count" not in set_clause
    assert "play_count +" not in sql
    assert set(_play_count_values(statement)) == {0}
    user_values = [
        value for key, value in compiled.params.items() if key.startswith("user_id")
    ]
    assert set(user_values) == {user_id}


_SET_BIND_RE = re.compile(r"(\w+)=%\((\w+)\)s")
_WHERE_BIND_RE = re.compile(r"\.(\w+) = %\((\w+)\)s")


def _watch_memory(
    *,
    user_id: UUID,
    source: WatchStateSource,
    watched: bool,
    watched_at: datetime | None,
    play_count: int,
    updated_at: datetime,
) -> SimpleNamespace:
    return SimpleNamespace(
        user_id=user_id,
        source=source,
        watched=watched,
        watched_at=watched_at,
        play_count=play_count,
        updated_at=updated_at,
    )


def _watch_snapshot(row: SimpleNamespace) -> tuple[object, ...]:
    return (
        row.user_id,
        row.source,
        row.watched,
        row.watched_at,
        row.play_count,
        row.updated_at,
    )


def _row_matches_where(
    row: SimpleNamespace, where_sql: str, params: dict[str, object]
) -> bool:
    pairs = _WHERE_BIND_RE.findall(where_sql)
    if not pairs:
        return False
    return all(getattr(row, column) == params[key] for column, key in pairs)


def _apply_playback_dml(
    progress: list[SimpleNamespace],
    watches: list[SimpleNamespace],
    statement: object,
) -> None:
    compile_sql = getattr(statement, "compile", None)
    if compile_sql is None:
        return
    compiled = compile_sql(dialect=postgresql.dialect())
    sql = str(compiled)
    if " WHERE " not in sql:
        return
    params = compiled.params
    if sql.startswith("DELETE") and "playback_progress" in sql:
        where_sql = sql.split(" WHERE ", 1)[1]
        progress[:] = [
            row for row in progress if not _row_matches_where(row, where_sql, params)
        ]
        return
    if sql.startswith("UPDATE") and "media_watch_state" in sql:
        set_sql, where_sql = sql.split(" WHERE ", 1)
        assignments = _SET_BIND_RE.findall(set_sql)
        for row in watches:
            if _row_matches_where(row, where_sql, params):
                for column, key in assignments:
                    setattr(row, column, params[key])


class _ApplyingWatchSession(_RecordingSession):
    def __init__(
        self, progress: list[SimpleNamespace], watches: list[SimpleNamespace]
    ) -> None:
        super().__init__()
        self.progress_rows = progress
        self.watch_rows = watches

    async def execute(
        self, statement: object, *_args: object, **_kwargs: object
    ) -> _Result:
        self.statements.append(statement)
        if "FOR UPDATE" in _sql(statement):
            return _Result(uuid4())
        _apply_playback_dml(self.progress_rows, self.watch_rows, statement)
        return _Result(None)


def test_delete_all_progress_clears_derived_rows_and_keeps_counts() -> None:
    user_id, other_id = uuid4(), uuid4()
    completed_seen = datetime(2024, 1, 2, tzinfo=UTC)
    incomplete_seen = datetime(2024, 2, 2, tzinfo=UTC)
    manual_watched_at = datetime(2024, 3, 2, tzinfo=UTC)
    manual_unwatched_at = datetime(2024, 3, 3, tzinfo=UTC)
    other_seen = datetime(2024, 4, 2, tzinfo=UTC)
    progress = [
        SimpleNamespace(user_id=user_id, file_id=uuid4(), completed=True),
        SimpleNamespace(user_id=user_id, file_id=uuid4(), completed=False),
        SimpleNamespace(user_id=other_id, file_id=uuid4(), completed=True),
    ]
    completed = _watch_memory(
        user_id=user_id,
        source=WatchStateSource.derived,
        watched=True,
        watched_at=completed_seen,
        play_count=4,
        updated_at=completed_seen,
    )
    incomplete = _watch_memory(
        user_id=user_id,
        source=WatchStateSource.derived,
        watched=False,
        watched_at=None,
        play_count=2,
        updated_at=incomplete_seen,
    )
    manual_watched = _watch_memory(
        user_id=user_id,
        source=WatchStateSource.manual,
        watched=True,
        watched_at=manual_watched_at,
        play_count=7,
        updated_at=manual_watched_at,
    )
    manual_unwatched = _watch_memory(
        user_id=user_id,
        source=WatchStateSource.manual,
        watched=False,
        watched_at=None,
        play_count=3,
        updated_at=manual_unwatched_at,
    )
    other_watch = _watch_memory(
        user_id=other_id,
        source=WatchStateSource.derived,
        watched=True,
        watched_at=other_seen,
        play_count=9,
        updated_at=other_seen,
    )
    watches = [
        completed,
        incomplete,
        manual_watched,
        manual_unwatched,
        other_watch,
    ]
    manual_before = _watch_snapshot(manual_watched)
    manual_off_before = _watch_snapshot(manual_unwatched)
    other_before = _watch_snapshot(other_watch)
    other_progress = progress[2]
    session = _ApplyingWatchSession(progress, watches)
    repository = PlaybackRepository(session)  # type: ignore[arg-type]

    asyncio.run(repository.delete_all_progress(user_id=user_id))

    sqls = session.sqls()
    deletes = [sql for sql in sqls if sql.startswith("DELETE")]
    updates = [sql for sql in sqls if sql.startswith("UPDATE media_watch_state")]
    assert deletes == [
        sql for sql in deletes if sql.startswith("DELETE FROM playback_progress")
    ]
    assert len(deletes) == 1
    assert "media_watch_state" not in deletes[0]
    assert len(updates) == 1
    set_clause, where_clause = updates[0].split(" WHERE ", 1)
    assert "watched=%(watched)s" in set_clause
    assert "watched_at=%(watched_at)s" in set_clause
    assert "updated_at=%(updated_at)s" in set_clause
    assert "play_count" not in set_clause
    assert "user_id" in where_clause
    assert "source" in where_clause
    assert "movie_id" not in updates[0]
    assert "episode_id" not in updates[0]
    update_statement = next(
        item
        for item in session.statements
        if _sql(item).startswith("UPDATE media_watch_state")
    )
    params = update_statement.compile(dialect=postgresql.dialect()).params
    assert params["watched"] is False
    assert params["watched_at"] is None
    assert "play_count" not in params
    user_values = [value for key, value in params.items() if key.startswith("user_id")]
    source_values = [value for key, value in params.items() if key.startswith("source")]
    assert set(user_values) == {user_id}
    assert set(source_values) == {WatchStateSource.derived}
    assert (
        update_statement.get_execution_options().get("synchronize_session") == "fetch"
    )
    delete_statement = next(
        item
        for item in session.statements
        if _sql(item).startswith("DELETE FROM playback_progress")
    )
    delete_users = [
        value
        for key, value in delete_statement.compile(
            dialect=postgresql.dialect()
        ).params.items()
        if key.startswith("user_id")
    ]
    assert set(delete_users) == {user_id}
    _assert_one_user_gate(session)
    assert [row.user_id for row in progress] == [other_id]
    assert other_progress.completed is True
    assert completed.watched is False
    assert completed.watched_at is None
    assert completed.play_count == 4
    assert incomplete.watched is False
    assert incomplete.watched_at is None
    assert incomplete.play_count == 2
    assert completed.updated_at == incomplete.updated_at
    assert completed.updated_at != completed_seen
    assert _watch_snapshot(manual_watched) == manual_before
    assert _watch_snapshot(manual_unwatched) == manual_off_before
    assert _watch_snapshot(other_watch) == other_before

    asyncio.run(repository.delete_all_progress(user_id=user_id))

    assert session.commits == 2
    assert [row.user_id for row in progress] == [other_id]
    assert completed.watched is False
    assert completed.watched_at is None
    assert completed.play_count == 4
    assert incomplete.watched is False
    assert incomplete.watched_at is None
    assert incomplete.play_count == 2
    assert completed.updated_at == incomplete.updated_at
    assert _watch_snapshot(manual_watched) == manual_before
    assert _watch_snapshot(manual_unwatched) == manual_off_before
    assert _watch_snapshot(other_watch) == other_before


def test_delete_all_viewing_state_still_removes_watch_rows() -> None:
    session = _RecordingSession()
    repository = PlaybackRepository(session)  # type: ignore[arg-type]
    asyncio.run(repository.delete_all_viewing_state(user_id=uuid4()))
    sqls = session.sqls()
    deletes = [sql for sql in sqls if sql.startswith("DELETE")]
    assert any("playback_progress" in sql for sql in deletes)
    assert any("media_watch_state" in sql for sql in deletes)
    assert not any(sql.startswith("UPDATE") for sql in sqls)
    _assert_one_user_gate(session)


def test_bulk_clear_does_not_commit_when_the_reconcile_fails() -> None:
    session = _RecordingSession()

    async def execute(statement: object, *_args: object, **_kwargs: object) -> _Result:
        session.statements.append(statement)
        sql = _sql(statement)
        if sql.startswith("UPDATE"):
            msg = "update failed"
            raise RuntimeError(msg)
        if "FOR UPDATE" in sql:
            return _Result(uuid4())
        return _Result(None)

    session.execute = execute  # type: ignore[method-assign]
    repository = PlaybackRepository(session)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="update failed"):
        asyncio.run(repository.delete_all_progress(user_id=uuid4()))
    assert session.commits == 0
    assert any(
        sql.startswith("DELETE FROM playback_progress") for sql in session.sqls()
    )
    assert any("FOR UPDATE" in sql for sql in session.sqls())


def test_completion_then_bulk_clear_leaves_unwatched_history() -> None:
    writer = FakePlaybackRepository()
    clearer = FakePlaybackRepository(writer.memory)
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    manual_id = uuid4()
    _seed_movie(writer, media_id, file_id)
    manual_key = writer._watch_key(user_id, MediaKind.movie, manual_id)
    writer.watch_states[manual_key] = WatchState(
        media_kind="movie",
        media_id=manual_id,
        watched=True,
        source="manual",
        watched_at=datetime(2024, 5, 1, tzinfo=UTC),
        play_count=6,
    )
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause() -> None:
        entered.set()
        await release.wait()

    writer.pause_after_gate_read = pause

    async def run() -> None:
        task_w = asyncio.create_task(
            writer.upsert_progress(
                user_id=user_id,
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
                completed=True,
            )
        )
        await entered.wait()
        task_c = asyncio.create_task(clearer.delete_all_progress(user_id=user_id))
        for _ in range(8):
            await asyncio.sleep(0)
        assert task_c.done() is False
        release.set()
        await task_w
        await task_c

    asyncio.run(run())
    key = writer._watch_key(user_id, MediaKind.movie, media_id)
    assert writer._progress_key(user_id, file_id) not in writer.progress
    assert writer.watch_states[key].watched is False
    assert writer.watch_states[key].watched_at is None
    assert writer.watch_states[key].play_count == 1
    assert writer.watch_states[key].source == "derived"
    assert writer.watch_states[manual_key].watched is True
    assert writer.watch_states[manual_key].play_count == 6
    assert writer.watch_states[manual_key].source == "manual"


def test_bulk_clear_then_completion_leaves_watched_progress() -> None:
    clearer = FakePlaybackRepository()
    writer = FakePlaybackRepository(clearer.memory)
    user_id, media_id, file_id = uuid4(), uuid4(), uuid4()
    _seed_movie(clearer, media_id, file_id)
    progress_key = clearer._progress_key(user_id, file_id)
    watch_key = clearer._watch_key(user_id, MediaKind.movie, media_id)
    seen = datetime(2024, 6, 1, tzinfo=UTC)
    clearer.progress[progress_key] = PlaybackProgress(
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=95_000,
        duration_ms=100_000,
        completed=True,
        updated_at=seen,
    )
    clearer.watch_states[watch_key] = WatchState(
        media_kind="movie",
        media_id=media_id,
        watched=True,
        source="derived",
        watched_at=seen,
        play_count=4,
    )
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause() -> None:
        entered.set()
        await release.wait()

    clearer.pause_after_gate_read = pause

    async def run() -> None:
        task_c = asyncio.create_task(clearer.delete_all_progress(user_id=user_id))
        await entered.wait()
        task_w = asyncio.create_task(
            writer.upsert_progress(
                user_id=user_id,
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
                completed=True,
            )
        )
        for _ in range(8):
            await asyncio.sleep(0)
        assert task_w.done() is False
        release.set()
        await task_c
        await task_w

    asyncio.run(run())
    assert writer.progress[progress_key].completed is True
    state = writer.watch_states[watch_key]
    assert state.watched is True
    assert state.watched_at is not None
    assert state.play_count == 5
    assert state.source == "derived"


def test_failed_bulk_clear_rolls_back_progress_and_derived_rows() -> None:
    repo = FakePlaybackRepository()
    user_id, other_id = uuid4(), uuid4()
    media_id, file_id = uuid4(), uuid4()
    manual_id, other_media_id = uuid4(), uuid4()
    _seed_movie(repo, media_id, file_id)
    seen = datetime(2024, 7, 1, tzinfo=UTC)
    progress_key = repo._progress_key(user_id, file_id)
    watch_key = repo._watch_key(user_id, MediaKind.movie, media_id)
    manual_key = repo._watch_key(user_id, MediaKind.movie, manual_id)
    other_key = repo._watch_key(other_id, MediaKind.movie, other_media_id)
    repo.progress[progress_key] = PlaybackProgress(
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=95_000,
        duration_ms=100_000,
        completed=True,
        updated_at=seen,
    )
    repo.watch_states[watch_key] = WatchState(
        media_kind="movie",
        media_id=media_id,
        watched=True,
        source="derived",
        watched_at=seen,
        play_count=4,
    )
    repo.watch_states[manual_key] = WatchState(
        media_kind="movie",
        media_id=manual_id,
        watched=True,
        source="manual",
        watched_at=seen,
        play_count=7,
    )
    repo.watch_states[other_key] = WatchState(
        media_kind="movie",
        media_id=other_media_id,
        watched=True,
        source="derived",
        watched_at=seen,
        play_count=9,
    )
    repo.fail_before_commit = True

    async def run() -> None:
        with pytest.raises(RuntimeError, match="write failed"):
            await repo.delete_all_progress(user_id=user_id)
        assert repo.progress[progress_key].completed is True
        assert repo.watch_states[watch_key].watched is True
        assert repo.watch_states[watch_key].watched_at == seen
        assert repo.watch_states[watch_key].play_count == 4
        assert repo.watch_states[manual_key].play_count == 7
        assert repo.watch_states[manual_key].source == "manual"
        assert repo.watch_states[other_key].play_count == 9
        assert repo.watch_states[other_key].watched is True
        repo.fail_before_commit = False
        await repo.delete_all_progress(user_id=user_id)

    asyncio.run(run())
    assert progress_key not in repo.progress
    assert repo.watch_states[watch_key].watched is False
    assert repo.watch_states[watch_key].watched_at is None
    assert repo.watch_states[watch_key].play_count == 4
    assert repo.watch_states[manual_key].watched is True
    assert repo.watch_states[manual_key].play_count == 7
    assert repo.watch_states[other_key].watched is True
    assert repo.watch_states[other_key].play_count == 9
