from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import inspect, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.auth.db import User
from miramedia.database import release_session_before_external_io
from miramedia.file_status import ImportOutcome
from miramedia.media_state import refresh_media_state
from miramedia.movies.models import Movie, MovieFile
from miramedia.playback.models import MediaWatchState, PlaybackProgress
from miramedia.prune.eligibility import PruneCandidate, UserWatch
from miramedia.prune.models import PruneRun
from miramedia.prune.recycle import RecycleEntry
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.watchlists.models import WatchlistItem

if TYPE_CHECKING:
    from miramedia.config import MiraMediaConfig


def _stat_imported_paths(
    file_ids: tuple[UUID, ...], paths: dict[UUID, Path | None], root: Path
) -> tuple[int, int] | None:
    """Return logical and conservatively reclaimable bytes for safe paths."""
    try:
        resolved_root = root.resolve(strict=True)
        # Rows can share one path, and one path is one link.
        stats_by_path: dict[Path, os.stat_result] = {}
        for file_id in file_ids:
            path = paths.get(file_id)
            if path is None:
                return None
            resolved = path.resolve(strict=True)
            resolved.relative_to(resolved_root)
            if not resolved.is_file():
                return None
            stats_by_path[resolved] = resolved.stat()
    except (OSError, RuntimeError, ValueError):
        return None
    else:
        stats = stats_by_path.values()
        # Count bytes only when removing these paths removes the final link.
        links_by_inode: dict[tuple[int, int], tuple[int, int, int]] = {}
        for stat in stats:
            inode = (stat.st_dev, stat.st_ino)
            count, size, link_count = links_by_inode.get(
                inode, (0, stat.st_size, stat.st_nlink)
            )
            links_by_inode[inode] = (count + 1, size, link_count)
        reclaimable = sum(
            size
            for count, size, link_count in links_by_inode.values()
            if count >= link_count
        )
        return (sum(stat.st_size for stat in stats), reclaimable) if file_ids else None


def _size_path_job_candidates(
    path_jobs: list[tuple[PruneCandidate, dict[UUID, Path | None]]],
) -> list[PruneCandidate]:
    sized: list[PruneCandidate] = []
    for candidate, paths in path_jobs:
        sizes = _stat_imported_paths(
            candidate.file_ids, paths, Path(candidate.volume_path)
        )
        logical_bytes, reclaimable_bytes = sizes or (0, 0)
        sized.append(
            replace(
                candidate,
                size_bytes=logical_bytes,
                reclaimable_bytes=reclaimable_bytes,
            )
        )
    return sized


class PruneRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_runs(self, limit: int) -> list[PruneRun]:
        return list(
            (
                await self.db.execute(
                    select(PruneRun).order_by(PruneRun.started_at.desc()).limit(limit)
                )
            ).scalars()
        )

    async def restore_file_rows(
        self, entry: RecycleEntry
    ) -> list[MovieFile | EpisodeFile]:
        """New file rows for a recycle bin entry, without the rows that still exist.

        The import time is now, so the grace period starts again.
        """
        model = MovieFile if entry.kind == "movie" else EpisodeFile
        owner = "movie_id" if entry.kind == "movie" else "episode_id"
        rows: list[MovieFile | EpisodeFile] = []
        for stored in entry.rows:
            values = {
                column.key: TypeAdapter(column.type.python_type).validate_python(
                    stored[column.key]
                )
                for column in model.__table__.columns
                if stored.get(column.key) is not None and column.key != "torrent_id"
            }
            values |= {owner: entry.media_id, "imported_at": datetime.now(UTC)}
            if await self.db.get(model, values["id"]) is None:
                rows.append(model(**values))
        return rows

    async def set_skipped(self, entry: RecycleEntry, *, skipped: bool) -> None:
        if entry.kind == "movie":
            await self.db.execute(
                update(Movie).where(Movie.id == entry.media_id).values(skipped=skipped)
            )
            await refresh_media_state(self.db, movie_id=entry.media_id)
            return
        await self.db.execute(
            update(Episode).where(Episode.id == entry.media_id).values(skipped=skipped)
        )
        show_id = await self.db.scalar(
            select(Season.show_id)
            .join(Episode, Episode.season_id == Season.id)
            .where(Episode.id == entry.media_id)
        )
        await refresh_media_state(self.db, show_id=show_id)

    async def load_candidates(
        self,
        *,
        include_movies: bool,
        include_episodes: bool,
        config: MiraMediaConfig | None = None,
        media_id: UUID | None = None,
    ) -> list[PruneCandidate]:
        """Load imported-title facts, release the transaction, then stat files."""
        # A person whose account is off cannot watch, so they cannot stop a rule.
        users = await self.db.execute(select(User.id).where(User.is_active.is_(True)))
        user_ids = list(users.scalars())
        now = datetime.now(UTC)
        watch_query = select(MediaWatchState)
        if media_id is not None:
            watch_query = watch_query.where(
                or_(
                    MediaWatchState.movie_id == media_id,
                    MediaWatchState.episode_id == media_id,
                )
            )
        watch_rows = list((await self.db.execute(watch_query)).scalars())
        watch_by: dict[tuple[UUID, UUID], UserWatch] = {}
        for row in watch_rows:
            watched_media_id = row.movie_id or row.episode_id
            if watched_media_id:
                # An imported play can have an old date. The waiting time starts when
                # MiraMedia learns of the play, so nothing is deleted at once.
                watch_by[(row.user_id, watched_media_id)] = UserWatch(
                    row.watched,
                    row.watched_at and max(row.watched_at, row.updated_at),
                    row.play_count,
                )

        path_jobs: list[tuple[PruneCandidate, dict[UUID, Path | None]]] = []
        # Build path resolution inputs in memory while ORM rows are available.
        from miramedia.config import MiraMediaConfig
        from miramedia.torrents.integrity import IntegrityPathLayout

        layout = IntegrityPathLayout.from_config(config or MiraMediaConfig())
        if include_movies:
            rows = list(
                (
                    await self.db.execute(
                        select(Movie, MovieFile)
                        .join(MovieFile)
                        .where(
                            MovieFile.import_status == ImportOutcome.imported,
                            *([Movie.id == media_id] if media_id else []),
                        )
                    )
                ).all()
            )
            movies: dict[UUID, tuple[Movie, list[MovieFile]]] = {}
            for movie, file in rows:
                movies.setdefault(movie.id, (movie, []))[1].append(file)
            list_items = set(
                (
                    await self.db.execute(
                        select(WatchlistItem.movie_id).where(
                            WatchlistItem.movie_id.is_not(None),
                            *([WatchlistItem.movie_id == media_id] if media_id else []),
                        )
                    )
                ).scalars()
            )
            inflight = set(
                (
                    await self.db.execute(
                        select(MovieFile.movie_id).where(
                            MovieFile.torrent_id.is_not(None),
                            *([MovieFile.movie_id == media_id] if media_id else []),
                        )
                    )
                ).scalars()
            )
            playing = set(
                (
                    await self.db.execute(
                        select(MovieFile.movie_id)
                        .join(
                            PlaybackProgress,
                            PlaybackProgress.movie_file_id == MovieFile.id,
                        )
                        .where(
                            MovieFile.import_status == ImportOutcome.imported,
                            PlaybackProgress.completed.is_(False),
                            PlaybackProgress.updated_at >= now - timedelta(hours=6),
                            *([MovieFile.movie_id == media_id] if media_id else []),
                        )
                    )
                ).scalars()
            )
            from miramedia.movies.schemas import (
                Movie as MovieSchema,
            )
            from miramedia.movies.schemas import (
                MovieFile as MovieFileSchema,
            )
            from miramedia.movies.schemas import MovieId
            from miramedia.torrents.integrity import batch_resolve_movie_paths_async

            for movie, files in movies.values():
                await release_session_before_external_io(self.db)
                paths = await batch_resolve_movie_paths_async(
                    [MovieFileSchema.model_validate(f) for f in files],
                    {MovieId(movie.id): MovieSchema.model_validate(movie)},
                    layout,
                )
                file_ids = tuple(f.id for f in files)
                imported = min(
                    (f.imported_at for f in files if f.imported_at), default=None
                )
                watches = tuple(
                    watch_by.get((uid, movie.id), UserWatch(False, None, 0))
                    for uid in user_ids
                )
                candidate = PruneCandidate(
                    "movie",
                    movie.id,
                    None,
                    movie.name,
                    movie.library,
                    str(layout._library_parent(movie.library, for_show=False)),
                    0,
                    imported,
                    movie.release_date,
                    file_ids,
                    movie.prune_exempt,
                    movie.id in inflight,
                    movie.id in list_items,
                    False,
                    movie.id in playing,
                    watches,
                )
                path_jobs.append((candidate, paths))
        # Episode candidates are intentionally assembled from imported files. Show-level watchlist entries are included.
        if include_episodes:
            rows = list(
                (
                    await self.db.execute(
                        select(Episode, Season, Show, EpisodeFile)
                        .join(Season, Episode.season_id == Season.id)
                        .join(Show, Season.show_id == Show.id)
                        .join(EpisodeFile, EpisodeFile.episode_id == Episode.id)
                        .where(
                            EpisodeFile.import_status == ImportOutcome.imported,
                            *([Episode.id == media_id] if media_id else []),
                        )
                    )
                ).all()
            )
            grouped: dict[UUID, tuple[Episode, Season, Show, list[EpisodeFile]]] = {}
            for episode, season, show, file in rows:
                grouped.setdefault(episode.id, (episode, season, show, []))[3].append(
                    file
                )
            watched_episodes = set(
                (
                    await self.db.execute(
                        select(WatchlistItem.episode_id).where(
                            WatchlistItem.episode_id.is_not(None),
                            *(
                                [WatchlistItem.episode_id == media_id]
                                if media_id
                                else []
                            ),
                        )
                    )
                ).scalars()
            )
            watched_shows = set(
                (
                    await self.db.execute(
                        select(WatchlistItem.show_id).where(
                            WatchlistItem.show_id.is_not(None),
                            *(
                                [
                                    WatchlistItem.show_id.in_(
                                        {show.id for _, _, show, _ in grouped.values()}
                                    )
                                ]
                                if media_id is not None
                                else []
                            ),
                        )
                    )
                ).scalars()
            )
            playing_episodes = set(
                (
                    await self.db.execute(
                        select(EpisodeFile.episode_id)
                        .join(
                            PlaybackProgress,
                            PlaybackProgress.episode_file_id == EpisodeFile.id,
                        )
                        .where(
                            EpisodeFile.import_status == ImportOutcome.imported,
                            PlaybackProgress.completed.is_(False),
                            PlaybackProgress.updated_at >= now - timedelta(hours=6),
                            *([EpisodeFile.episode_id == media_id] if media_id else []),
                        )
                    )
                ).scalars()
            )
            inflight_episodes = set(
                (
                    await self.db.execute(
                        select(EpisodeFile.episode_id).where(
                            EpisodeFile.torrent_id.is_not(None),
                            *([EpisodeFile.episode_id == media_id] if media_id else []),
                        )
                    )
                ).scalars()
            )
            show_ids = {show.id for _, _, show, _ in grouped.values()}
            latest: dict[UUID, tuple[int, int]] = {}
            if show_ids:
                latest_rows = (
                    await self.db.execute(
                        select(Show.id, Season.number, Episode.number)
                        .join(Season, Episode.season_id == Season.id)
                        .join(Show, Season.show_id == Show.id)
                        .join(EpisodeFile, EpisodeFile.episode_id == Episode.id)
                        .where(
                            EpisodeFile.import_status == ImportOutcome.imported,
                            Show.id.in_(show_ids),
                        )
                    )
                ).all()
                for show_id, season_number, episode_number in latest_rows:
                    key = (season_number, episode_number)
                    latest[show_id] = max(latest.get(show_id, (-1, -1)), key)
            from miramedia.shows.schemas import (
                EpisodeFile as EpisodeFileSchema,
            )
            from miramedia.shows.schemas import (
                EpisodeId,
                EpisodeIntegrityContext,
                ShowId,
            )
            from miramedia.shows.schemas import (
                Show as ShowSchema,
            )
            from miramedia.torrents.integrity import batch_resolve_episode_paths_async

            # The paths need only the columns. ``Show.seasons`` is not loaded, and a
            # read of it here would fail.
            show_columns = inspect(Show).column_attrs
            show_schemas = {
                ShowId(show.id): ShowSchema.model_validate(
                    {column.key: getattr(show, column.key) for column in show_columns}
                )
                for _, _, show, _ in grouped.values()
            }
            for episode, season, show, files in grouped.values():
                # Resolver takes canonical episode/show maps and does not retain a DB session.
                ctx = EpisodeIntegrityContext(
                    episode.number, season.number, ShowId(show.id), show.name
                )
                await release_session_before_external_io(self.db)
                path_map = await batch_resolve_episode_paths_async(
                    [EpisodeFileSchema.model_validate(f) for f in files],
                    {EpisodeId(episode.id): ctx},
                    show_schemas,
                    layout,
                )
                file_ids = tuple(f.id for f in files)
                imported = min(
                    (f.imported_at for f in files if f.imported_at), default=None
                )
                watches = tuple(
                    watch_by.get((uid, episode.id), UserWatch(False, None, 0))
                    for uid in user_ids
                )
                volume = str(layout._library_parent(show.library, for_show=True))
                candidate = PruneCandidate(
                    "episode",
                    episode.id,
                    show.id,
                    f"{show.name} S{season.number:02}E{episode.number:02} {episode.title}",
                    show.library,
                    volume,
                    0,
                    imported,
                    episode.air_date,
                    file_ids,
                    show.prune_exempt,
                    episode.id in inflight_episodes,
                    episode.id in watched_episodes or show.id in watched_shows,
                    (season.number, episode.number) == latest[show.id],
                    episode.id in playing_episodes,
                    watches,
                )
                path_jobs.append((candidate, path_map))
        if not path_jobs:
            return []
        snapshot = [(candidate, dict(paths)) for candidate, paths in path_jobs]
        await release_session_before_external_io(self.db)
        return await asyncio.to_thread(_size_path_job_candidates, snapshot)
