"""Torrent route application orchestration — manual download and manual map."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING

from miramedia.exceptions import ConflictError, MiraMediaError, NotFoundError
from miramedia.file_status import ImportOutcome
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.media_mutation_lock import import_media_files
from miramedia.movies.schemas import MovieFile, MovieId
from miramedia.shows.schemas import EpisodeFile, EpisodeId, ShowId
from miramedia.torrents.parsing import is_malware_release_title
from miramedia.torrents.paths import resolve_within
from miramedia.torrents.recovery import AcquisitionOutcomeUnknownError
from miramedia.torrents.schemas import (
    ManualMapRequest,
    ManualMapResult,
    ManualMapTargetType,
    MediaType,
    Quality,
    Torrent,
)

if TYPE_CHECKING:
    from miramedia.indexers.service import IndexerService
    from miramedia.movies.repository import MovieRepository
    from miramedia.movies.service import MovieService
    from miramedia.shows.repository import ShowRepository
    from miramedia.shows.service import ShowService
    from miramedia.torrents.schemas import ManualDownloadRequest, UnifiedDownloadRequest
    from miramedia.torrents.service import TorrentService

log = logging.getLogger(__name__)

_OPERATOR_SAFE_BULK_VALUE_ERROR_DETAILS = frozenset(
    {
        "torrent not linked to any media",
        "episode_id required for target_type=episode",
        "movie_id required for target_type=movie",
    }
)


def resolve_variant_quality(body) -> tuple[str, Quality | None]:  # noqa: ANN001
    """Extract ``(variant, quality_override)`` from a download/map body."""
    variant = getattr(body, "variant", "") or ""
    quality_override = getattr(body, "quality_override", None)
    return variant, quality_override


def safe_bulk_item_error_message(exc: Exception, *, fallback: str) -> str:
    """Map per-item bulk failures to fixed categories; logs keep the real cause."""
    if isinstance(exc, ValueError):
        message = str(exc)
        if message in _OPERATOR_SAFE_BULK_VALUE_ERROR_DETAILS:
            return message
        return fallback
    if isinstance(exc, NotFoundError):
        return "not found"
    if isinstance(exc, ConflictError):
        return "files in use; try again later"
    from miramedia.imports.files import DiskSpaceError

    if isinstance(exc, DiskSpaceError):
        return "insufficient disk space"
    return fallback


async def apply_library_override(
    *,
    media_type: MediaType,
    media_id: uuid.UUID,
    library: str,
    show_service: ShowService,
    movie_service: MovieService,
) -> None:
    """Reassign the show/movie library before linking so files land under it."""
    if media_type == MediaType.show:
        show = await show_service.get_show_by_id(ShowId(media_id))
        if show.library != library:
            await show_service.set_show_library(show=show, library=library)
    else:
        movie = await movie_service.get_movie_by_id(MovieId(media_id))
        if movie.library != library:
            await movie_service.set_movie_library(movie=movie, library=library)


async def prepare_library_override(
    body: ManualDownloadRequest | UnifiedDownloadRequest,
    result: IndexerQueryResult,
    show_service: ShowService,
    movie_service: MovieService,
) -> Callable[[], Awaitable[None]] | None:
    """A rejected title or stale approval must never change the library."""
    if body.library is None:
        return None
    apply = partial(
        apply_library_override,
        media_type=body.media_type,
        media_id=body.media_id,
        library=body.library,
        show_service=show_service,
        movie_service=movie_service,
    )
    if body.allow_flagged_title or is_malware_release_title(result.title):
        return apply
    await apply()
    return None


async def execute_manual_download(
    *,
    body: ManualDownloadRequest,
    torrent_service: TorrentService,
    indexer_service: IndexerService,
    show_service: ShowService,
    movie_service: MovieService,
    show_repository: ShowRepository,
    movie_repository: MovieRepository,
    title_override_by: uuid.UUID | None = None,
    principal_id: uuid.UUID | None = None,
) -> tuple[Torrent, str, Quality | None]:
    """Consume a manual-parse token, persist the result, and download/link."""
    if body.library is not None:
        # A wrong name must not use up the token.
        service = show_service if body.media_type == MediaType.show else movie_service
        service.check_library_name(body.library)
    payload = await torrent_service.pop_manual_parse_token(body.download_token)
    if payload is None:
        msg = "Download token not found or already used. Please re-parse."
        raise NotFoundError(msg)

    synthetic_result = IndexerQueryResult.model_validate(payload)

    apply_reviewed_library = await prepare_library_override(
        body, synthetic_result, show_service, movie_service
    )

    await indexer_service.save_result(synthetic_result)

    variant, quality_override = resolve_variant_quality(body)
    try:
        torrent = await torrent_service.download_and_link(
            indexer_result=synthetic_result,
            media_type=body.media_type,
            media_id=body.media_id,
            variant=variant,
            quality_override=quality_override,
            show_repository=show_repository,
            movie_repository=movie_repository,
            title_override_by=title_override_by,
            principal_id=principal_id,
            review_id=body.review_id,
            library=body.library,
            apply_reviewed_library=apply_reviewed_library,
        )
    except AcquisitionOutcomeUnknownError:
        # A lost reply is not permission to reuse an upload token.
        raise
    except MiraMediaError:
        # Nothing started, so the user can correct the request and try again.
        await torrent_service.torrent_repository.save_manual_parse_token(
            body.download_token, payload
        )
        raise
    return torrent, variant, quality_override


async def map_torrent_files(
    *,
    torrent: Torrent,
    body: ManualMapRequest,
    show_service: ShowService,
    movie_service: MovieService,
    show_repository: ShowRepository,
    movie_repository: MovieRepository,
) -> ManualMapResult:
    """Apply a user-supplied mapping of source files to target media."""
    from miramedia.imports.queue_hooks import schedule_import_completion_queue_sync

    targets = [
        *(("episode", i.episode_id) for i in body.items if i.episode_id is not None),
        *(("movie", i.movie_id) for i in body.items if i.movie_id is not None),
    ]

    async def run() -> ManualMapResult:
        result = await _map_torrent_files(
            torrent=torrent,
            body=body,
            show_service=show_service,
            movie_service=movie_service,
            show_repository=show_repository,
            movie_repository=movie_repository,
        )
        await show_service.torrent_service.record_import_history(torrent)
        return result

    try:
        return await import_media_files(show_repository.db, targets, run)
    finally:
        schedule_import_completion_queue_sync(torrent.id)


def _row_to_map(
    rows: list[EpisodeFile] | list[MovieFile], variant: str, used: set[uuid.UUID]
) -> uuid.UUID | None:
    """Return the waiting row of the download that this file completes."""
    waiting = [
        row
        for row in rows
        if row.import_status != ImportOutcome.imported and row.id not in used
    ]
    waiting.sort(key=lambda row: row.variant != variant)
    if not waiting:
        return None
    used.add(waiting[0].id)
    return waiting[0].id


async def _map_torrent_files(
    *,
    torrent: Torrent,
    body: ManualMapRequest,
    show_service: ShowService,
    movie_service: MovieService,
    show_repository: ShowRepository,
    movie_repository: MovieRepository,
) -> ManualMapResult:
    from miramedia.torrents.paths import get_torrent_filepath

    root = get_torrent_filepath(torrent)
    result = ManualMapResult(mapped=0, skipped=0, failed=0, errors=[])
    episode_rows = await show_service.torrent_service.get_episode_files_of_torrent(
        torrent=torrent
    )
    movie_rows = await show_service.torrent_service.get_movie_files_of_torrent(
        torrent=torrent
    )
    used_rows: set[uuid.UUID] = set()

    episode_ids = list(
        dict.fromkeys(
            item.episode_id
            for item in body.items
            if item.target_type == ManualMapTargetType.episode
            and item.episode_id is not None
        )
    )
    movie_ids = list(
        dict.fromkeys(
            item.movie_id
            for item in body.items
            if item.target_type == ManualMapTargetType.movie
            and item.movie_id is not None
        )
    )
    episode_lookup = (
        await show_repository.get_episodes_with_seasons(
            [EpisodeId(episode_id) for episode_id in episode_ids]
        )
        if episode_ids
        else {}
    )
    show_ids = [
        season.show_id
        for season, _ in episode_lookup.values()
        if season.show_id is not None
    ]
    show_ids = list(dict.fromkeys(show_ids))
    shows_by_id = await show_repository.get_shows_by_ids(show_ids) if show_ids else {}
    movies_by_id = (
        await movie_repository.get_movies_by_ids(
            [MovieId(movie_id) for movie_id in movie_ids]
        )
        if movie_ids
        else {}
    )

    for item in body.items:
        if item.target_type == ManualMapTargetType.skip:
            result.skipped += 1
            continue

        source = resolve_within(root, item.relative_path)
        if source is None:
            result.failed += 1
            result.errors.append(f"path escapes torrent root: {item.relative_path}")
            continue
        if not source.exists() or not source.is_file():
            result.failed += 1
            result.errors.append(f"missing source: {item.relative_path}")
            continue

        item_variant, item_quality = resolve_variant_quality(item)
        row_id: uuid.UUID | None = None
        outcome: ImportOutcome = ImportOutcome.failed_io
        error: str | None = None
        try:
            if item.target_type == ManualMapTargetType.episode:
                if item.episode_id is None:
                    msg = "episode_id required for target_type=episode"
                    raise ValueError(msg)  # noqa: TRY301
                pair = episode_lookup.get(item.episode_id)
                if pair is None:
                    msg = f"Episode with id {item.episode_id} not found."
                    raise NotFoundError(msg)  # noqa: TRY301
                season, episode = pair
                show = shows_by_id.get(season.show_id)
                if show is None:
                    msg = f"Show with id {season.show_id} not found."
                    raise NotFoundError(msg)  # noqa: TRY301
                row_id = _row_to_map(
                    [r for r in episode_rows if r.episode_id == episode.id],
                    item_variant,
                    used_rows,
                )
                outcome, error = await show_service.import_episode_from_file(
                    show=show,
                    season=season,
                    episode=episode,
                    source_file=source,
                    torrent_id=torrent.id,
                    source_info_hash=torrent.deny_key,
                    variant=item_variant,
                    quality=item_quality,
                    existing_file_id=row_id,
                )
                if row_id is not None and outcome != ImportOutcome.imported:
                    await show_repository.update_episode_file_import_status(
                        file_id=row_id, status=outcome, error=error
                    )
            elif item.target_type == ManualMapTargetType.movie:
                if item.movie_id is None:
                    msg = "movie_id required for target_type=movie"
                    raise ValueError(msg)  # noqa: TRY301
                movie = movies_by_id.get(item.movie_id)
                if movie is None:
                    msg = f"Movie with id {item.movie_id} not found."
                    raise NotFoundError(msg)  # noqa: TRY301
                row_id = _row_to_map(
                    [r for r in movie_rows if r.movie_id == movie.id],
                    item_variant,
                    used_rows,
                )
                outcome, error = await movie_service.import_movie_from_file(
                    movie=movie,
                    source_file=source,
                    torrent_id=torrent.id,
                    source_info_hash=torrent.deny_key,
                    variant=item_variant,
                    quality=item_quality,
                    existing_file_id=row_id,
                )
                if row_id is not None and outcome != ImportOutcome.imported:
                    await movie_repository.update_movie_file_import_status(
                        file_id=row_id, status=outcome, error=error
                    )
            else:
                msg = f"unknown target_type {item.target_type}"
                raise ValueError(msg)  # noqa: TRY301
        except Exception as exc:
            result.failed += 1
            result.errors.append(
                f"{item.relative_path}: "
                f"{safe_bulk_item_error_message(exc, fallback='import failed')}"
            )
            log.exception("Manual-map import failed for %s", item.relative_path)
            continue

        if outcome == ImportOutcome.imported:
            result.mapped += 1
        else:
            result.failed += 1
            if error:
                result.errors.append(f"{item.relative_path}: {error}")

    return result
