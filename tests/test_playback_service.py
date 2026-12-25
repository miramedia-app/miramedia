"""Service-level tests for playback progress upsert policy."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from miramedia.playback.repository import PlaybackRepository, ProgressWrite
from miramedia.playback.schemas import (
    MediaKind,
    PlaybackProgress,
    PlaybackProgressUpsert,
    SeasonWatchStateUpdate,
    ShowWatchStateUpdate,
    WatchState,
    WatchStateUpdate,
)
from miramedia.playback.service import PlaybackService
from tests.fakes.repositories import FakePlaybackRepository

pytestmark = pytest.mark.anyio


def _service(
    *,
    repository: AsyncMock | None = None,
    movie_repository: AsyncMock | None = None,
    show_repository: AsyncMock | None = None,
) -> tuple[PlaybackService, AsyncMock, AsyncMock, AsyncMock]:
    repo = repository or AsyncMock()
    movie_repo = movie_repository or AsyncMock()
    show_repo = show_repository or AsyncMock()
    repo.find_video_path = AsyncMock(return_value=None)
    return PlaybackService(repo, movie_repo, show_repo), repo, movie_repo, show_repo


def _write(
    progress: PlaybackProgress, *, became_completed: bool = False
) -> ProgressWrite:
    return ProgressWrite(progress=progress, became_completed=became_completed)


def _progress(
    *,
    file_id: uuid.UUID,
    position_ms: int,
    duration_ms: int = 100_000,
    completed: bool = False,
    updated_at: datetime | None = None,
    media_kind: MediaKind = MediaKind.movie,
) -> PlaybackProgress:
    return PlaybackProgress(
        file_id=file_id,
        media_kind=media_kind,
        position_ms=position_ms,
        duration_ms=duration_ms,
        completed=completed,
        updated_at=updated_at or datetime.now(UTC),
    )


def test_upsert_marks_completed_near_end() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    service, repo, movie_repo, _show_repo = _service()
    movie_repo.get_movie_file_by_id.return_value = MagicMock()
    repo.get_progress.return_value = None
    repo.upsert_progress.return_value = _write(
        _progress(file_id=file_id, position_ms=95_000, completed=True),
        became_completed=True,
    )

    result = asyncio.run(
        service.upsert_progress(
            user_id=user_id,
            data=PlaybackProgressUpsert(
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=95_000,
                duration_ms=100_000,
            ),
        )
    )

    assert result is not None
    assert result.completed is True
    repo.upsert_progress.assert_awaited_once()
    kwargs = repo.upsert_progress.await_args.kwargs
    assert kwargs["completed"] is True
    assert "increment_play_count" not in kwargs


def test_upsert_seek_back_clears_completed() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    service, repo, movie_repo, _show_repo = _service()
    movie_repo.get_movie_file_by_id.return_value = MagicMock()
    repo.get_progress.return_value = _progress(
        file_id=file_id, position_ms=95_000, completed=True
    )
    repo.upsert_progress.return_value = _write(
        _progress(file_id=file_id, position_ms=10_000, completed=False)
    )

    result = asyncio.run(
        service.upsert_progress(
            user_id=user_id,
            data=PlaybackProgressUpsert(
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=10_000,
                duration_ms=100_000,
            ),
        )
    )

    assert result is not None
    assert result.completed is False
    kwargs = repo.upsert_progress.await_args.kwargs
    assert kwargs["completed"] is False


def test_upsert_below_noise_floor_without_row_is_noop() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    service, repo, movie_repo, _show_repo = _service()
    movie_repo.get_movie_file_by_id.return_value = MagicMock()
    repo.get_progress.return_value = None

    result = asyncio.run(
        service.upsert_progress(
            user_id=user_id,
            data=PlaybackProgressUpsert(
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=1_000,
                duration_ms=100_000,
            ),
        )
    )

    assert result is None
    repo.upsert_progress.assert_not_awaited()


def test_upsert_completion_transition_bypasses_coalescing() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    existing = _progress(
        file_id=file_id,
        position_ms=89_500,
        completed=False,
        updated_at=datetime.now(UTC) - timedelta(seconds=2),
    )
    service, repo, movie_repo, _show_repo = _service()
    movie_repo.get_movie_file_by_id.return_value = MagicMock()
    repo.get_progress.return_value = existing
    repo.upsert_progress.return_value = _write(
        _progress(file_id=file_id, position_ms=90_500, completed=True),
        became_completed=True,
    )

    asyncio.run(
        service.upsert_progress(
            user_id=user_id,
            data=PlaybackProgressUpsert(
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=90_500,
                duration_ms=100_000,
            ),
        )
    )

    repo.upsert_progress.assert_awaited_once()
    assert repo.upsert_progress.await_args.kwargs["completed"] is True


def test_upsert_uncompletion_transition_bypasses_coalescing() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    existing = _progress(
        file_id=file_id,
        position_ms=90_500,
        completed=True,
        updated_at=datetime.now(UTC) - timedelta(seconds=2),
    )
    service, repo, movie_repo, _show_repo = _service()
    movie_repo.get_movie_file_by_id.return_value = MagicMock()
    repo.get_progress.return_value = existing
    repo.upsert_progress.return_value = _write(
        _progress(file_id=file_id, position_ms=89_600, completed=False)
    )

    asyncio.run(
        service.upsert_progress(
            user_id=user_id,
            data=PlaybackProgressUpsert(
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=89_600,
                duration_ms=100_000,
            ),
        )
    )

    repo.upsert_progress.assert_awaited_once()
    assert repo.upsert_progress.await_args.kwargs["completed"] is False


def test_upsert_still_coalesces_when_completed_unchanged() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    existing = _progress(
        file_id=file_id,
        position_ms=60_000,
        completed=False,
        updated_at=datetime.now(UTC) - timedelta(seconds=2),
    )
    service, repo, movie_repo, _show_repo = _service()
    movie_repo.get_movie_file_by_id.return_value = MagicMock()
    repo.get_progress.return_value = existing

    result = asyncio.run(
        service.upsert_progress(
            user_id=user_id,
            data=PlaybackProgressUpsert(
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=61_000,
                duration_ms=100_000,
            ),
        )
    )

    assert result is existing
    repo.upsert_progress.assert_not_awaited()


def test_upsert_coalesces_small_recent_writes() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    existing = _progress(
        file_id=file_id,
        position_ms=60_000,
        updated_at=datetime.now(UTC) - timedelta(seconds=2),
    )
    service, repo, movie_repo, _show_repo = _service()
    movie_repo.get_movie_file_by_id.return_value = MagicMock()
    repo.get_progress.return_value = existing

    result = asyncio.run(
        service.upsert_progress(
            user_id=user_id,
            data=PlaybackProgressUpsert(
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=61_000,
                duration_ms=100_000,
            ),
        )
    )

    assert result is existing
    repo.upsert_progress.assert_not_awaited()


def test_upsert_last_write_wins_after_coalesce_window() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    existing = _progress(
        file_id=file_id,
        position_ms=60_000,
        updated_at=datetime.now(UTC) - timedelta(seconds=10),
    )
    updated = _progress(file_id=file_id, position_ms=80_000, completed=False)
    service, repo, movie_repo, _show_repo = _service()
    movie_repo.get_movie_file_by_id.return_value = MagicMock()
    repo.get_progress.return_value = existing
    repo.upsert_progress.return_value = _write(updated)

    result = asyncio.run(
        service.upsert_progress(
            user_id=user_id,
            data=PlaybackProgressUpsert(
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=80_000,
                duration_ms=100_000,
            ),
        )
    )

    assert result == updated
    repo.upsert_progress.assert_awaited_once()


def test_get_progress_owner_scoped_lookup() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    progress = _progress(file_id=file_id, position_ms=50_000)
    service, repo, movie_repo, _show_repo = _service()
    movie_repo.get_movie_file_by_id.return_value = MagicMock()
    repo.get_progress.return_value = progress

    result = asyncio.run(
        service.get_progress(
            user_id=user_id,
            file_id=file_id,
            media_kind=MediaKind.movie,
        )
    )

    assert result == progress
    repo.get_progress.assert_awaited_once_with(
        user_id=user_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
    )


def _mock_db() -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(return_value=MagicMock())
    db.commit = AsyncMock()
    return db


class TestPlaybackRepositoryUpsert:
    def test_movie_upsert_uses_on_conflict_with_partial_predicate(self) -> None:
        db = _mock_db()
        repo = PlaybackRepository(db)  # type: ignore[arg-type]
        user_id = uuid.uuid4()
        file_id = uuid.uuid4()
        row = MagicMock()
        row.movie_file_id = file_id
        row.episode_file_id = None
        row.position_ms = 60_000
        row.duration_ms = 100_000
        row.completed = False
        row.updated_at = datetime.now(UTC)
        db.execute.return_value.scalars.return_value.one.return_value = row

        asyncio.run(
            repo.upsert_progress(
                user_id=user_id,
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=60_000,
                duration_ms=100_000,
                completed=False,
            )
        )

        sqls = [
            str(call.args[0].compile(dialect=postgresql.dialect()))
            for call in db.execute.await_args_list
        ]
        insert_sql = next(sql for sql in sqls if "ON CONFLICT" in sql)
        assert "movie_file_id IS NOT NULL" in insert_sql
        assert "FOR UPDATE" in sqls[0]
        assert sqls.index(insert_sql) > 0

    def test_episode_upsert_uses_on_conflict_with_partial_predicate(self) -> None:
        db = _mock_db()
        repo = PlaybackRepository(db)  # type: ignore[arg-type]
        user_id = uuid.uuid4()
        file_id = uuid.uuid4()
        row = MagicMock()
        row.movie_file_id = None
        row.episode_file_id = file_id
        row.position_ms = 60_000
        row.duration_ms = 100_000
        row.completed = False
        row.updated_at = datetime.now(UTC)
        db.execute.return_value.scalars.return_value.one.return_value = row

        asyncio.run(
            repo.upsert_progress(
                user_id=user_id,
                file_id=file_id,
                media_kind=MediaKind.episode,
                position_ms=60_000,
                duration_ms=100_000,
                completed=False,
            )
        )

        sqls = [
            str(call.args[0].compile(dialect=postgresql.dialect()))
            for call in db.execute.await_args_list
        ]
        insert_sql = next(sql for sql in sqls if "ON CONFLICT" in sql)
        assert "episode_file_id IS NOT NULL" in insert_sql
        assert "FOR UPDATE" in sqls[0]


class TestPlaybackRepositoryContinue:
    def test_list_continue_uses_joined_statement_with_limit(self) -> None:
        db = _mock_db()
        repo = PlaybackRepository(db)  # type: ignore[arg-type]
        db.execute.return_value.all.return_value = []

        asyncio.run(repo.list_continue(user_id=uuid.uuid4(), limit=20))

        assert db.execute.await_count >= 1
        stmt = db.execute.await_args_list[0].args[0]
        sql = str(stmt.compile(dialect=postgresql.dialect()))
        assert "LEFT OUTER JOIN movie_file" in sql
        assert "LEFT OUTER JOIN episode_file" in sql
        assert "LIMIT" in sql
        assert "ORDER BY playback_progress.updated_at DESC" in sql
        assert sql.index("JOIN") < sql.index("LIMIT")


def test_delete_progress_missing_row_is_idempotent() -> None:
    file_id = uuid.uuid4()
    user_id = uuid.uuid4()
    service, repo, _, _ = _service()

    asyncio.run(service.delete_progress(user_id=user_id, file_id=file_id))

    repo.delete_progress.assert_awaited_once_with(user_id=user_id, file_id=file_id)


def _watched_service(
    playback_repo: FakePlaybackRepository | None = None,
) -> tuple[PlaybackService, FakePlaybackRepository, AsyncMock, AsyncMock]:
    repo = playback_repo or FakePlaybackRepository()
    movie_repo = AsyncMock()
    show_repo = AsyncMock()
    movie_repo.get_movie_by_id = AsyncMock(return_value=MagicMock())
    show_repo.get_episode = AsyncMock(return_value=MagicMock())
    return PlaybackService(repo, movie_repo, show_repo), repo, movie_repo, show_repo


async def test_manual_unwatched_wins_over_completed_progress() -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, repo, _, _ = _watched_service(repo)
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=95_000,
        duration_ms=100_000,
        completed=True,
    )
    await service.set_watched(
        user_id=user_id,
        data=WatchStateUpdate(
            media_kind="movie",
            media_id=movie_id,
            watched=False,
        ),
    )
    state = await service.get_watched(
        user_id=user_id,
        media_kind=MediaKind.movie,
        media_id=movie_id,
    )
    assert state.watched is False
    assert state.source == "manual"


async def test_completion_creates_derived_watched_state() -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, _, movie_repo, _ = _watched_service(repo)
    movie_repo.get_movie_file_by_id = AsyncMock(return_value=MagicMock())
    await service.upsert_progress(
        user_id=user_id,
        data=PlaybackProgressUpsert(
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=95_000,
            duration_ms=100_000,
        ),
    )
    state = await service.get_watched(
        user_id=user_id,
        media_kind=MediaKind.movie,
        media_id=movie_id,
    )
    assert state.watched is True
    assert state.source == "derived"


async def test_seek_back_clears_only_derived_state_without_completed_siblings() -> None:
    user_id = uuid.uuid4()
    episode_id = uuid.uuid4()
    file_a = uuid.uuid4()
    file_b = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_a, media_kind=MediaKind.episode, media_id=episode_id
    )
    repo.seed_logical_media(
        file_id=file_b, media_kind=MediaKind.episode, media_id=episode_id
    )
    service, _, _movie_repo, show_repo = _watched_service(repo)
    show_repo.get_episode_file_by_id = AsyncMock(return_value=MagicMock())
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_a,
        media_kind=MediaKind.episode,
        position_ms=95_000,
        duration_ms=100_000,
        completed=True,
    )
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_b,
        media_kind=MediaKind.episode,
        position_ms=95_000,
        duration_ms=100_000,
        completed=True,
    )
    await service.upsert_progress(
        user_id=user_id,
        data=PlaybackProgressUpsert(
            file_id=file_a,
            media_kind=MediaKind.episode,
            position_ms=10_000,
            duration_ms=100_000,
        ),
    )
    state = await service.get_watched(
        user_id=user_id,
        media_kind=MediaKind.episode,
        media_id=episode_id,
    )
    assert state.watched is True

    file_only = uuid.uuid4()
    solo_episode = uuid.uuid4()
    solo_repo = FakePlaybackRepository()
    solo_repo.seed_logical_media(
        file_id=file_only, media_kind=MediaKind.episode, media_id=solo_episode
    )
    solo_service, _, _, solo_show_repo = _watched_service(solo_repo)
    solo_show_repo.get_episode_file_by_id = AsyncMock(return_value=MagicMock())
    await solo_repo.upsert_progress(
        user_id=user_id,
        file_id=file_only,
        media_kind=MediaKind.episode,
        position_ms=95_000,
        duration_ms=100_000,
        completed=True,
    )
    await solo_service.upsert_progress(
        user_id=user_id,
        data=PlaybackProgressUpsert(
            file_id=file_only,
            media_kind=MediaKind.episode,
            position_ms=10_000,
            duration_ms=100_000,
        ),
    )
    solo_state = await solo_service.get_watched(
        user_id=user_id,
        media_kind=MediaKind.episode,
        media_id=solo_episode,
    )
    assert solo_state.watched is False
    assert solo_state.source is None


async def test_manual_watched_survives_file_deletion() -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, _, _, _ = _watched_service(repo)
    await service.set_watched(
        user_id=user_id,
        data=WatchStateUpdate(
            media_kind="movie",
            media_id=movie_id,
            watched=True,
        ),
    )
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=60_000,
        duration_ms=100_000,
        completed=False,
    )
    await service.delete_progress(user_id=user_id, file_id=file_id)
    state = await service.get_watched(
        user_id=user_id,
        media_kind=MediaKind.movie,
        media_id=movie_id,
    )
    assert state.watched is True
    assert state.source == "manual"


async def test_get_watched_isolated_by_user() -> None:
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    service, _, _, _ = _watched_service(repo)
    await service.set_watched(
        user_id=owner_id,
        data=WatchStateUpdate(
            media_kind="movie",
            media_id=movie_id,
            watched=True,
        ),
    )
    owner_state = await service.get_watched(
        user_id=owner_id,
        media_kind=MediaKind.movie,
        media_id=movie_id,
    )
    other_state = await service.get_watched(
        user_id=other_id,
        media_kind=MediaKind.movie,
        media_id=movie_id,
    )
    assert owner_state.watched is True
    assert other_state.watched is False


async def test_mark_show_excludes_specials_by_default() -> None:
    from miramedia.shows.schemas import Episode as EpisodeSchema
    from miramedia.shows.schemas import (
        EpisodeId,
        EpisodeNumber,
        Season,
        SeasonNumber,
        ShowId,
    )

    user_id = uuid.uuid4()
    show_id = ShowId(uuid.uuid4())
    special_episode_id = EpisodeId(uuid.uuid4())
    regular_episode_id = EpisodeId(uuid.uuid4())
    repo = FakePlaybackRepository()
    service, repo, _, show_repo = _watched_service(repo)
    show_repo.get_show_by_id = AsyncMock(
        return_value=MagicMock(
            seasons=[
                Season(
                    number=SeasonNumber(0),
                    episodes=[
                        EpisodeSchema(
                            id=special_episode_id,
                            number=EpisodeNumber(1),
                            title="Special",
                        )
                    ],
                ),
                Season(
                    number=SeasonNumber(1),
                    episodes=[
                        EpisodeSchema(
                            id=regular_episode_id,
                            number=EpisodeNumber(1),
                            title="Pilot",
                        )
                    ],
                ),
            ]
        )
    )
    await service.set_show_watched(
        user_id=user_id,
        data=ShowWatchStateUpdate(show_id=UUID(str(show_id)), watched=True),
    )
    special_key = repo._watch_key(
        user_id, MediaKind.episode, UUID(str(special_episode_id))
    )
    regular_key = repo._watch_key(
        user_id, MediaKind.episode, UUID(str(regular_episode_id))
    )
    assert special_key not in repo.watch_states
    assert regular_key in repo.watch_states


async def test_mark_season_batches_all_regular_episodes() -> None:
    from miramedia.shows.schemas import Episode as EpisodeSchema
    from miramedia.shows.schemas import (
        EpisodeId,
        EpisodeNumber,
        Season,
        SeasonNumber,
        ShowId,
    )

    user_id = uuid.uuid4()
    show_id = ShowId(uuid.uuid4())
    ep_one = EpisodeId(uuid.uuid4())
    ep_two = EpisodeId(uuid.uuid4())
    repo = FakePlaybackRepository()
    service, repo, _, show_repo = _watched_service(repo)
    show_repo.get_season_by_number = AsyncMock(
        return_value=Season(
            number=SeasonNumber(1),
            episodes=[
                EpisodeSchema(id=ep_one, number=EpisodeNumber(1), title="One"),
                EpisodeSchema(id=ep_two, number=EpisodeNumber(2), title="Two"),
            ],
        )
    )
    await service.set_season_watched(
        user_id=user_id,
        data=SeasonWatchStateUpdate(
            show_id=UUID(str(show_id)),
            season_number=1,
            watched=True,
        ),
    )
    for episode_id in (ep_one, ep_two):
        key = repo._watch_key(user_id, MediaKind.episode, UUID(str(episode_id)))
        assert repo.watch_states[key].watched is True
        assert repo.watch_states[key].source == "manual"


async def test_clear_completed_override_keeps_historical_play_count() -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, repo, _, _ = _watched_service(repo)
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=95_000,
        duration_ms=100_000,
        completed=True,
    )
    await service.set_watched(
        user_id=user_id,
        data=WatchStateUpdate(
            media_kind="movie",
            media_id=movie_id,
            watched=False,
        ),
    )
    key = repo._watch_key(user_id, MediaKind.movie, movie_id)
    repo.watch_states[key] = repo.watch_states[key].model_copy(update={"play_count": 4})
    state = await service.clear_watched_override(
        user_id=user_id,
        media_kind=MediaKind.movie,
        media_id=movie_id,
    )
    assert state.watched is True
    assert state.source == "derived"
    assert state.play_count == 4
    assert repo.watch_states[key].play_count == 4
    assert repo.watch_states[key].source == "derived"
    assert repo.watch_states[key].watched is True


async def test_clear_incomplete_override_keeps_count_and_clears_watched() -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, repo, _, _ = _watched_service(repo)
    repo.progress[repo._progress_key(user_id, file_id)] = PlaybackProgress(
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=20_000,
        duration_ms=100_000,
        completed=False,
        updated_at=datetime.now(UTC),
    )
    await service.set_watched(
        user_id=user_id,
        data=WatchStateUpdate(
            media_kind="movie",
            media_id=movie_id,
            watched=True,
        ),
    )
    key = repo._watch_key(user_id, MediaKind.movie, movie_id)
    repo.watch_states[key] = repo.watch_states[key].model_copy(update={"play_count": 4})
    state = await service.clear_watched_override(
        user_id=user_id,
        media_kind=MediaKind.movie,
        media_id=movie_id,
    )
    assert state.watched is False
    assert state.source is None
    assert state.play_count == 4
    assert repo.watch_states[key].play_count == 4
    assert repo.watch_states[key].source == "derived"
    assert repo.watch_states[key].watched is False


async def test_mark_season_play_count_matches_single_item_actions() -> None:
    from miramedia.shows.schemas import Episode as EpisodeSchema
    from miramedia.shows.schemas import (
        EpisodeId,
        EpisodeNumber,
        Season,
        SeasonNumber,
        ShowId,
    )

    user_id = uuid.uuid4()
    other_id = uuid.uuid4()
    show_id = ShowId(uuid.uuid4())
    counted_id = EpisodeId(uuid.uuid4())
    fresh_id = EpisodeId(uuid.uuid4())
    repo = FakePlaybackRepository()
    service, repo, _, show_repo = _watched_service(repo)
    show_repo.get_season_by_number = AsyncMock(
        return_value=Season(
            number=SeasonNumber(1),
            episodes=[
                EpisodeSchema(id=counted_id, number=EpisodeNumber(1), title="One"),
                EpisodeSchema(id=fresh_id, number=EpisodeNumber(2), title="Two"),
            ],
        )
    )
    counted_media = UUID(str(counted_id))
    fresh_media = UUID(str(fresh_id))
    counted_key = repo._watch_key(user_id, MediaKind.episode, counted_media)
    fresh_key = repo._watch_key(user_id, MediaKind.episode, fresh_media)
    other_key = repo._watch_key(other_id, MediaKind.episode, fresh_media)
    repo.watch_states[counted_key] = WatchState(
        media_kind="episode",
        media_id=counted_media,
        watched=True,
        source="derived",
        watched_at=datetime(2024, 6, 1, tzinfo=UTC),
        play_count=4,
    )
    repo.watch_states[other_key] = WatchState(
        media_kind="episode",
        media_id=fresh_media,
        watched=True,
        source="manual",
        watched_at=datetime(2024, 7, 1, tzinfo=UTC),
        play_count=8,
    )

    async def mark(watched: bool) -> None:
        await service.set_season_watched(
            user_id=user_id,
            data=SeasonWatchStateUpdate(
                show_id=UUID(str(show_id)),
                season_number=1,
                watched=watched,
            ),
        )

    await mark(True)
    assert repo.watch_states[counted_key].play_count == 4
    assert repo.watch_states[counted_key].source == "manual"
    assert repo.watch_states[fresh_key].play_count == 1
    assert repo.watch_states[other_key].play_count == 8
    assert repo.watch_states[other_key].source == "manual"
    await mark(True)
    assert repo.watch_states[counted_key].play_count == 4
    assert repo.watch_states[fresh_key].play_count == 1
    await mark(False)
    assert repo.watch_states[counted_key].play_count == 4
    assert repo.watch_states[counted_key].watched is False
    assert repo.watch_states[fresh_key].play_count == 1
    assert repo.watch_states[fresh_key].watched is False
    assert repo.watch_states[other_key].play_count == 8


async def test_set_watched_without_clear_progress_unchanged() -> None:
    user_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    service, repo, _, _ = _watched_service()
    state = await service.set_watched(
        user_id=user_id,
        data=WatchStateUpdate(
            media_kind="movie",
            media_id=movie_id,
            watched=True,
        ),
    )
    assert state.watched is True
    assert repo._watch_key(user_id, MediaKind.movie, movie_id) in repo.watch_states


@pytest.mark.parametrize(
    ("media_kind", "media_literal"),
    [
        (MediaKind.movie, "movie"),
        (MediaKind.episode, "episode"),
    ],
)
@pytest.mark.parametrize("watched", [True, False])
async def test_set_watched_clearing_progress_success(
    media_kind: MediaKind,
    media_literal: str,
    watched: bool,
) -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    media_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(file_id=file_id, media_kind=media_kind, media_id=media_id)
    service, repo, movie_repo, show_repo = _watched_service(repo)
    if media_kind == MediaKind.movie:
        movie_repo.get_movie_file_by_id = AsyncMock(return_value=MagicMock())
    else:
        show_repo.get_episode_file_by_id = AsyncMock(return_value=MagicMock())
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_id,
        media_kind=media_kind,
        position_ms=50_000,
        duration_ms=100_000,
        completed=False,
    )
    state = await service.set_watched(
        user_id=user_id,
        data=WatchStateUpdate(
            media_kind=media_literal,
            media_id=media_id,
            watched=watched,
            clear_progress_file_id=file_id,
        ),
    )
    assert state.watched is watched
    assert state.source == "manual"
    assert repo._progress_key(user_id, file_id) not in repo.progress


async def test_set_watched_clearing_progress_absent_progress_ok() -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, _, movie_repo, _ = _watched_service(repo)
    movie_repo.get_movie_file_by_id = AsyncMock(return_value=MagicMock())
    state = await service.set_watched(
        user_id=user_id,
        data=WatchStateUpdate(
            media_kind="movie",
            media_id=movie_id,
            watched=True,
            clear_progress_file_id=file_id,
        ),
    )
    assert state.watched is True


async def test_set_watched_clearing_progress_rejects_wrong_media_id() -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    other_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, repo, movie_repo, _ = _watched_service(repo)
    movie_repo.get_movie_file_by_id = AsyncMock(return_value=MagicMock())
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=50_000,
        duration_ms=100_000,
        completed=False,
    )
    from miramedia.exceptions import NotFoundError

    with pytest.raises(NotFoundError, match="Playback progress not found"):
        await service.set_watched(
            user_id=user_id,
            data=WatchStateUpdate(
                media_kind="movie",
                media_id=other_id,
                watched=True,
                clear_progress_file_id=file_id,
            ),
        )
    assert repo._progress_key(user_id, file_id) in repo.progress


async def test_set_watched_clearing_progress_rejects_missing_file() -> None:
    from miramedia.exceptions import NotFoundError

    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    service, repo, movie_repo, _ = _watched_service()
    movie_repo.get_movie_file_by_id = AsyncMock(return_value=None)
    with pytest.raises(NotFoundError, match="Movie file not found"):
        await service.set_watched(
            user_id=user_id,
            data=WatchStateUpdate(
                media_kind="movie",
                media_id=movie_id,
                watched=True,
                clear_progress_file_id=file_id,
            ),
        )
    assert repo.progress == {}


async def test_set_watched_clearing_progress_isolated_by_user() -> None:
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, repo, movie_repo, _ = _watched_service(repo)
    movie_repo.get_movie_file_by_id = AsyncMock(return_value=MagicMock())
    await repo.upsert_progress(
        user_id=owner_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=50_000,
        duration_ms=100_000,
        completed=False,
    )
    other_file = uuid.uuid4()
    repo.seed_logical_media(
        file_id=other_file, media_kind=MediaKind.movie, media_id=movie_id
    )
    await repo.upsert_progress(
        user_id=other_id,
        file_id=other_file,
        media_kind=MediaKind.movie,
        position_ms=40_000,
        duration_ms=100_000,
        completed=False,
    )
    await service.set_watched(
        user_id=owner_id,
        data=WatchStateUpdate(
            media_kind="movie",
            media_id=movie_id,
            watched=True,
            clear_progress_file_id=file_id,
        ),
    )
    assert repo._progress_key(owner_id, file_id) not in repo.progress
    assert repo._progress_key(other_id, other_file) in repo.progress


@pytest.mark.parametrize(
    "fail_attr",
    ["fail_after_progress_delete", "fail_after_watch_upsert"],
)
async def test_set_watched_clearing_progress_rolls_back_on_write_failure(
    fail_attr: str,
) -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    setattr(repo, fail_attr, True)
    service, repo, movie_repo, _ = _watched_service(repo)
    movie_repo.get_movie_file_by_id = AsyncMock(return_value=MagicMock())
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=50_000,
        duration_ms=100_000,
        completed=False,
    )
    key = repo._watch_key(user_id, MediaKind.movie, movie_id)
    with pytest.raises(RuntimeError):
        await service.set_watched(
            user_id=user_id,
            data=WatchStateUpdate(
                media_kind="movie",
                media_id=movie_id,
                watched=True,
                clear_progress_file_id=file_id,
            ),
        )
    assert repo._progress_key(user_id, file_id) in repo.progress
    assert key not in repo.watch_states


async def test_set_watched_clearing_progress_rolls_back_on_watchlist_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.config import MiraMediaConfig

    cfg = MiraMediaConfig().watchlists
    cfg.auto_remove_watched = True
    cfg.native.enabled = True
    cfg.native.custom_lists = True

    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, repo, movie_repo, _ = _watched_service(repo)
    movie_repo.get_movie_file_by_id = AsyncMock(return_value=MagicMock())
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=50_000,
        duration_ms=100_000,
        completed=False,
    )

    async def boom(*_args, **_kwargs):
        msg = "watchlist write failed"
        raise RuntimeError(msg)

    monkeypatch.setattr(
        "miramedia.playback.service.auto_remove_watched_media_ids",
        boom,
    )

    with pytest.raises(RuntimeError, match="watchlist write failed"):
        await service.set_watched(
            user_id=user_id,
            data=WatchStateUpdate(
                media_kind="movie",
                media_id=movie_id,
                watched=True,
                clear_progress_file_id=file_id,
            ),
        )
    assert repo._progress_key(user_id, file_id) in repo.progress


async def test_set_watched_clearing_progress_rolls_back_on_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.config import MiraMediaConfig

    cfg = MiraMediaConfig().watchlists
    cfg.auto_remove_watched = True
    cfg.native.enabled = True
    cfg.native.custom_lists = True

    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, repo, movie_repo, _ = _watched_service(repo)
    movie_repo.get_movie_file_by_id = AsyncMock(return_value=MagicMock())
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=50_000,
        duration_ms=100_000,
        completed=False,
    )

    async def cancel(*_args, **_kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(
        "miramedia.playback.service.auto_remove_watched_media_ids",
        cancel,
    )

    with pytest.raises(asyncio.CancelledError):
        await service.set_watched(
            user_id=user_id,
            data=WatchStateUpdate(
                media_kind="movie",
                media_id=movie_id,
                watched=True,
                clear_progress_file_id=file_id,
            ),
        )
    assert repo._progress_key(user_id, file_id) in repo.progress


async def test_set_watched_clearing_progress_keeps_play_count() -> None:
    user_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    repo = FakePlaybackRepository()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=movie_id
    )
    service, repo, movie_repo, _ = _watched_service(repo)
    movie_repo.get_movie_file_by_id = AsyncMock(return_value=MagicMock())
    key = repo._watch_key(user_id, MediaKind.movie, movie_id)
    repo.watch_states[key] = WatchState(
        media_kind="movie",
        media_id=movie_id,
        watched=True,
        source="derived",
        watched_at=datetime.now(UTC),
        play_count=5,
    )
    await repo.upsert_progress(
        user_id=user_id,
        file_id=file_id,
        media_kind=MediaKind.movie,
        position_ms=50_000,
        duration_ms=100_000,
        completed=False,
    )
    state = await service.set_watched(
        user_id=user_id,
        data=WatchStateUpdate(
            media_kind="movie",
            media_id=movie_id,
            watched=True,
            clear_progress_file_id=file_id,
        ),
    )
    assert state.play_count == 5
    assert repo.watch_states[key].play_count == 5
