"""SQL conditions for the titles that one user watched.

They give the same answer as ``PlaybackRepository.get_watched``: a state that
the user set by hand wins, then a stored watched state, then a finished play.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, or_

from miramedia.movies.models import Movie, MovieFile
from miramedia.playback.models import (
    MediaWatchState,
    PlaybackProgress,
    WatchStateSource,
)
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.upcoming.service import local_today


def _watched(
    user_id: UUID, state: ColumnElement[bool], finished: ColumnElement[bool]
) -> ColumnElement[bool]:
    def stored(*conditions: Any) -> ColumnElement[bool]:  # noqa: ANN401
        return exists().where(MediaWatchState.user_id == user_id, state, *conditions)

    by_hand_not = stored(
        MediaWatchState.source == WatchStateSource.manual,
        MediaWatchState.watched.is_(False),
    )
    return or_(stored(MediaWatchState.watched.is_(True)), and_(finished, ~by_hand_not))


def movie_watched(user_id: UUID, watched: bool) -> ColumnElement[bool]:
    condition = _watched(
        user_id,
        MediaWatchState.movie_id == Movie.id,
        exists().where(
            PlaybackProgress.user_id == user_id,
            PlaybackProgress.completed.is_(True),
            PlaybackProgress.movie_file_id == MovieFile.id,
            MovieFile.movie_id == Movie.id,
        ),
    )
    return condition if watched else ~condition


def show_watched(user_id: UUID, watched: bool) -> ColumnElement[bool]:
    """A show is watched when each regular episode that aired is watched.

    Specials and skipped episodes do not count, as in Watch Next. A show without
    an aired episode is not watched.
    """
    aired = and_(
        Season.show_id == Show.id,
        Season.number > 0,
        Season.skipped.is_(False),
        Episode.season_id == Season.id,
        Episode.skipped.is_(False),
        or_(Episode.air_date.is_(None), Episode.air_date <= local_today()),
    )
    episode_watched = _watched(
        user_id,
        MediaWatchState.episode_id == Episode.id,
        exists().where(
            PlaybackProgress.user_id == user_id,
            PlaybackProgress.completed.is_(True),
            PlaybackProgress.episode_file_id == EpisodeFile.id,
            EpisodeFile.episode_id == Episode.id,
        ),
    )
    condition = and_(exists().where(aired), ~exists().where(aired, ~episode_watched))
    return condition if watched else ~condition
