"""Import, torrent, metadata, and media-request scheduler task implementations."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING

from miramedia.advisory_locks import FULFILLMENT_LOCK_KEY
from miramedia.config import MiraMediaConfig
from miramedia.exceptions import NotFoundError
from miramedia.file_status import ImportOutcome
from miramedia.media_mutation_lock import advisory_lock
from miramedia.metadata.dependencies import resolve_metadata_provider
from miramedia.movies.quality_upgrades import quality_option_name_to_quality
from miramedia.movies.schemas import Movie, MovieId
from miramedia.requests.dependencies import build_seerr_client
from miramedia.requests.schemas import MediaRequest, MediaType, RequestStatus
from miramedia.requests.sync import SeerrSyncService
from miramedia.scheduler_tasks import dispatch as dispatch_tasks
from miramedia.scheduler_tasks.locks import import_sweep_lock, run_unless_locked
from miramedia.shows.schemas import ShowId

if TYPE_CHECKING:
    from uuid import UUID

    from miramedia.metadata.backends.generic import AbstractMetadataProvider
    from miramedia.movies.schemas import MovieFile
    from miramedia.shows.schemas import EpisodeFile, Season, Show
    from miramedia.torrents.schemas import Torrent
    from miramedia.updates.schemas import UpdateInfo

log = logging.getLogger(__name__)

# The background lane can run this task two times at once, also in two processes.


async def import_all_movie_torrents() -> None:
    lock = import_sweep_lock("movie")
    if lock.locked():
        log.debug("Movie import sweep already running; skipping overlapping tick")
        return
    async with lock:
        from miramedia.background_services import bg_movie_service

        async with bg_movie_service() as movie_service:
            await movie_service.import_all_torrents()
    from miramedia.events.bus import Event, get_event_bus

    get_event_bus().publish(Event(type="torrent.refresh"))


async def import_all_show_torrents() -> None:
    lock = import_sweep_lock("show")
    if lock.locked():
        log.debug("Show import sweep already running; skipping overlapping tick")
        return
    async with lock:
        from miramedia.background_services import bg_show_service

        async with bg_show_service() as show_service:
            await show_service.import_all_torrents()
    from miramedia.events.bus import Event, get_event_bus

    get_event_bus().publish(Event(type="torrent.refresh"))


async def detect_finished_downloads() -> None:
    """Promptly notice downloads that just finished and trigger their import."""

    async def _run() -> None:
        from miramedia.background_services import bg_torrent_service
        from miramedia.database import release_session_before_external_io
        from miramedia.torrents.schemas import TorrentStatus

        async with bg_torrent_service() as svc:
            torrents = await svc.torrent_repository.get_active_torrents()
            if not torrents:
                return
            await release_session_before_external_io(svc.torrent_repository.db)
            live = await svc._fetch_live_torrent_statuses(torrents)
            finished = [t for t in live if t.status == TorrentStatus.finished]
            if finished:
                # Final decoy gate. A finished transfer always has a known
                # file list, so this catches payloads the post-add verifier
                # missed because magnet metadata resolved after its window.
                # Runs before the status write so a rejected torrent never
                # reaches the import sweep.
                await release_session_before_external_io(svc.torrent_repository.db)
                finished = await svc.reject_decoy_downloads(finished)
            # Persist the finished transition. The import sweep
            # (import_all_torrents) reads DB rows via get_finished_torrents();
            # if we don't write the finished status here nothing ever imports.
            for t in finished:
                await svc.torrent_repository.save_torrent(torrent=t)
            newly_finished = bool(finished)
            broken = [t for t in live if t.status == TorrentStatus.error]

        await notify_download_errors(broken)
        if newly_finished:
            enqueue = dispatch_tasks.enqueue_import_all
            if enqueue is None:
                log.warning(
                    "Finished downloads detected but import-all dispatch is unset; "
                    "skipping enqueue (scheduler not registered?)"
                )
                return
            await enqueue()

    await run_unless_locked(
        "detect_finished",
        _run,
        skip_message="Finished-download detector already running; skipping overlapping tick",
    )


async def notify_download_errors(torrents: list[Torrent]) -> None:
    """Tell the administrators one time about each download with an error."""
    from miramedia.notifications.schemas import NotificationCategory
    from miramedia.notifications.service import notify_administrators

    for torrent in torrents:
        await notify_administrators(
            "Download error",
            f"The download client reports an error for {torrent.title}. "
            "Check the free disk space and the log, then retry it in Torrents.",
            category=NotificationCategory.library,
            event_key=f"download-error:{torrent.id}",
        )


async def update_all_movies_metadata() -> None:
    from miramedia.movies.service import _update_all_movies_metadata_impl

    await run_unless_locked(
        "metadata_movies",
        _update_all_movies_metadata_impl,
        skip_message="Movie metadata refresh already running; skipping",
    )
    await auto_download_missing_movies()


async def update_all_shows_metadata() -> None:
    from miramedia.shows.service import _update_all_shows_metadata_impl

    await run_unless_locked(
        "metadata_shows",
        _update_all_shows_metadata_impl,
        skip_message="Show metadata refresh already running; skipping",
    )
    await auto_download_missing_episodes()


async def auto_download_missing_episodes() -> None:
    async def _run() -> None:
        from miramedia.shows.service import _auto_download_missing_episodes_impl

        log.info("Running auto-download for shows with continuous download enabled")
        await _auto_download_missing_episodes_impl()

    await run_unless_locked(
        "auto_download_episodes",
        _run,
        skip_message="Show auto-download already running; skipping overlapping tick",
    )


async def auto_download_missing_movies() -> None:
    async def _run() -> None:
        from miramedia.movies.service import _auto_download_missing_movies_impl

        log.info("Running auto-download for movies with continuous download enabled")
        await _auto_download_missing_movies_impl()

    await run_unless_locked(
        "auto_download_movies",
        _run,
        skip_message="Movie auto-download already running; skipping overlapping tick",
    )


async def add_show(
    external_id: str,
    metadata_provider_name: str,
    language: str | None = None,
) -> None:
    """Background add-show: fetches metadata, persists, triggers auto-download."""
    from miramedia.background_services import bg_show_service
    from miramedia.exceptions import ConflictError
    from miramedia.metadata.dependencies import get_metadata_provider
    from miramedia.shows.service import _try_auto_download_show_id_impl

    saved_id = None
    should_auto_download = False
    try:
        provider = get_metadata_provider(metadata_provider_name)
        async with bg_show_service() as show_service:
            saved = await show_service.add_show(
                external_id=external_id,
                metadata_provider=provider,
                language=language,
            )
            saved_id = saved.id
            global_cd = MiraMediaConfig().misc.continuous_download
            effective_cd = (
                saved.continuous_download
                if saved.continuous_download is not None
                else global_cd
            )
            should_auto_download = bool(effective_cd) and not saved.skipped
    except ConflictError:
        log.info(
            "Show %s already exists in library; add was a no-op",
            external_id,
        )
    except Exception as exc:
        log.exception(
            "Failed to add show %s via %s", external_id, metadata_provider_name
        )
        await notify_add_failure("show", external_id, exc)
        return

    if saved_id is not None and should_auto_download:
        await _try_auto_download_show_id_impl(saved_id)


async def add_movie(
    external_id: str,
    metadata_provider_name: str,
    language: str | None = None,
) -> None:
    """Background add-movie. Mirror of add_show."""
    from miramedia.background_services import bg_movie_service
    from miramedia.exceptions import ConflictError
    from miramedia.metadata.dependencies import get_metadata_provider
    from miramedia.movies.service import _try_auto_download_movie_id_impl

    saved_id = None
    should_auto_download = False
    try:
        provider = get_metadata_provider(metadata_provider_name)
        async with bg_movie_service() as movie_service:
            saved = await movie_service.add_movie(
                external_id=external_id,
                metadata_provider=provider,
                language=language,
            )
            saved_id = saved.id
            global_cd = MiraMediaConfig().misc.continuous_download
            effective_cd = (
                saved.continuous_download
                if saved.continuous_download is not None
                else global_cd
            )
            should_auto_download = bool(effective_cd) and not saved.skipped
    except ConflictError:
        log.info(
            "Movie %s already exists in library; add was a no-op",
            external_id,
        )
    except Exception as exc:
        log.exception(
            "Failed to add movie %s via %s", external_id, metadata_provider_name
        )
        await notify_add_failure("movie", external_id, exc)
        return

    if saved_id is not None and should_auto_download:
        await _try_auto_download_movie_id_impl(saved_id)


async def notify_add_failure(kind: str, external_id: str, exc: Exception) -> None:
    """Tell the administrators that a background add failed.

    Other people can read these messages, so the exception text stays in the log.
    """
    from miramedia.notifications.schemas import NotificationCategory
    from miramedia.notifications.service import notify_administrators
    from miramedia.torrents.route_orchestration import safe_bulk_item_error_message

    reason = safe_bulk_item_error_message(
        exc, fallback="the add failed, see the server log"
    )
    await notify_administrators(
        f"Could not add {kind}",
        f"{external_id}: {reason}",
        category=NotificationCategory.library,
    )


async def check_for_updates() -> None:
    cfg = MiraMediaConfig().updates
    if not cfg.enabled:
        return
    from miramedia.updates.service import UpdateService

    svc = UpdateService()
    info = await asyncio.to_thread(svc.get_update_info, True)
    if info.update_available:
        log.info(
            "update available: %s -> %s (%s)",
            info.current_version,
            info.latest_version,
            info.release_url,
        )
        if cfg.notify_on_new_version:
            await notify_update_available(info)


async def notify_update_available(info: UpdateInfo) -> None:
    """Tell the administrators about a new version, one time for each version."""
    from miramedia.notifications.service import notify_administrators

    await notify_administrators(
        "MiraMedia update available",
        f"New version {info.latest_version} available "
        f"(current {info.current_version}). {info.release_url or ''}".strip(),
        event_key=f"update:{info.latest_version}",
    )


async def scan_missing_subtitles() -> None:
    async def _run() -> None:
        from miramedia.background_services import bg_subtitle_service

        cfg = MiraMediaConfig().subtitles
        if not (cfg.enabled and cfg.native.enabled):
            return
        log.info("Running scheduled subtitle scan")
        async with bg_subtitle_service() as subtitle_service:
            await subtitle_service.scan_all_missing_subtitles()

    await run_unless_locked(
        "scan_subtitles",
        _run,
        skip_message="Subtitle scan already running; skipping overlapping tick",
    )


async def scheduled_library_scan() -> None:
    """Library scan task."""
    if not MiraMediaConfig().imports.auto_scan_enabled:
        return
    log.info("Running scheduled library scan")
    from miramedia.imports.tasks import _scan_and_cache

    await _scan_and_cache()


def _has_active_download(files: Iterable[MovieFile | EpisodeFile]) -> bool:
    """A linked torrent stays active until its file is imported."""
    return any(
        f.torrent_id is not None and f.import_status != ImportOutcome.imported
        for f in files
    )


async def _movie_request_progress(movie: Movie) -> RequestStatus:
    from miramedia.background_services import bg_movie_service

    async with bg_movie_service() as movie_service:
        if await movie_service.is_movie_downloaded(movie=movie):
            return RequestStatus.downloaded
        files = await movie_service.movie_repository.get_movie_files_by_movie_id(
            movie_id=movie.id
        )
    if _has_active_download(files):
        return RequestStatus.downloading
    return RequestStatus.approved


def _requested_seasons(show: Show, season_numbers: list[int]) -> list[Season]:
    return [
        season
        for season in show.seasons
        if not season_numbers or int(season.number) in season_numbers
    ]


async def _show_request_progress(
    show: Show, season_numbers: list[int]
) -> RequestStatus:
    from miramedia.background_services import bg_show_service

    async with bg_show_service() as show_service:
        for season in _requested_seasons(show, season_numbers):
            season_files = await asyncio.to_thread(
                show_service._scan_season_video_files,
                await asyncio.to_thread(
                    show_service.get_root_season_directory, show, season.number
                ),
            )
            for episode in season.episodes:
                if show_service._episode_downloaded_from_cache(
                    show=show,
                    episode=episode,
                    season_number=season.number,
                    season_files=season_files,
                ):
                    return RequestStatus.downloaded
        # The search links new downloads, so read the file rows again.
        show = await show_service.show_repository.get_show_by_id(show_id=show.id)
    if _has_active_download(
        file
        for season in _requested_seasons(show, season_numbers)
        for episode in season.episodes
        for file in episode.episode_files
    ):
        return RequestStatus.downloading
    return RequestStatus.approved


def _wanted_quality_options(wanted_quality: int | None) -> list[str] | None:
    """Return the names of the quality options for the quality of a request."""
    if wanted_quality is None:
        return None
    options = [
        option.name
        for option in MiraMediaConfig().indexers.quality_options
        if option.enabled
        and quality_option_name_to_quality(option.name) == wanted_quality
    ]
    return options or None


async def _add_requested_movie(
    request: MediaRequest, external_id: str, provider: AbstractMetadataProvider
) -> Movie | None:
    """Add the movie. Return None when its download started and it was deleted."""
    from miramedia.background_services import bg_movie_service

    async with bg_movie_service() as service:
        if request.status == RequestStatus.downloading:
            repository = service.movie_repository
            try:
                if request.movie_id is not None:
                    return await repository.get_movie_by_id(MovieId(request.movie_id))
                if external_id.startswith("tt"):
                    return await repository.movie_exists_by_imdb_id(external_id)
                return await repository.get_movie_by_external_id(
                    external_id, provider.name
                )
            except NotFoundError:
                return None
        movie = await service.add_movie(
            external_id=external_id, metadata_provider=provider
        )
        quality = _wanted_quality_options(request.wanted_quality)
        # A choice of an administrator on the title is stronger than the request.
        if quality and movie.preferred_quality is None:
            await service.set_movie_preferred_quality(movie, quality)
        return movie


async def _add_requested_show(
    request: MediaRequest, external_id: str, provider: AbstractMetadataProvider
) -> Show | None:
    """Add the show. Return None when its download started and it was deleted."""
    from miramedia.background_services import bg_show_service

    async with bg_show_service() as service:
        if request.status == RequestStatus.downloading:
            repository = service.show_repository
            try:
                if request.show_id is not None:
                    return await repository.get_show_by_id(ShowId(request.show_id))
                if external_id.startswith("tt"):
                    return await repository.show_exists_by_imdb_id(external_id)
                return await repository.get_show_by_external_id(
                    external_id, provider.name
                )
            except NotFoundError:
                return None
        show = await service.add_show(
            external_id=external_id, metadata_provider=provider
        )
        quality = _wanted_quality_options(request.wanted_quality)
        if quality and show.preferred_quality is None:
            await service.set_show_preferred_quality(show, quality)
        return show


async def _external_id_of_request(
    request: MediaRequest, provider: AbstractMetadataProvider
) -> str | None:
    """Return the ID that the provider can look up."""
    from miramedia.background_services import bg_request_service

    if provider.name != "native" or request.external_id.startswith("tt"):
        return request.external_id
    if not request.imdb_id:
        async with bg_request_service() as (request_service, _):
            request = await request_service.heal_missing_imdb_id(request)
    if not request.imdb_id:
        log.warning(
            "Cannot fulfill request %s: the native provider needs an IMDb ID, "
            "but the request has only external_id=%s",
            request.title,
            request.external_id,
        )
    return request.imdb_id


async def _fulfill_request(request: MediaRequest) -> None:
    from miramedia.background_services import bg_request_service
    from miramedia.movies.service import _try_auto_download_movie_id_impl
    from miramedia.shows.service import _try_auto_download_show_id_impl

    provider = resolve_metadata_provider(request.metadata_provider or "native")
    if provider is None:
        log.warning("No metadata provider available for request: %s", request.title)
        return
    external_id = await _external_id_of_request(request, provider)
    if external_id is None:
        return

    is_movie = request.media_type == MediaType.movie
    title = (
        await _add_requested_movie(request, external_id, provider)
        if is_movie
        else await _add_requested_show(request, external_id, provider)
    )
    if title is None:
        log.info("Request %s is closed: the title was deleted", request.title)
        async with bg_request_service() as (request_service, _):
            await request_service.reject_request(request.id, None)
        return

    link = {"movie_id" if is_movie else "show_id": title.id}
    if (request.movie_id if is_movie else request.show_id) != title.id:
        async with bg_request_service() as (_, repository):
            await repository.update_request(request.id, **link)

    async def progress_of() -> RequestStatus:
        if isinstance(title, Movie):
            return await _movie_request_progress(title)
        return await _show_request_progress(title, request.season_numbers)

    progress = request.status
    if progress == RequestStatus.downloading:
        progress = await progress_of()
    if progress == RequestStatus.approved:
        if isinstance(title, Movie):
            await _try_auto_download_movie_id_impl(title.id)
        else:
            await _try_auto_download_show_id_impl(
                title.id, season_numbers=request.season_numbers
            )
        progress = await progress_of()

    if progress != request.status:
        async with bg_request_service() as (request_service, repository):
            if progress == RequestStatus.downloaded:
                await request_service.mark_downloaded(request.id)
            elif progress == RequestStatus.downloading:
                await request_service.mark_downloading(request.id)
            else:
                await repository.update_request(
                    request.id, status=RequestStatus.approved
                )
    log.info("Request %s is %s", request.title, progress.value)


async def fulfill_approved_requests() -> None:
    """Fulfil approved media requests."""
    from miramedia.background_services import bg_request_service

    if not MiraMediaConfig().requests.enabled:
        return

    async with advisory_lock(FULFILLMENT_LOCK_KEY) as acquired:
        if not acquired:
            # The run that holds the lock loads the requests again at its end.
            log.info("Another run already fulfills the requests")
            return

        seerr_client = build_seerr_client()
        if seerr_client is not None:
            try:
                async with bg_request_service() as (_, request_repository):
                    await SeerrSyncService(request_repository, seerr_client).reconcile()
            except Exception:
                log.exception("Seerr reconcile failed")
            finally:
                await seerr_client.aclose()

        log.info("Checking for approved requests to download")
        done: set[UUID] = set()
        while True:
            async with bg_request_service() as (request_service, _):
                approved = [
                    request
                    for request in await request_service.get_approved_not_downloaded()
                    if request.id not in done
                ]
            if not approved:
                return
            log.info("Found %s approved requests not yet downloaded", len(approved))
            for request in approved:
                done.add(request.id)
                try:
                    await _fulfill_request(request)
                except Exception:
                    log.exception("Failed to fulfill request: %s", request.title)
