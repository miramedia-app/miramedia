from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

from miramedia.playback.schemas import (
    MediaKind,
    PlaybackProgress,
    PlaybackProgressUpsert,
    WatchState,
)
from miramedia.playback.service import PlaybackService
from miramedia.torrents.mediainfo import MediaFileInfo
from tests.fakes.repositories import FakePlaybackRepository


def test_completion_cycles_increment_count_and_manual_watch_preserves_history(
    monkeypatch,
) -> None:
    async def no_auto_remove(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(
        "miramedia.playback.service.auto_remove_watched_media_ids", no_auto_remove
    )
    repo = FakePlaybackRepository()
    user_id, media_id, file_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=media_id
    )
    movies = MagicMock()
    shows = MagicMock()

    async def movie_file(_file_id):
        return object()

    movies.get_movie_file_by_id = movie_file
    service = PlaybackService(
        repository=repo, movie_repository=movies, show_repository=shows
    )

    async def run() -> None:
        full = PlaybackProgressUpsert(
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=100_000,
            duration_ms=100_000,
        )
        await service.upsert_progress(user_id=user_id, data=full)
        key = repo._watch_key(user_id, MediaKind.movie, media_id)
        assert repo.watch_states[key].play_count == 1
        partial = PlaybackProgressUpsert(
            file_id=file_id,
            media_kind=MediaKind.movie,
            position_ms=20_000,
            duration_ms=100_000,
        )
        await service.upsert_progress(user_id=user_id, data=partial)
        await service.upsert_progress(user_id=user_id, data=full)
        assert repo.watch_states[key].play_count == 2
        await repo.set_watched(
            user_id=user_id,
            media_kind=MediaKind.movie,
            media_id=uuid.uuid4(),
            watched=True,
        )
        manual_id = next(
            key[2]
            for key in repo.watch_states
            if key[0] == user_id and key[2] != media_id
        )
        assert (
            repo.watch_states[
                repo._watch_key(user_id, MediaKind.movie, manual_id)
            ].play_count
            == 1
        )
        await repo.set_watched(
            user_id=user_id,
            media_kind=MediaKind.movie,
            media_id=manual_id,
            watched=True,
        )
        assert (
            repo.watch_states[
                repo._watch_key(user_id, MediaKind.movie, manual_id)
            ].play_count
            == 1
        )
        await repo.set_watched(
            user_id=user_id,
            media_kind=MediaKind.movie,
            media_id=manual_id,
            watched=False,
        )
        assert (
            repo.watch_states[
                repo._watch_key(user_id, MediaKind.movie, manual_id)
            ].play_count
            == 1
        )

    asyncio.run(run())


def _progress_row(
    *,
    file_id: uuid.UUID,
    media_kind: MediaKind,
    completed: bool,
) -> PlaybackProgress:
    return PlaybackProgress(
        file_id=file_id,
        media_kind=media_kind,
        position_ms=95_000 if completed else 20_000,
        duration_ms=100_000,
        completed=completed,
        updated_at=datetime.now(UTC),
    )


def _watch_row(
    *,
    media_kind: MediaKind,
    media_id: uuid.UUID,
    watched: bool,
    play_count: int,
    source: str,
    watched_at: datetime | None,
) -> WatchState:
    kind = "movie" if media_kind == MediaKind.movie else "episode"
    return WatchState(
        media_kind=kind,
        media_id=media_id,
        watched=watched,
        source=source,
        watched_at=watched_at,
        play_count=play_count,
    )


def test_clear_manual_override_keeps_historical_count() -> None:
    async def run() -> None:
        cases = (
            (MediaKind.movie, True, True),
            (MediaKind.movie, False, True),
            (MediaKind.movie, True, False),
            (MediaKind.episode, False, False),
        )
        for media_kind, manual_watched, completed in cases:
            repo = FakePlaybackRepository()
            user_id, other_id = uuid.uuid4(), uuid.uuid4()
            media_id, file_id = uuid.uuid4(), uuid.uuid4()
            derived_id = uuid.uuid4()
            repo.seed_logical_media(
                file_id=file_id, media_kind=media_kind, media_id=media_id
            )
            repo.progress[repo._progress_key(user_id, file_id)] = _progress_row(
                file_id=file_id, media_kind=media_kind, completed=completed
            )
            manual_at = datetime(2024, 3, 1, tzinfo=UTC) if manual_watched else None
            key = repo._watch_key(user_id, media_kind, media_id)
            repo.watch_states[key] = _watch_row(
                media_kind=media_kind,
                media_id=media_id,
                watched=manual_watched,
                play_count=4,
                source="manual",
                watched_at=manual_at,
            )
            other_key = repo._watch_key(other_id, media_kind, media_id)
            repo.watch_states[other_key] = _watch_row(
                media_kind=media_kind,
                media_id=media_id,
                watched=True,
                play_count=7,
                source="manual",
                watched_at=datetime(2024, 4, 1, tzinfo=UTC),
            )
            derived_at = datetime(2024, 5, 1, tzinfo=UTC)
            derived_key = repo._watch_key(user_id, media_kind, derived_id)
            repo.watch_states[derived_key] = _watch_row(
                media_kind=media_kind,
                media_id=derived_id,
                watched=True,
                play_count=5,
                source="derived",
                watched_at=derived_at,
            )
            derived_before = repo.watch_states[derived_key].model_copy(deep=True)

            state = await repo.clear_watched_override(
                user_id=user_id,
                media_kind=media_kind,
                media_id=media_id,
            )

            assert state.play_count == 4
            assert state.watched is completed
            if completed:
                assert state.source == "derived"
                assert state.watched_at is not None
            else:
                assert state.source is None
                assert state.watched_at is None
            stored = repo.watch_states[key]
            assert stored.play_count == 4
            assert stored.source == "derived"
            assert stored.watched is completed
            if completed:
                assert stored.watched_at is not None
            else:
                assert stored.watched_at is None
            assert repo.watch_states[other_key].play_count == 7
            assert repo.watch_states[other_key].source == "manual"
            assert repo.watch_states[derived_key] == derived_before

            again = await repo.clear_watched_override(
                user_id=user_id,
                media_kind=media_kind,
                media_id=media_id,
            )
            assert again.play_count == 4
            assert again.watched is completed
            assert repo.watch_states[key].play_count == 4
            assert repo.watch_states[key].watched_at == stored.watched_at

    asyncio.run(run())


def test_clear_missing_override_is_idempotent() -> None:
    async def run() -> None:
        repo = FakePlaybackRepository()
        user_id, media_id, file_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        repo.seed_logical_media(
            file_id=file_id, media_kind=MediaKind.movie, media_id=media_id
        )
        repo.progress[repo._progress_key(user_id, file_id)] = _progress_row(
            file_id=file_id, media_kind=MediaKind.movie, completed=True
        )
        key = repo._watch_key(user_id, MediaKind.movie, media_id)

        state = await repo.clear_watched_override(
            user_id=user_id,
            media_kind=MediaKind.movie,
            media_id=media_id,
        )
        assert state.watched is True
        assert state.source == "derived"
        assert state.play_count == 0
        assert key not in repo.watch_states

        again = await repo.clear_watched_override(
            user_id=user_id,
            media_kind=MediaKind.movie,
            media_id=media_id,
        )
        assert again.play_count == 0
        assert again.watched is True
        assert key not in repo.watch_states

    asyncio.run(run())


def test_bulk_episode_counts_match_single_item_actions() -> None:
    async def run() -> None:
        repo = FakePlaybackRepository()
        user_id, other_id = uuid.uuid4(), uuid.uuid4()
        new_id, counted_id, derived_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        counted_key = repo._watch_key(user_id, MediaKind.episode, counted_id)
        derived_key = repo._watch_key(user_id, MediaKind.episode, derived_id)
        other_key = repo._watch_key(other_id, MediaKind.episode, new_id)
        repo.watch_states[counted_key] = _watch_row(
            media_kind=MediaKind.episode,
            media_id=counted_id,
            watched=False,
            play_count=4,
            source="manual",
            watched_at=None,
        )
        repo.watch_states[derived_key] = _watch_row(
            media_kind=MediaKind.episode,
            media_id=derived_id,
            watched=True,
            play_count=6,
            source="derived",
            watched_at=datetime(2024, 6, 1, tzinfo=UTC),
        )
        repo.watch_states[other_key] = _watch_row(
            media_kind=MediaKind.episode,
            media_id=new_id,
            watched=True,
            play_count=8,
            source="manual",
            watched_at=datetime(2024, 7, 1, tzinfo=UTC),
        )

        await repo.set_episodes_watched(
            user_id=user_id,
            episode_ids=[new_id, counted_id, derived_id],
            watched=True,
        )
        new_key = repo._watch_key(user_id, MediaKind.episode, new_id)
        assert repo.watch_states[new_key].play_count == 1
        assert repo.watch_states[counted_key].play_count == 4
        assert repo.watch_states[derived_key].play_count == 6
        assert repo.watch_states[derived_key].source == "manual"
        assert repo.watch_states[other_key].play_count == 8
        assert repo.watch_states[other_key].source == "manual"

        await repo.set_episodes_watched(
            user_id=user_id,
            episode_ids=[new_id, counted_id, derived_id],
            watched=True,
        )
        assert repo.watch_states[new_key].play_count == 1
        assert repo.watch_states[counted_key].play_count == 4
        assert repo.watch_states[derived_key].play_count == 6

        await repo.set_episodes_watched(
            user_id=user_id,
            episode_ids=[new_id, counted_id, derived_id],
            watched=False,
        )
        assert repo.watch_states[new_key].play_count == 1
        assert repo.watch_states[counted_key].play_count == 4
        assert repo.watch_states[derived_key].play_count == 6
        assert repo.watch_states[new_key].watched is False
        assert repo.watch_states[other_key].play_count == 8

    asyncio.run(run())


def test_delete_all_progress_clears_derived_rows_and_keeps_counts() -> None:
    async def run() -> None:
        repo = FakePlaybackRepository()
        user_id, other_id = uuid.uuid4(), uuid.uuid4()
        completed_id, incomplete_id = uuid.uuid4(), uuid.uuid4()
        manual_on_id, manual_off_id = uuid.uuid4(), uuid.uuid4()
        other_media_id = uuid.uuid4()
        completed_file, incomplete_file = uuid.uuid4(), uuid.uuid4()
        other_file = uuid.uuid4()
        repo.seed_logical_media(
            file_id=completed_file, media_kind=MediaKind.movie, media_id=completed_id
        )
        repo.seed_logical_media(
            file_id=incomplete_file,
            media_kind=MediaKind.episode,
            media_id=incomplete_id,
        )
        repo.seed_logical_media(
            file_id=other_file, media_kind=MediaKind.movie, media_id=other_media_id
        )
        completed_seen = datetime(2024, 1, 2, tzinfo=UTC)
        manual_on_at = datetime(2024, 3, 2, tzinfo=UTC)
        other_seen = datetime(2024, 4, 2, tzinfo=UTC)
        repo.progress[repo._progress_key(user_id, completed_file)] = _progress_row(
            file_id=completed_file, media_kind=MediaKind.movie, completed=True
        )
        repo.progress[repo._progress_key(user_id, incomplete_file)] = _progress_row(
            file_id=incomplete_file, media_kind=MediaKind.episode, completed=False
        )
        repo.progress[repo._progress_key(other_id, other_file)] = _progress_row(
            file_id=other_file, media_kind=MediaKind.movie, completed=True
        )
        completed_key = repo._watch_key(user_id, MediaKind.movie, completed_id)
        incomplete_key = repo._watch_key(user_id, MediaKind.episode, incomplete_id)
        manual_on_key = repo._watch_key(user_id, MediaKind.movie, manual_on_id)
        manual_off_key = repo._watch_key(user_id, MediaKind.episode, manual_off_id)
        other_key = repo._watch_key(other_id, MediaKind.movie, other_media_id)
        repo.watch_states[completed_key] = _watch_row(
            media_kind=MediaKind.movie,
            media_id=completed_id,
            watched=True,
            play_count=4,
            source="derived",
            watched_at=completed_seen,
        )
        repo.watch_states[incomplete_key] = _watch_row(
            media_kind=MediaKind.episode,
            media_id=incomplete_id,
            watched=False,
            play_count=2,
            source="derived",
            watched_at=None,
        )
        repo.watch_states[manual_on_key] = _watch_row(
            media_kind=MediaKind.movie,
            media_id=manual_on_id,
            watched=True,
            play_count=7,
            source="manual",
            watched_at=manual_on_at,
        )
        repo.watch_states[manual_off_key] = _watch_row(
            media_kind=MediaKind.episode,
            media_id=manual_off_id,
            watched=False,
            play_count=3,
            source="manual",
            watched_at=None,
        )
        repo.watch_states[other_key] = _watch_row(
            media_kind=MediaKind.movie,
            media_id=other_media_id,
            watched=True,
            play_count=9,
            source="derived",
            watched_at=other_seen,
        )
        manual_on_before = repo.watch_states[manual_on_key].model_copy(deep=True)
        manual_off_before = repo.watch_states[manual_off_key].model_copy(deep=True)
        other_before = repo.watch_states[other_key].model_copy(deep=True)
        other_progress = repo.progress[repo._progress_key(other_id, other_file)]

        await repo.delete_all_progress(user_id=user_id)

        assert repo._progress_key(user_id, completed_file) not in repo.progress
        assert repo._progress_key(user_id, incomplete_file) not in repo.progress
        assert repo.progress[repo._progress_key(other_id, other_file)] == other_progress
        assert repo.watch_states[completed_key].watched is False
        assert repo.watch_states[completed_key].watched_at is None
        assert repo.watch_states[completed_key].play_count == 4
        assert repo.watch_states[completed_key].source == "derived"
        assert repo.watch_states[incomplete_key].watched is False
        assert repo.watch_states[incomplete_key].watched_at is None
        assert repo.watch_states[incomplete_key].play_count == 2
        assert repo.watch_states[manual_on_key] == manual_on_before
        assert repo.watch_states[manual_off_key] == manual_off_before
        assert repo.watch_states[other_key] == other_before

        await repo.delete_all_progress(user_id=user_id)

        assert repo._progress_key(user_id, completed_file) not in repo.progress
        assert repo.watch_states[completed_key].play_count == 4
        assert repo.watch_states[completed_key].watched is False
        assert repo.watch_states[completed_key].watched_at is None
        assert repo.watch_states[incomplete_key].play_count == 2
        assert repo.watch_states[manual_on_key] == manual_on_before
        assert repo.watch_states[manual_off_key] == manual_off_before
        assert repo.watch_states[other_key] == other_before

    asyncio.run(run())


def test_a_short_duration_from_the_client_does_not_complete_a_title(
    monkeypatch, tmp_path
) -> None:
    async def analyze(_path):
        return MediaFileInfo(duration_s=6_000.0)

    monkeypatch.setattr("miramedia.playback.service.analyze_async", analyze)
    repo = FakePlaybackRepository()
    user_id, media_id, file_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    repo.seed_logical_media(
        file_id=file_id, media_kind=MediaKind.movie, media_id=media_id
    )
    repo.video_paths[file_id] = tmp_path / "movie.mkv"
    movies = MagicMock()
    movies.get_movie_file_by_id = AsyncMock(return_value=object())
    repo.db = AsyncMock()
    service = PlaybackService(repo, movies, MagicMock())

    async def report(position_ms: int, duration_ms: int) -> PlaybackProgress | None:
        return await service.upsert_progress(
            user_id=user_id,
            data=PlaybackProgressUpsert(
                file_id=file_id,
                media_kind=MediaKind.movie,
                position_ms=position_ms,
                duration_ms=duration_ms,
            ),
        )

    async def run() -> None:
        short = await report(58_000, 60_000)
        assert short is not None
        assert short.completed is False
        assert short.duration_ms == 6_000_000
        # A small difference comes from the container: the client is right.
        full = await report(5_900_000, 5_900_000)
        assert full is not None
        assert full.completed is True
        assert full.duration_ms == 5_900_000

    asyncio.run(run())
