"""Files that a better file of the same title replaced.

A quality upgrade keeps the old file. This module lists these copies and deletes
them when a superuser selects them, or after ``prune.replaced_after_days``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.background_services import bg_movie_service, bg_show_service
from miramedia.config import MiraMediaConfig
from miramedia.database import release_session_before_external_io
from miramedia.disk_answer import require_disk_answer
from miramedia.disk_scan_cache import invalidate_disk_scan_cache
from miramedia.file_status import ImportOutcome
from miramedia.imports.files import files_matching_stem
from miramedia.media_mutation_lock import media_mutation_lock
from miramedia.movies.models import Movie, MovieFile
from miramedia.movies.schemas import Movie as MovieSchema
from miramedia.movies.schemas import MovieFile as MovieFileSchema
from miramedia.movies.schemas import MovieId
from miramedia.movies.service import MovieService
from miramedia.owned_tasks import wait_owned
from miramedia.playback.models import PlaybackProgress
from miramedia.prune.backends.native import file_remover
from miramedia.prune.service import _sessionmaker
from miramedia.quality_upgrades import UPGRADE_VARIANTS, UpgradeRule
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.shows.schemas import EpisodeFile as EpisodeFileSchema
from miramedia.shows.schemas import EpisodeId, EpisodeIntegrityContext, ShowId
from miramedia.shows.schemas import Show as ShowSchema
from miramedia.torrents.integrity import (
    IntegrityPathLayout,
    batch_resolve_episode_paths_async,
    batch_resolve_movie_paths_async,
)
from miramedia.torrents.quality_naming import NameParts, file_suffix
from miramedia.torrents.schemas import Quality

log = logging.getLogger(__name__)

type FileRow = MovieFile | EpisodeFile


@dataclass(frozen=True, slots=True)
class ReplacedFile:
    kind: Literal["movie", "episode"]
    media_id: UUID
    file_id: UUID
    title: str
    # Quality, codec, and variant, for example "1080p [h265]".
    file: str
    kept: str
    size_bytes: int
    # The later of the two imports. The waiting time starts here.
    replaced_at: datetime
    kept_path: Path
    library_root: Path


@dataclass(frozen=True, slots=True)
class _Title:
    kind: Literal["movie", "episode"]
    media_id: UUID
    title: str
    library_root: Path
    files: list[FileRow]


class ReplacedFileError(RuntimeError):
    """The file is not a replaced copy any more."""


def _rule(config: MiraMediaConfig) -> UpgradeRule:
    return UpgradeRule(
        cutoff=Quality.uhd, codec_hdr=config.misc.quality_upgrades_codec_hdr
    )


def _replaced_in(
    title: _Title,
    paths: dict[UUID, Path | None],
    rule: UpgradeRule,
    unfinished: Collection[UUID],
) -> list[ReplacedFile]:
    """Compare the files of one title. Runs in a worker thread, because it reads sizes."""
    graded = []
    for file in title.files:
        grade = rule.best([file])
        path = paths.get(file.id)
        # Another variant, for example a different cut, replaces nothing.
        if grade is None or path is None or file.variant not in UPGRADE_VARIANTS:
            continue
        try:
            graded.append((grade, file, path, path.stat().st_size))
        except OSError:
            continue
    if len(graded) < 2:
        return []
    best_grade, best, best_path, _size = max(graded, key=lambda item: item[0])
    return [
        ReplacedFile(
            kind=title.kind,
            media_id=title.media_id,
            file_id=file.id,
            title=title.title,
            file=file_suffix(file.quality, NameParts.from_row(file)),
            kept=file_suffix(best.quality, NameParts.from_row(best)),
            size_bytes=size,
            replaced_at=max(best.imported_at, file.imported_at),
            kept_path=best_path,
            library_root=title.library_root,
        )
        for grade, file, path, size in graded
        if grade < best_grade
        and path != best_path
        and file.torrent_id is None
        and best.torrent_id is None
        and file.imported_at
        and best.imported_at
        and file.id not in unfinished
    ]


async def _load_movies(
    db: AsyncSession, layout: IntegrityPathLayout, media_id: UUID | None
) -> tuple[list[_Title], dict[UUID, Path | None]]:
    several = (
        select(MovieFile.movie_id)
        .where(MovieFile.import_status == ImportOutcome.imported)
        .group_by(MovieFile.movie_id)
        .having(func.count() > 1)
    )
    rows = await db.execute(
        select(Movie, MovieFile)
        .join(MovieFile)
        .where(
            Movie.id.in_(several),
            Movie.prune_exempt.is_(False),
            MovieFile.import_status == ImportOutcome.imported,
            *([Movie.id == media_id] if media_id else []),
        )
    )
    titles: dict[UUID, _Title] = {}
    movies: dict[MovieId, MovieSchema] = {}
    for movie, file in rows.all():
        if movie.id not in titles:
            root = layout._library_parent(movie.library, for_show=False)
            titles[movie.id] = _Title(
                "movie", movie.id, f"{movie.name} ({movie.year})", root, []
            )
            movies[MovieId(movie.id)] = MovieSchema.model_validate(movie)
        titles[movie.id].files.append(file)
    files = [
        MovieFileSchema.model_validate(file)
        for title in titles.values()
        for file in title.files
    ]
    await release_session_before_external_io(db)
    paths = await batch_resolve_movie_paths_async(files, movies, layout)
    return list(titles.values()), dict(paths)


async def _load_episodes(
    db: AsyncSession, layout: IntegrityPathLayout, media_id: UUID | None
) -> tuple[list[_Title], dict[UUID, Path | None]]:
    several = (
        select(EpisodeFile.episode_id)
        .where(EpisodeFile.import_status == ImportOutcome.imported)
        .group_by(EpisodeFile.episode_id)
        .having(func.count() > 1)
    )
    rows = await db.execute(
        select(Episode, Season, Show, EpisodeFile)
        .join(Season, Episode.season_id == Season.id)
        .join(Show, Season.show_id == Show.id)
        .join(EpisodeFile, EpisodeFile.episode_id == Episode.id)
        .where(
            Episode.id.in_(several),
            Show.prune_exempt.is_(False),
            EpisodeFile.import_status == ImportOutcome.imported,
            *([Episode.id == media_id] if media_id else []),
        )
    )
    titles: dict[UUID, _Title] = {}
    contexts: dict[EpisodeId, EpisodeIntegrityContext] = {}
    shows: dict[ShowId, ShowSchema] = {}
    for episode, season, show, file in rows.all():
        if episode.id not in titles:
            titles[episode.id] = _Title(
                "episode",
                episode.id,
                f"{show.name} S{season.number:02}E{episode.number:02}",
                layout._library_parent(show.library, for_show=True),
                [],
            )
            contexts[EpisodeId(episode.id)] = EpisodeIntegrityContext(
                episode.number, season.number, ShowId(show.id), show.name
            )
            if show.id not in shows:
                shows[ShowId(show.id)] = ShowSchema.model_validate(show)
        titles[episode.id].files.append(file)
    files = [
        EpisodeFileSchema.model_validate(file)
        for title in titles.values()
        for file in title.files
    ]
    await release_session_before_external_io(db)
    paths = await batch_resolve_episode_paths_async(files, contexts, shows, layout)
    return list(titles.values()), dict(paths)


async def find_replaced(
    db: AsyncSession,
    config: MiraMediaConfig,
    *,
    kind: str | None = None,
    media_id: UUID | None = None,
) -> list[ReplacedFile]:
    """List the replaced files, largest first. Reads the database and the disk."""
    layout = IntegrityPathLayout.from_config(config)
    # A file that somebody did not finish keeps its resume position.
    unfinished = set(
        await db.scalars(
            select(
                func.coalesce(
                    PlaybackProgress.movie_file_id, PlaybackProgress.episode_file_id
                )
            ).where(PlaybackProgress.completed.is_(False))
        )
    )
    titles: list[_Title] = []
    paths: dict[UUID, Path | None] = {}
    for name, load in (("movie", _load_movies), ("episode", _load_episodes)):
        if kind in (None, name):
            found, resolved = await load(db, layout, media_id)
            titles += found
            paths |= resolved
    rule = _rule(config)

    def compare() -> list[ReplacedFile]:
        return [
            file
            for title in titles
            for file in _replaced_in(title, paths, rule, unfinished)
        ]

    found_files = await asyncio.to_thread(compare)
    return sorted(found_files, key=lambda file: file.size_bytes, reverse=True)


async def list_replaced(config: MiraMediaConfig) -> list[ReplacedFile]:
    async with _sessionmaker()() as db:
        return await find_replaced(db, config)


async def _delete_one(file: ReplacedFile, config: MiraMediaConfig) -> int:
    """Delete one file when a fresh look still finds the better one. Return its size."""
    await require_disk_answer(file.library_root)
    service_context = bg_movie_service if file.kind == "movie" else bg_show_service
    async with service_context() as service:
        db = service.media_repository.db
        current = next(
            (
                item
                for item in await find_replaced(
                    db, config, kind=file.kind, media_id=file.media_id
                )
                if item.file_id == file.file_id
            ),
            None,
        )
        if current is None:
            msg = "the title changed after the selection"
            raise ReplacedFileError(msg)
        kept_path = current.kept_path
        async with file_remover(
            db,
            kind=current.kind,
            media_id=current.media_id,
            title=current.title,
            file_ids=(current.file_id,),
            library_root=current.library_root,
            recycle_days=config.prune.recycle_days,
            replaced=True,
        ) as remove:

            def remove_files(directory: Path, stems: Iterable[str]) -> None:
                stems = list(stems)
                if any(
                    path == kept_path
                    for stem in stems
                    for path in files_matching_stem(directory, stem, strict=True)
                ):
                    msg = "the file name also matches the better file"
                    raise ReplacedFileError(msg)
                remove(directory, stems)

            if isinstance(service, MovieService):
                movie = await service.get_movie_by_id(MovieId(current.media_id))
                await service.delete_movie_file(
                    movie, current.file_id, remove_files=remove_files
                )
            else:
                await service.delete_episode_file(
                    current.file_id, remove_files=remove_files
                )
        return current.size_bytes


async def delete_replaced(
    files: list[ReplacedFile], config: MiraMediaConfig
) -> tuple[int, int, dict[UUID, str]]:
    """Delete the files. Return the count, the bytes, and the cause of each failure."""
    deleted = freed = 0
    failed: dict[UUID, str] = {}
    for file in files:
        try:
            async with media_mutation_lock(file.kind, file.media_id) as acquired:
                if not acquired:
                    failed[file.file_id] = "another operation uses the title"
                    continue
                freed += await wait_owned(
                    asyncio.create_task(_delete_one(file, config))
                )
                deleted += 1
                invalidate_disk_scan_cache()
        except Exception as exc:
            log.exception("Could not delete the replaced file of %s", file.title)
            failed[file.file_id] = str(exc) or type(exc).__name__
    return deleted, freed, failed


async def delete_old_replaced() -> None:
    """Scheduled step: delete the copies that a better file replaced long ago."""
    config = MiraMediaConfig()
    days = config.prune.replaced_after_days
    if days <= 0:
        return
    limit = datetime.now(UTC) - timedelta(days=days)
    old = [file for file in await list_replaced(config) if file.replaced_at <= limit][
        : config.prune.max_deletes_per_run
    ]
    if not old:
        return
    deleted, freed, failed = await delete_replaced(old, config)
    log.info(
        "Deleted %d replaced file(s), %d bytes, %d failed", deleted, freed, len(failed)
    )
    if not (deleted and config.prune.notify):
        return
    async with bg_movie_service() as service:
        if service.notification_service:
            await release_session_before_external_io(service.movie_repository.db)
            await service.notification_service.send_notification_to_all_providers(
                title="Replaced files deleted",
                message=(
                    f"Deleted {deleted} file(s) that a better file replaced, "
                    f"{freed} bytes."
                ),
            )
