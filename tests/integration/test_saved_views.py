"""PostgreSQL: saved views are private, and the watched filter matches the state."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from miramedia.auth.db import User
from miramedia.exceptions import ConflictError, NotFoundError
from miramedia.movies.repository import MovieRepository
from miramedia.playback.filters import movie_watched, show_watched
from miramedia.playback.models import MediaWatchState, PlaybackProgress
from miramedia.saved_views import service as saved_views
from miramedia.saved_views.schemas import SavedViewCreate
from miramedia.saved_views.service import SavedViewService
from miramedia.shows.models import Episode, Season
from miramedia.shows.repository import ShowRepository
from tests.integration.builders import insert_movie_file, insert_show_episode_file

pytestmark = pytest.mark.integration


async def _user(db) -> uuid.UUID:
    user_id = uuid.uuid4()
    db.add(User(id=user_id, email=f"{user_id.hex}@example.test", hashed_password="x"))
    await db.commit()
    return user_id


def _view(name: str = "Westerns", query: str = "f=genre%3AWestern", **more):
    return SavedViewCreate(list_name="movies", name=name, query=query, **more)


def test_views_are_private_and_have_one_name_each(db, run_async, monkeypatch) -> None:
    async def _run() -> None:
        owner, other = await _user(db), await _user(db)
        mine, theirs = SavedViewService(db, owner), SavedViewService(db, other)
        view = await mine.save(_view())
        view_id = view.id
        with pytest.raises(ConflictError):
            await mine.save(_view("westerns", "s=year-asc"))
        replaced = await mine.save(_view("westerns", "s=year-asc", replace=True))
        assert (replaced.id, replaced.query) == (view_id, "s=year-asc")
        await db.commit()

        assert await theirs.list_views("movies") == []
        assert await mine.list_views("shows") == []
        for call in (theirs.rename(view_id, "Mine"), theirs.delete(view_id)):
            with pytest.raises(NotFoundError):
                await call

        await mine.save(_view("Comedies"))
        await db.commit()
        with pytest.raises(ConflictError):
            await mine.rename(view_id, "comedies")
        await db.rollback()
        monkeypatch.setattr(saved_views, "MAX_VIEWS_PER_LIST", 2)
        with pytest.raises(ConflictError, match="at most 2"):
            await mine.save(_view("Horror"))
        await mine.delete(view_id)
        await db.commit()
        assert [v.name for v in await mine.list_views("movies")] == ["Comedies"]

    run_async(_run())


@pytest.mark.parametrize("query", ["p=3", "s=a&s=b", "f=x&redirect=%2F"])
def test_a_view_has_only_list_parameters(query: str) -> None:
    with pytest.raises(ValidationError):
        _view(query=query)


@pytest.mark.parametrize(
    ("state", "finished", "expected"),
    [
        (None, False, False),
        (None, True, True),
        (("manual", False), True, False),
        (("manual", True), False, True),
        (("derived", True), False, True),
        (("derived", False), True, True),
    ],
)
def test_movie_filter_follows_the_watched_state(
    db, run_async, state, finished, expected
) -> None:
    async def _run() -> None:
        user_id, other = await _user(db), await _user(db)
        movie, file = await insert_movie_file(db)
        movie_id, file_id = movie.id, file.id
        if state:
            source, watched = state
            db.add(
                MediaWatchState(
                    user_id=user_id, movie_id=movie_id, source=source, watched=watched
                )
            )
        if finished:
            db.add(
                PlaybackProgress(
                    user_id=user_id,
                    movie_file_id=file_id,
                    position_ms=1,
                    duration_ms=1,
                    completed=True,
                )
            )
        await db.commit()

        async def _found(user: uuid.UUID, watched: bool) -> bool:
            rows, total = await MovieRepository(db).get_movies_paginated(
                limit=10_000, watched=movie_watched(user, watched)
            )
            assert total == len(rows)
            return movie_id in {row.id for row in rows}

        assert await _found(user_id, True) is expected
        assert await _found(user_id, False) is not expected
        assert await _found(other, False)

    run_async(_run())


def test_show_filter_needs_each_aired_regular_episode(db, run_async) -> None:
    async def _run() -> None:
        user_id = await _user(db)
        show, file = await insert_show_episode_file(db)
        show_id, episode_id = show.id, file.episode_id
        season_id = (await db.get(Episode, episode_id)).season_id

        async def _watched() -> bool:
            rows, _ = await ShowRepository(db).get_shows_paginated(
                limit=10_000, watched=show_watched(user_id, True)
            )
            return show_id in {row.id for row in rows}

        def _episode(number: int, **more) -> Episode:
            return Episode(
                id=uuid.uuid4(),
                season_id=more.pop("season_id", season_id),
                number=number,
                title="",
                **more,
            )

        assert not await _watched()
        db.add(
            MediaWatchState(
                user_id=user_id, episode_id=episode_id, source="manual", watched=True
            )
        )
        special = Season(id=uuid.uuid4(), show_id=show_id, number=0)
        db.add(special)
        await db.flush()
        today = date.today()  # noqa: DTZ011
        db.add_all(
            [
                _episode(91, skipped=True),
                _episode(92, air_date=today + timedelta(days=9)),
                _episode(93, season_id=special.id),
            ]
        )
        await db.commit()
        assert await _watched()
        db.add(_episode(94, air_date=today - timedelta(days=9)))
        await db.commit()
        assert not await _watched()

    run_async(_run())
