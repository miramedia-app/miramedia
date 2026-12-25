"""PostgreSQL integration tests for watchlist item resolution."""

from __future__ import annotations

import asyncio
import contextlib
import uuid

import pytest
from sqlalchemy import select

from miramedia.exceptions import ConflictError, NotFoundError, UnprocessableEntityError
from miramedia.file_status import ImportOutcome
from miramedia.movies.repository import MovieRepository
from miramedia.playback.models import (
    MediaWatchState,
    PlaybackProgress,
    WatchStateSource,
)
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.shows.repository import ShowRepository
from miramedia.watchlists.models import WatchlistItem
from miramedia.watchlists.repository import WatchlistRepository
from miramedia.watchlists.schemas import (
    WatchlistCreate,
    WatchlistItemCreate,
    WatchlistReorder,
)
from miramedia.watchlists.service import WatchlistService
from tests.integration.builders import insert_movie_file, insert_show_episode_file

pytestmark = pytest.mark.integration


async def _seed_user(db) -> uuid.UUID:
    from miramedia.auth.db import User

    user_id = uuid.uuid4()
    db.add(
        User(
            id=user_id,
            email=f"{user_id.hex}@test.local",
            hashed_password="x",
            is_active=True,
            is_superuser=False,
            is_verified=True,
        )
    )
    await db.commit()
    return user_id


async def _service(db) -> WatchlistService:
    return WatchlistService(
        WatchlistRepository(db),
        MovieRepository(db),
        ShowRepository(db),
    )


async def _create_list(db, *, user_id: uuid.UUID, name: str = "List") -> uuid.UUID:
    service = await _service(db)
    detail = await service.create_watchlist(
        user_id=user_id,
        data=WatchlistCreate(name=name),
    )
    return detail.id


async def _insert_unique_movie_file(db):
    from miramedia.movies.models import Movie, MovieFile
    from miramedia.torrents.schemas import Quality

    movie_id = uuid.uuid4()
    file_id = uuid.uuid4()
    movie = Movie(
        id=movie_id,
        external_id=f"ext-movie-{movie_id.hex}",
        metadata_provider="native",
        name="Integration Movie",
        overview="",
        year=2026,
    )
    movie_file = MovieFile(
        id=file_id,
        movie_id=movie_id,
        quality=Quality.hd,
        import_status=ImportOutcome.imported,
    )
    db.add_all([movie, movie_file])
    await db.commit()
    return movie, movie_file


async def _insert_unique_show_episode_file(
    db,
    *,
    import_status: ImportOutcome = ImportOutcome.imported,
) -> tuple[Show, EpisodeFile]:
    from miramedia.torrents.schemas import Quality

    show_id = uuid.uuid4()
    season_id = uuid.uuid4()
    episode_id = uuid.uuid4()
    file_id = uuid.uuid4()
    show = Show(
        id=show_id,
        external_id=f"ext-show-{show_id.hex}",
        metadata_provider="native",
        name="Integration Show",
        overview="",
        year=2026,
    )
    season = Season(id=season_id, show_id=show_id, number=1)
    episode = Episode(
        id=episode_id,
        season_id=season_id,
        number=1,
        title="Pilot",
        overview=None,
    )
    episode_file = EpisodeFile(
        id=file_id,
        episode_id=episode_id,
        quality=Quality.hd,
        import_status=import_status,
    )
    db.add_all([show, season, episode, episode_file])
    await db.commit()
    return show, episode_file


def test_movie_item_resolves_title_poster_and_watched(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        movie, movie_file = await insert_movie_file(db)
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="movie", media_id=movie.id),
        )
        db.add(
            MediaWatchState(
                user_id=user_id,
                movie_id=movie.id,
                watched=True,
                source=WatchStateSource.manual,
            )
        )
        await db.commit()

        detail = await service.get_watchlist(user_id=user_id, watchlist_id=watchlist_id)

        assert detail is not None
        item = detail.items[0]
        assert item.media_kind == "movie"
        assert item.title == movie.name
        assert item.poster_media_id == movie.id
        assert item.watched is True
        assert item.file_id == movie_file.id
        assert item.year == movie.year

    run_async(_run())


def test_episode_item_resolves_playback_progress(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        show, episode_file = await insert_show_episode_file(db)
        episode_id = episode_file.episode_id
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="episode", media_id=episode_id),
        )
        db.add(
            PlaybackProgress(
                user_id=user_id,
                episode_file_id=episode_file.id,
                position_ms=30_000,
                duration_ms=100_000,
                completed=False,
            )
        )
        await db.commit()

        detail = await service.get_watchlist(user_id=user_id, watchlist_id=watchlist_id)

        assert detail is not None
        item = detail.items[0]
        assert item.media_kind == "episode"
        assert item.show_id == show.id
        assert item.file_id == episode_file.id
        assert item.position_ms == 30_000
        assert item.watched is False

    run_async(_run())


def test_show_item_resolves_next_episode_for_unstarted_show(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        show, episode_file = await insert_show_episode_file(db)
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="show", media_id=show.id),
        )

        detail = await service.get_watchlist(user_id=user_id, watchlist_id=watchlist_id)

        assert detail is not None
        item = detail.items[0]
        assert item.media_kind == "show"
        assert item.next_episode is not None
        assert item.next_episode.media_id == episode_file.episode_id
        assert item.next_episode.file_id == episode_file.id
        assert item.show_status is None

    run_async(_run())


def test_show_item_without_download_reports_no_download_status(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        show, _episode_file = await insert_show_episode_file(
            db, import_status=ImportOutcome.pending
        )
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="show", media_id=show.id),
        )

        detail = await service.get_watchlist(user_id=user_id, watchlist_id=watchlist_id)

        assert detail is not None
        item = detail.items[0]
        assert item.next_episode is None
        assert item.show_status == "no_downloaded_episode_available"

    run_async(_run())


def test_show_item_all_watched_reports_completion_status(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        show, episode_file = await insert_show_episode_file(db)
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="show", media_id=show.id),
        )
        db.add(
            MediaWatchState(
                user_id=user_id,
                episode_id=episode_file.episode_id,
                watched=True,
                source=WatchStateSource.manual,
            )
        )
        await db.commit()

        detail = await service.get_watchlist(user_id=user_id, watchlist_id=watchlist_id)

        assert detail is not None
        item = detail.items[0]
        assert item.next_episode is None
        assert item.show_status == "all_available_episodes_watched"

    run_async(_run())


def test_items_return_in_manual_position_order(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        movie_a, _ = await _insert_unique_movie_file(db)
        movie_b, _ = await _insert_unique_movie_file(db)
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)
        second, _ = await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="movie", media_id=movie_b.id),
        )
        first, _ = await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="movie", media_id=movie_a.id),
        )
        await service.reorder_items(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistReorder(item_ids=[first.id, second.id]),
        )

        detail = await service.get_watchlist(user_id=user_id, watchlist_id=watchlist_id)

        assert detail is not None
        assert [item.media_id for item in detail.items] == [movie_a.id, movie_b.id]
        assert [item.position for item in detail.items] == [0, 1]

    run_async(_run())


def test_reorder_succeeds_after_removal_leaves_position_gap(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        movie_a, _ = await _insert_unique_movie_file(db)
        movie_b, _ = await _insert_unique_movie_file(db)
        movie_c, _ = await _insert_unique_movie_file(db)
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)
        first, _ = await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="movie", media_id=movie_a.id),
        )
        second, _ = await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="movie", media_id=movie_b.id),
        )
        third, _ = await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="movie", media_id=movie_c.id),
        )
        # Removing the first item leaves surviving positions {1, 2} — both
        # >= len(remaining) with the old offset = len(item_ids) = 2.
        removed = await service.remove_item(
            user_id=user_id, watchlist_id=watchlist_id, item_id=first.id
        )
        assert removed is True

        detail = await service.reorder_items(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistReorder(item_ids=[third.id, second.id]),
        )

        assert [item.id for item in detail.items] == [third.id, second.id]
        assert [item.position for item in detail.items] == [0, 1]

    run_async(_run())


def test_remove_item_miss_leaves_session_clean(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)

        removed = await service.remove_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            item_id=uuid.uuid4(),  # no such item -> rowcount 0
        )
        assert removed is False
        assert db.in_transaction() is False
        detail = await service.get_watchlist(user_id=user_id, watchlist_id=watchlist_id)
        assert detail is not None
        assert detail.items == []

    run_async(_run())


class _CommittingRepository(WatchlistRepository):
    """The repository with the commit of the service after a create."""

    async def create(self, **values) -> "Watchlist":
        row = await super().create(**values)
        await self.db.commit()
        return row


def test_create_duplicate_name_race_raises_conflict(db, run_async) -> None:
    async def _run() -> None:
        from miramedia.exceptions import ConflictError

        user_id = await _seed_user(db)
        repo = _CommittingRepository(db)
        await repo.create(user_id=user_id, name="Favorites", description=None)
        with pytest.raises(ConflictError):
            await repo.create(user_id=user_id, name="FAVORITES", description=None)
        assert await repo.count_lists(user_id=user_id) == 1

    run_async(_run())


def test_mixed_kind_list_resolves_all_items_batched(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)

        movie_manual, movie_manual_file = await _insert_unique_movie_file(db)
        movie_progress, movie_progress_file = await _insert_unique_movie_file(db)
        show_with_ep, episode_file = await _insert_unique_show_episode_file(db)
        _, episode_progress_file = await _insert_unique_show_episode_file(db)
        episode_id_with_progress = episode_progress_file.episode_id
        show_no_download, _ = await _insert_unique_show_episode_file(
            db, import_status=ImportOutcome.pending
        )

        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="movie", media_id=movie_manual.id),
        )
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="movie", media_id=movie_progress.id),
        )
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(
                media_kind="episode", media_id=episode_id_with_progress
            ),
        )
        _, untouched_episode_file = await _insert_unique_show_episode_file(db)
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(
                media_kind="episode", media_id=untouched_episode_file.episode_id
            ),
        )
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="show", media_id=show_with_ep.id),
        )
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="show", media_id=show_no_download.id),
        )

        db.add(
            MediaWatchState(
                user_id=user_id,
                movie_id=movie_manual.id,
                watched=True,
                source=WatchStateSource.manual,
            )
        )
        db.add(
            PlaybackProgress(
                user_id=user_id,
                movie_file_id=movie_progress_file.id,
                position_ms=50_000,
                duration_ms=100_000,
                completed=True,
            )
        )
        db.add(
            PlaybackProgress(
                user_id=user_id,
                episode_file_id=episode_progress_file.id,
                position_ms=12_000,
                duration_ms=100_000,
                completed=False,
            )
        )
        await db.commit()

        detail = await _CommittingRepository(db).get_detail(
            user_id=user_id, watchlist_id=watchlist_id
        )

        assert detail is not None
        assert [i.position for i in detail.items] == list(range(6))

        by_media = {item.media_id: item for item in detail.items}

        manual_item = by_media[movie_manual.id]
        assert manual_item.media_kind == "movie"
        assert manual_item.title == movie_manual.name
        assert manual_item.watched is True
        assert manual_item.file_id == movie_manual_file.id

        progress_movie_item = by_media[movie_progress.id]
        assert progress_movie_item.media_kind == "movie"
        assert progress_movie_item.watched is True
        assert progress_movie_item.file_id == movie_progress_file.id

        episode_progress_item = by_media[episode_id_with_progress]
        assert episode_progress_item.media_kind == "episode"
        assert episode_progress_item.file_id == episode_progress_file.id
        assert episode_progress_item.position_ms == 12_000
        assert episode_progress_item.watched is False

        untouched_item = by_media[untouched_episode_file.episode_id]
        assert untouched_item.media_kind == "episode"
        assert untouched_item.file_id == untouched_episode_file.id
        assert untouched_item.position_ms == 0
        assert untouched_item.watched is False

        show_item = by_media[show_with_ep.id]
        assert show_item.media_kind == "show"
        assert show_item.next_episode is not None
        assert show_item.next_episode.media_id == episode_file.episode_id
        assert show_item.next_episode.file_id == episode_file.id
        assert show_item.show_status is None

        no_download_item = by_media[show_no_download.id]
        assert no_download_item.media_kind == "show"
        assert no_download_item.next_episode is None
        assert no_download_item.show_status == "no_downloaded_episode_available"

    run_async(_run())


def test_media_delete_cascades_watchlist_items(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        movie, _movie_file = await insert_movie_file(db)
        watchlist_id = await _create_list(db, user_id=user_id)
        service = await _service(db)
        await service.add_item(
            user_id=user_id,
            watchlist_id=watchlist_id,
            data=WatchlistItemCreate(media_kind="movie", media_id=movie.id),
        )
        await db.delete(movie)
        await db.commit()

        remaining = (
            (
                await db.execute(
                    select(WatchlistItem).where(
                        WatchlistItem.watchlist_id == watchlist_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert remaining == []

        detail = await service.get_watchlist(user_id=user_id, watchlist_id=watchlist_id)
        assert detail is not None
        assert detail.items == []

    run_async(_run())


def _patch_count_lists_hold(
    monkeypatch: pytest.MonkeyPatch,
    *,
    hold_db_ids: set[int],
    at_count: asyncio.Event,
    release: asyncio.Event,
    entered: set[int],
) -> None:
    original = WatchlistRepository.count_lists

    async def wrapped(self: WatchlistRepository, *, user_id: uuid.UUID) -> int:
        entered.add(id(self.db))
        if id(self.db) in hold_db_ids:
            at_count.set()
            await release.wait()
        return await original(self, user_id=user_id)

    monkeypatch.setattr(WatchlistRepository, "count_lists", wrapped)


def test_concurrent_create_distinct_names_enforces_list_quota(
    make_session,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        setup = make_session()
        user_id = await _seed_user(setup)
        await setup.close()

        at_count = asyncio.Event()
        release = asyncio.Event()
        entered: set[int] = set()
        hold_db_ids: set[int] = set()

        _patch_count_lists_hold(
            monkeypatch,
            hold_db_ids=hold_db_ids,
            at_count=at_count,
            release=release,
            entered=entered,
        )

        async def holder() -> None:
            session = make_session()
            hold_db_ids.add(id(session))
            repo = _CommittingRepository(session)
            async with asyncio.timeout(15):
                await repo.create(
                    user_id=user_id,
                    name="Alpha",
                    description=None,
                    max_lists=1,
                )
            await session.close()

        async def challenger() -> None:
            async with asyncio.timeout(15):
                await at_count.wait()
            session = make_session()
            sid = id(session)
            repo = _CommittingRepository(session)
            create_task = asyncio.create_task(
                repo.create(
                    user_id=user_id,
                    name="Beta",
                    description=None,
                    max_lists=1,
                )
            )
            await asyncio.sleep(0.05)
            if sid in entered:
                create_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await create_task
                msg = "second session entered count_lists before holder released"
                raise AssertionError(msg)
            release.set()
            try:
                async with asyncio.timeout(10):
                    await create_task
            except UnprocessableEntityError:
                pass
            else:
                msg = "expected quota rejection for second distinct-name create"
                raise AssertionError(msg)
            await session.close()

        async with asyncio.timeout(20):
            await asyncio.gather(holder(), challenger())

        verify = make_session()
        assert await _CommittingRepository(verify).count_lists(user_id=user_id) == 1
        await verify.close()

    run_async(_run())


def test_create_same_name_at_limit_raises_conflict_not_quota(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        repo = _CommittingRepository(db)
        await repo.create(
            user_id=user_id,
            name="Favorites",
            description=None,
            max_lists=1,
        )
        with pytest.raises(ConflictError):
            await repo.create(
                user_id=user_id,
                name="favorites",
                description=None,
                max_lists=1,
            )
        assert await repo.count_lists(user_id=user_id) == 1

    run_async(_run())


def test_concurrent_same_name_at_max_one_conflict_not_quota(
    make_session,
    run_async,
) -> None:
    async def _run() -> None:
        setup = make_session()
        user_id = await _seed_user(setup)
        await setup.close()

        barrier = asyncio.Barrier(2)

        async def attempt() -> tuple[str, BaseException | None, object]:
            session = make_session()
            repo = _CommittingRepository(session)
            try:
                await barrier.wait()
                async with asyncio.timeout(15):
                    await repo.create(
                        user_id=user_id,
                        name="Shared",
                        description=None,
                        max_lists=1,
                    )
                return "ok", None, session
            except BaseException as exc:
                return "err", exc, session

        async with asyncio.timeout(20):
            first, second = await asyncio.gather(attempt(), attempt())

        for _status, _exc, session in (first, second):
            await session.close()

        outcomes = [first, second]
        ok_count = sum(1 for status, _exc, _ in outcomes if status == "ok")
        errors = [
            exc for status, exc, _ in outcomes if status == "err" and exc is not None
        ]
        assert ok_count == 1
        assert len(errors) == 1
        assert isinstance(errors[0], ConflictError)
        assert not any(isinstance(exc, UnprocessableEntityError) for exc in errors)

        verify = make_session()
        assert await _CommittingRepository(verify).count_lists(user_id=user_id) == 1
        await verify.close()

    run_async(_run())


def test_create_higher_limit_allows_second_list(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        repo = _CommittingRepository(db)
        await repo.create(
            user_id=user_id,
            name="One",
            description=None,
            max_lists=2,
        )
        await repo.create(
            user_id=user_id,
            name="Two",
            description=None,
            max_lists=2,
        )
        with pytest.raises(UnprocessableEntityError, match="Maximum of 2"):
            await repo.create(
                user_id=user_id,
                name="Three",
                description=None,
                max_lists=2,
            )
        assert await repo.count_lists(user_id=user_id) == 2

    run_async(_run())


def test_concurrent_last_slot_at_higher_limit(
    make_session,
    run_async,
) -> None:
    async def _run() -> None:
        setup = make_session()
        user_id = await _seed_user(setup)
        await _CommittingRepository(setup).create(
            user_id=user_id,
            name="One",
            description=None,
            max_lists=2,
        )
        await setup.close()

        barrier = asyncio.Barrier(2)

        async def attempt(name: str) -> tuple[str, BaseException | None, object]:
            session = make_session()
            repo = _CommittingRepository(session)
            try:
                await barrier.wait()
                async with asyncio.timeout(15):
                    await repo.create(
                        user_id=user_id,
                        name=name,
                        description=None,
                        max_lists=2,
                    )
                return "ok", None, session
            except BaseException as exc:
                return "err", exc, session

        async with asyncio.timeout(20):
            left, right = await asyncio.gather(attempt("Two"), attempt("Three"))

        for _status, _exc, session in (left, right):
            await session.close()

        outcomes = [left, right]
        ok_count = sum(1 for status, _exc, _ in outcomes if status == "ok")
        quota_errors = [
            exc
            for status, exc, _ in outcomes
            if status == "err" and isinstance(exc, UnprocessableEntityError)
        ]
        assert ok_count == 1
        assert len(quota_errors) == 1

        verify = make_session()
        assert await _CommittingRepository(verify).count_lists(user_id=user_id) == 2
        await verify.close()

    run_async(_run())


def test_create_separate_owners_do_not_block_each_other(
    make_session,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        setup = make_session()
        user_a = await _seed_user(setup)
        user_b = await _seed_user(setup)
        await setup.close()

        at_count = asyncio.Event()
        release = asyncio.Event()
        entered: set[int] = set()
        hold_db_ids: set[int] = set()
        owner_b_finished = asyncio.Event()

        _patch_count_lists_hold(
            monkeypatch,
            hold_db_ids=hold_db_ids,
            at_count=at_count,
            release=release,
            entered=entered,
        )

        async def owner_a_holder() -> None:
            session = make_session()
            hold_db_ids.add(id(session))
            repo = _CommittingRepository(session)
            async with asyncio.timeout(15):
                await repo.create(
                    user_id=user_a,
                    name="A-list",
                    description=None,
                    max_lists=1,
                )
            await session.close()

        async def owner_b_create() -> None:
            async with asyncio.timeout(15):
                await at_count.wait()
            session = make_session()
            repo = _CommittingRepository(session)
            async with asyncio.timeout(10):
                await repo.create(
                    user_id=user_b,
                    name="B-list",
                    description=None,
                    max_lists=1,
                )
            owner_b_finished.set()
            await session.close()

        async def release_when_b_done() -> None:
            async with asyncio.timeout(15):
                await owner_b_finished.wait()
            release.set()

        async with asyncio.timeout(25):
            await asyncio.gather(
                owner_a_holder(),
                owner_b_create(),
                release_when_b_done(),
            )

        verify = make_session()
        repo = _CommittingRepository(verify)
        assert await repo.count_lists(user_id=user_a) == 1
        assert await repo.count_lists(user_id=user_b) == 1
        await verify.close()

    run_async(_run())


def test_create_unlimited_skips_quota_lock_path(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _seed_user(db)
        repo = _CommittingRepository(db)
        for index in range(3):
            await repo.create(
                user_id=user_id,
                name=f"List {index}",
                description=None,
                max_lists=0,
            )
        assert await repo.count_lists(user_id=user_id) == 3

    run_async(_run())


def test_create_missing_owner_raises_not_found(make_session, run_async) -> None:
    async def _run() -> None:
        session = make_session()
        repo = _CommittingRepository(session)
        missing = uuid.uuid4()
        with pytest.raises(NotFoundError, match="User not found"):
            await repo.create(
                user_id=missing,
                name="Orphan",
                description=None,
                max_lists=1,
            )
        await session.close()

    run_async(_run())


def test_quota_rollback_releases_owner_lock(
    make_session,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        setup = make_session()
        user_id = await _seed_user(setup)
        await _CommittingRepository(setup).create(
            user_id=user_id,
            name="Full",
            description=None,
            max_lists=1,
        )
        await setup.close()

        quota_rejected = asyncio.Event()
        waiter_acquired_lock = asyncio.Event()
        waiter_done = asyncio.Event()
        waiter_db_id: list[int] = []

        original = WatchlistRepository.count_lists

        async def waiter_count(self: WatchlistRepository, *, user_id: uuid.UUID) -> int:
            if waiter_db_id and id(self.db) == waiter_db_id[0]:
                waiter_acquired_lock.set()
            return await original(self, user_id=user_id)

        monkeypatch.setattr(WatchlistRepository, "count_lists", waiter_count)

        reject_session = make_session()

        async def rejecter() -> None:
            repo = _CommittingRepository(reject_session)
            async with asyncio.timeout(15):
                with pytest.raises(UnprocessableEntityError):
                    await repo.create(
                        user_id=user_id,
                        name="Overflow",
                        description=None,
                        max_lists=1,
                    )
            quota_rejected.set()
            async with asyncio.timeout(15):
                await waiter_acquired_lock.wait()
            async with asyncio.timeout(15):
                await waiter_done.wait()
            await reject_session.close()

        async def waiter() -> None:
            async with asyncio.timeout(15):
                await quota_rejected.wait()
            session = make_session()
            waiter_db_id.append(id(session))
            repo = _CommittingRepository(session)
            async with asyncio.timeout(15):
                with pytest.raises(UnprocessableEntityError):
                    await repo.create(
                        user_id=user_id,
                        name="Also overflow",
                        description=None,
                        max_lists=1,
                    )
            waiter_done.set()
            await session.close()

        async with asyncio.timeout(30):
            await asyncio.gather(rejecter(), waiter())

    run_async(_run())


def test_integrity_error_rollback_releases_owner_lock(
    make_session,
    run_async,
) -> None:
    async def _run() -> None:
        setup = make_session()
        user_id = await _seed_user(setup)
        await setup.close()

        barrier = asyncio.Barrier(2)
        loser_ready = asyncio.Event()
        follow_up_done = asyncio.Event()
        open_loser_sessions: list[object] = []

        async def race_same_name() -> str:
            session = make_session()
            repo = _CommittingRepository(session)
            await barrier.wait()
            try:
                async with asyncio.timeout(15):
                    await repo.create(
                        user_id=user_id,
                        name="Race",
                        description=None,
                        max_lists=2,
                    )
                await session.close()
                return "ok"
            except ConflictError:
                open_loser_sessions.append(session)
                loser_ready.set()
                async with asyncio.timeout(15):
                    await follow_up_done.wait()
                await session.close()
                return "conflict"

        async def follow_up_create() -> None:
            async with asyncio.timeout(15):
                await loser_ready.wait()
            assert open_loser_sessions, "loser session must stay open for follow-up"
            session = make_session()
            repo = _CommittingRepository(session)
            async with asyncio.timeout(15):
                await repo.create(
                    user_id=user_id,
                    name="Follow-up",
                    description=None,
                    max_lists=2,
                )
            await session.close()
            follow_up_done.set()

        async with asyncio.timeout(40):
            statuses = await asyncio.gather(
                race_same_name(),
                race_same_name(),
                follow_up_create(),
            )

        assert set(statuses[:2]) == {"ok", "conflict"}

        verify = make_session()
        assert await _CommittingRepository(verify).count_lists(user_id=user_id) == 2
        await verify.close()

    run_async(_run())


def test_item_limit_rejects_only_a_new_target(db, run_async, monkeypatch) -> None:
    from miramedia.config import MiraMediaConfig

    async def body() -> None:
        user_id = await _seed_user(db)
        service = await _service(db)
        watchlist_id = await _create_list(db, user_id=user_id)
        first, _ = await _insert_unique_movie_file(db)
        second, _ = await _insert_unique_movie_file(db)
        monkeypatch.setattr(MiraMediaConfig().watchlists, "max_items_per_list", 1)

        async def add(movie_id: uuid.UUID) -> bool:
            _item, created = await service.add_item(
                user_id=user_id,
                watchlist_id=watchlist_id,
                data=WatchlistItemCreate(media_kind="movie", media_id=movie_id),
            )
            return created

        first_id, second_id = first.id, second.id
        assert await add(first_id) is True
        assert await add(first_id) is False
        with pytest.raises(UnprocessableEntityError, match="Maximum of 1 items"):
            await add(second_id)

    run_async(body())
