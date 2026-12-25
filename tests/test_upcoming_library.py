"""Unit tests for upcoming library window, merge, and title formatting."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from datetime import time as dt_time
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from miramedia.upcoming.repository import UpcomingRepository
from miramedia.upcoming.schemas import (
    DEFAULT_FUTURE_DAYS,
    DEFAULT_PAST_DAYS,
    MAX_WINDOW_DAYS,
    UpcomingItem,
    UpcomingWindow,
)
from miramedia.upcoming.service import (
    UpcomingService,
    explicit_window,
    local_today,
    upcoming_window,
)
from tests.fakes import run_async


def test_upcoming_window_default_today_next30() -> None:
    today = date(2026, 8, 7)
    window = upcoming_window(today)
    assert window.today == today
    assert window.start == today
    assert window.end == date(2026, 9, 6)


def test_local_today_uses_server_local_calendar_not_utc_midnight() -> None:
    # 2026-08-07 01:00 UTC is still 2026-08-06 in US/Pacific.
    now = datetime(2026, 8, 7, 1, 0, tzinfo=UTC).astimezone(
        timezone(timedelta(hours=-7))
    )
    assert local_today(now) == date(2026, 8, 6)


def _episode_row(
    episode_id: object,
    *,
    air_date: date,
    title: str = "Ep",
    episode_number: int = 1,
    season_number: int = 1,
    show_id: object | None = None,
    show_name: str = "Show",
    air_time: object | None = None,
) -> tuple[object, ...]:
    return (
        episode_id,
        title,
        air_date,
        air_time,
        episode_number,
        False,
        season_number,
        show_id or uuid4(),
        show_name,
    )


def _movie_row(movie_id: object, *, release_date: date, name: str = "Film") -> tuple:
    return (movie_id, name, release_date, False)


class _FakeRepository:
    """The two queries of the repository on lists."""

    def __init__(self, episodes: list[tuple], movies: list[tuple]) -> None:
        self.episodes = sorted(episodes, key=lambda row: row[2])
        self.movies = sorted(movies, key=lambda row: row[2])

    async def fetch_episode_rows(self, window, *, limit):
        return [r for r in self.episodes if window.start <= r[2] <= window.end][:limit]

    async def fetch_movie_rows(self, window, *, limit):
        return [r for r in self.movies if window.start <= r[2] <= window.end][:limit]


_WINDOW = UpcomingWindow(
    start=date(2026, 8, 1), end=date(2026, 8, 31), today=date(2026, 8, 7)
)


def _page(episodes: list[tuple], movies: list[tuple], *, limit: int, start=None):
    service = UpcomingService(_FakeRepository(episodes, movies))
    window = _WINDOW if start is None else replace(_WINDOW, start=start)
    return run_async(service.fetch_upcoming_items(window, limit=limit))


def _day(number: int) -> date:
    return date(2026, 8, number)


def test_one_list_in_the_order_of_date_and_title() -> None:
    show_id = uuid4()
    movie_id = uuid4()
    items, next_start = _page(
        [
            _episode_row(
                uuid4(),
                air_date=_day(10),
                title="Pilot",
                show_id=show_id,
                show_name="Cool Show",
                air_time=dt_time(21, 0),
            )
        ],
        [
            _movie_row(uuid4(), release_date=_day(10), name="zeta"),
            _movie_row(movie_id, release_date=_day(9), name="Alpha Film"),
        ],
        limit=100,
    )

    assert next_start is None
    assert [item.title for item in items] == [
        "Alpha Film",
        "Cool Show - S01E01 - Pilot",
        "zeta",
    ]
    assert (items[0].poster_id, items[0].air_time) == (movie_id, None)
    assert (items[1].poster_id, items[1].show_id) == (show_id, show_id)
    assert items[1].air_time == dt_time(21, 0)


@pytest.mark.parametrize("limit", [1, 2, 3, 5, 7])
def test_the_pages_have_each_item_one_time_in_complete_days(limit: int) -> None:
    """Day 5 alone has more items than a page can have."""
    episodes = [
        _episode_row(uuid4(), air_date=_day(day), title=f"E{index}")
        for index, day in enumerate([1, 2, 2, 5, 5, 5, 5, 9, 31])
    ]
    movies = [
        _movie_row(uuid4(), release_date=_day(day), name=f"M{index}")
        for index, day in enumerate([2, 3, 5, 5, 5, 20, 31])
    ]

    seen: list[UpcomingItem] = []
    start = _WINDOW.start
    while start is not None:
        items, next_start = _page(episodes, movies, limit=limit, start=start)
        assert items
        if next_start is not None:
            assert all(item.date < next_start for item in items)
        seen += items
        start = next_start

    assert len(seen) == len(episodes) + len(movies)
    assert {item.id for item in seen} == {row[0] for row in (*episodes, *movies)}
    assert [item.date for item in seen] == sorted(item.date for item in seen)


def test_a_full_page_that_ends_the_window_has_no_next_page() -> None:
    items, next_start = _page(
        [_episode_row(uuid4(), air_date=_day(day)) for day in (1, 2)], [], limit=2
    )
    assert next_start is None
    assert len(items) == 2


def test_episode_query_binds_window_and_orders() -> None:
    window = UpcomingWindow(
        start=date(2026, 8, 1), end=date(2026, 9, 1), today=date(2026, 8, 7)
    )
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    repo = UpcomingRepository(db)

    asyncio.run(repo.fetch_episode_rows(window, limit=7))

    stmt = db.execute.await_args_list[0].args[0]
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "episode.air_date >=" in sql
    assert "episode.air_date <=" in sql
    assert sql.count("skipped IS false") == 3
    assert "ORDER BY episode.air_date ASC" in sql
    assert "show.name ASC" in sql
    assert " LIMIT " in sql


def test_movie_query_binds_window_and_orders() -> None:
    window = UpcomingWindow(
        start=date(2026, 8, 1), end=date(2026, 9, 1), today=date(2026, 8, 7)
    )
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    repo = UpcomingRepository(db)

    asyncio.run(repo.fetch_movie_rows(window, limit=7))

    stmt = db.execute.await_args_list[0].args[0]
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "movie.release_date >=" in sql
    assert "movie.release_date <=" in sql
    assert "movie.skipped IS false" in sql
    assert "ORDER BY movie.release_date ASC" in sql
    assert "movie.name ASC" in sql
    assert " LIMIT " in sql


def test_explicit_window_honors_both_bounds() -> None:
    window = explicit_window(date(2026, 1, 1), date(2026, 1, 31))
    assert window.start == date(2026, 1, 1)
    assert window.end == date(2026, 1, 31)


def test_explicit_window_fills_missing_side_with_default_offset() -> None:
    today = local_today()
    start_only = explicit_window(today - timedelta(days=1), None)
    assert start_only.end == today + timedelta(days=DEFAULT_FUTURE_DAYS)
    end_only = explicit_window(None, today + timedelta(days=1))
    assert end_only.start == today - timedelta(days=DEFAULT_PAST_DAYS)


def test_explicit_window_clamps_span_to_max() -> None:
    start = date(2026, 1, 1)
    window = explicit_window(start, start + timedelta(days=MAX_WINDOW_DAYS + 500))
    assert window.end == start + timedelta(days=MAX_WINDOW_DAYS)


def test_explicit_window_rejects_inverted_range() -> None:
    with pytest.raises(ValueError, match="earlier than start"):
        explicit_window(date(2026, 2, 1), date(2026, 1, 1))
