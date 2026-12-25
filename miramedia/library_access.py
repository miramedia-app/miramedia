"""The optional library limit of a user.

An administrator can limit a user to some libraries. The limit belongs to the
database session of the request: SQLAlchemy then leaves out the other titles in each
ORM read, also in a join, a count, or a read by ID. A new route thus needs no own
check. SQL text is outside this rule, so it must use ``limited_show_libraries``.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import ColumnElement, Select, event, or_, select, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from miramedia.auth.db import User
from miramedia.movies.models import Movie, MovieFile
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.torrents.models import Torrent
from miramedia.watchlists.models import WatchlistItem

_KEY = "library_access"


@dataclass(frozen=True, slots=True)
class LibraryAccess:
    """The libraries that a user can see. ``None`` means each library."""

    movies: tuple[str, ...] | None
    shows: tuple[str, ...] | None


def library_access(user: User) -> LibraryAccess | None:
    """Return the limit of a user, or ``None`` for a user without a limit."""
    if user.is_superuser or (
        user.movie_libraries is None and user.show_libraries is None
    ):
        return None
    return LibraryAccess(
        movies=None if user.movie_libraries is None else tuple(user.movie_libraries),
        shows=None if user.show_libraries is None else tuple(user.show_libraries),
    )


def limit_session(db: AsyncSession, user: User) -> None:
    """Hide the titles that this user must not see from the reads of ``db``."""
    access = library_access(user)
    if access is None:
        db.info.pop(_KEY, None)
    else:
        db.info[_KEY] = access


def is_limited(db: AsyncSession) -> bool:
    return _KEY in db.info


def limited_show_libraries(db: AsyncSession) -> list[str] | None:
    """The show libraries for SQL text. ``None`` means no limit."""
    access: LibraryAccess | None = db.info.get(_KEY)
    return None if access is None or access.shows is None else list(access.shows)


def _criteria(access: LibraryAccess) -> dict[type, ColumnElement[bool]]:
    # Core tables: a rule on an entity must not start the rules again.
    movie, movie_file = Movie.__table__.c, MovieFile.__table__.c
    show, season = Show.__table__.c, Season.__table__.c
    episode, episode_file = Episode.__table__.c, EpisodeFile.__table__.c
    movies: Select = select(movie.id)
    shows: Select = select(show.id)
    if access.movies is not None:
        movies = movies.where(movie.library.in_(access.movies))
    if access.shows is not None:
        shows = shows.where(show.library.in_(access.shows))
    seasons = select(season.id).where(season.show_id.in_(shows))
    episodes = select(episode.id).where(episode.season_id.in_(seasons))
    return {
        Movie: Movie.id.in_(movies),
        MovieFile: MovieFile.movie_id.in_(movies),
        Show: Show.id.in_(shows),
        Season: Season.show_id.in_(shows),
        Episode: Episode.season_id.in_(seasons),
        EpisodeFile: EpisodeFile.episode_id.in_(episodes),
        Torrent: Torrent.id.in_(
            union(
                select(movie_file.torrent_id).where(movie_file.movie_id.in_(movies)),
                select(episode_file.torrent_id).where(
                    episode_file.episode_id.in_(episodes)
                ),
            )
        ),
        WatchlistItem: or_(
            WatchlistItem.movie_id.in_(movies),
            WatchlistItem.show_id.in_(shows),
            WatchlistItem.episode_id.in_(episodes),
        ),
    }


@event.listens_for(Session, "do_orm_execute")
def _apply_library_access(state: ORMExecuteState) -> None:
    access: LibraryAccess | None = state.session.info.get(_KEY)
    if access is None or not state.is_select or state.is_column_load:
        return
    state.statement = state.statement.options(
        *(
            with_loader_criteria(entity, rule, include_aliases=True)
            for entity, rule in _criteria(access).items()
        )
    )
