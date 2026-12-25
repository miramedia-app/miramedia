"""Upcoming library list: window bounds, merge, and pages of complete days."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

from miramedia.config import MiraMediaConfig, configured_timezone
from miramedia.naming import format_episode_label
from miramedia.upcoming.repository import UpcomingRepository
from miramedia.upcoming.schemas import (
    DEFAULT_FUTURE_DAYS,
    DEFAULT_PAST_DAYS,
    MAX_WINDOW_DAYS,
    UPCOMING_HARD_CAP,
    UpcomingItem,
    UpcomingResponse,
    UpcomingWindow,
)


def local_today(now: datetime | None = None) -> date:
    """Server-local calendar date (matches auto-download air/release compares).

    An explicitly passed aware datetime is honored in its own timezone; the
    no-argument form uses the server's local zone.
    """
    target = now if now is not None else datetime.now(configured_timezone())
    return target.date()


def upcoming_window(
    today: date | None = None,
    *,
    past_days: int = DEFAULT_PAST_DAYS,
    future_days: int = DEFAULT_FUTURE_DAYS,
) -> UpcomingWindow:
    day = today if today is not None else local_today()
    return UpcomingWindow(
        start=day - timedelta(days=past_days),
        end=day + timedelta(days=future_days),
        today=day,
    )


def explicit_window(start: date | None, end: date | None) -> UpcomingWindow:
    """Caller-chosen window, clamped to MAX_WINDOW_DAYS.

    Either bound may be omitted: the missing side falls back to the default
    offset from today, so `?start=` alone still yields a sane range.
    """
    day = local_today()
    resolved_start = (
        start if start is not None else day - timedelta(days=DEFAULT_PAST_DAYS)
    )
    resolved_end = end if end is not None else day + timedelta(days=DEFAULT_FUTURE_DAYS)
    if resolved_end < resolved_start:
        msg = "end must not be earlier than start"
        raise ValueError(msg)
    if (resolved_end - resolved_start).days > MAX_WINDOW_DAYS:
        resolved_end = resolved_start + timedelta(days=MAX_WINDOW_DAYS)
    return UpcomingWindow(start=resolved_start, end=resolved_end, today=day)


class UpcomingService:
    def __init__(self, repository: UpcomingRepository) -> None:
        self.repository = repository

    async def fetch_upcoming_items(
        self, window: UpcomingWindow, *, limit: int = UPCOMING_HARD_CAP
    ) -> tuple[list[UpcomingItem], date | None]:
        """The items of complete days, about ``limit``, and the first day left out.

        Two set-based queries (episodes and movies), merged in process.
        """
        # One extra row shows if a source has more.
        episode_rows = await self.repository.fetch_episode_rows(window, limit=limit + 1)
        movie_rows = await self.repository.fetch_movie_rows(window, limit=limit + 1)
        items = self._items(episode_rows, movie_rows)

        # The first day that can be incomplete.
        cutoffs: list[date] = []
        if len(episode_rows) > limit:
            cutoffs.append(episode_rows[-1][2])  # air_date
        if len(movie_rows) > limit:
            cutoffs.append(movie_rows[-1][2])  # release_date
        if len(items) > limit:
            cutoffs.append(items[limit].date)
        if not cutoffs:
            return items, None

        cutoff = min(cutoffs)
        complete = [item for item in items if item.date < cutoff]
        if complete:
            return complete, cutoff
        # The first day alone is above the limit: return this day in full.
        day = replace(window, start=cutoff, end=cutoff)
        items = self._items(
            await self.repository.fetch_episode_rows(day, limit=None),
            await self.repository.fetch_movie_rows(day, limit=None),
        )
        following = cutoff + timedelta(days=1)
        return items, following if following <= window.end else None

    @staticmethod
    def _items(
        episode_rows: Sequence[Any], movie_rows: Sequence[Any]
    ) -> list[UpcomingItem]:
        """One list in the order of date and title."""
        items: list[UpcomingItem] = []
        for (
            episode_id,
            episode_title,
            air_date,
            air_time,
            episode_number,
            downloaded,
            season_number,
            show_id,
            show_name,
        ) in episode_rows:
            if air_date is None:
                continue
            items.append(
                UpcomingItem(
                    media_type="episode",
                    id=episode_id,
                    title=format_episode_label(
                        show_name, season_number, episode_number, episode_title or ""
                    ),
                    date=air_date,
                    air_time=air_time,
                    poster_id=show_id,
                    show_id=show_id,
                    show_name=show_name,
                    season_number=season_number,
                    episode_number=episode_number,
                    downloaded=bool(downloaded),
                )
            )

        for movie_id, name, release_date, downloaded in movie_rows:
            if release_date is None:
                continue
            items.append(
                UpcomingItem(
                    media_type="movie",
                    id=movie_id,
                    title=name,
                    date=release_date,
                    poster_id=movie_id,
                    downloaded=bool(downloaded),
                )
            )

        return sorted(items, key=lambda item: (item.date, item.title.casefold()))

    async def get_upcoming(
        self, start: date | None = None, end: date | None = None
    ) -> UpcomingResponse:
        if start or end:
            window = explicit_window(start, end)
        else:
            native = MiraMediaConfig().watchlists.native
            window = upcoming_window(
                past_days=native.upcoming_default_past_days,
                future_days=native.upcoming_default_future_days,
            )
        items, next_start = await self.fetch_upcoming_items(window)
        return UpcomingResponse(
            items=items,
            window_start=window.start,
            window_end=window.end,
            next_start=next_start,
        )
