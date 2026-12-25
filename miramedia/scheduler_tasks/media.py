"""Import, torrent, metadata, and media-request scheduler task implementations."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING

from miramedia.config import MiraMediaConfig
from miramedia.file_status import ImportOutcome
from miramedia.metadata.dependencies import resolve_metadata_provider
from miramedia.requests.dependencies import build_seerr_client
from miramedia.requests.schemas import RequestStatus
from miramedia.requests.sync import SeerrSyncService
from miramedia.scheduler_tasks import dispatch as dispatch_tasks
from miramedia.scheduler_tasks.locks import import_sweep_lock

if TYPE_CHECKING:
    from miramedia.movies.schemas import Movie, MovieFile
    from miramedia.shows.schemas import EpisodeFile, Season, Show

log = logging.getLogger(__name__)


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

        if newly_finished:
            enqueue = dispatch_tasks.enqueue_import_all
            if enqueue is None:
                log.warning(
                    "Finished downloads detected but import-all dispatch is unset; "
                    "skipping enqueue (scheduler not registered?)"
                )
                return
            await enqueue()

    from miramedia.scheduler_tasks.locks import run_unless_locked

    await run_unless_locked(
        "detect_finished",
        _run,
        skip_message="Finished-download detector already running; skipping overlapping tick",
    )


async def update_all_movies_metadata() -> None:
    from miramedia.movies.service import (
        _auto_download_missing_movies_impl,
        _update_all_movies_metadata_impl,
    )

    await _update_all_movies_metadata_impl()
    await _auto_download_missing_movies_impl()


async def update_all_shows_metadata() -> None:
    from miramedia.shows.service import (
        _auto_download_missing_episodes_impl,
        _update_all_shows_metadata_impl,
    )

    await _update_all_shows_metadata_impl()
    await _auto_download_missing_episodes_impl()


async def auto_download_missing_episodes() -> None:
    async def _run() -> None:
        from miramedia.shows.service import _auto_download_missing_episodes_impl

        log.info("Running auto-download for shows with continuous download enabled")
        await _auto_download_missing_episodes_impl()

    from miramedia.scheduler_tasks.locks import run_unless_locked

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

    from miramedia.scheduler_tasks.locks import run_unless_locked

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
        notify_add_failure("show", external_id, exc)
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
        notify_add_failure("movie", external_id, exc)
        return

    if saved_id is not None and should_auto_download:
        await _try_auto_download_movie_id_impl(saved_id)


def notify_add_failure(kind: str, external_id: str, exc: Exception) -> None:
    """Send a background add failure to the notification providers.

    Other people can read these messages, so the exception text stays in the log.
    """
    try:
        from miramedia.notifications.manager import notification_manager
        from miramedia.torrents.route_orchestration import safe_bulk_item_error_message

        reason = safe_bulk_item_error_message(
            exc, fallback="the add failed, see the server log"
        )
        notification_manager.send_notification(
            title=f"Could not add {kind}",
            message=f"{external_id}: {reason}",
        )
    except Exception:
        log.debug("Failed to surface add-failure notification", exc_info=True)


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
            notify_update_available(info)


def notify_update_available(info) -> None:  # noqa: ANN001
    try:
        from miramedia.notifications.manager import notification_manager

        title = "MiraMedia update available"
        message = (
            f"New version {info.latest_version} available "
            f"(current {info.current_version}). {info.release_url or ''}"
        ).strip()
        notification_manager.send_notification(title=title, message=message)
    except Exception:
        log.exception("failed to dispatch update-available notification")


async def scan_missing_subtitles() -> None:
    async def _run() -> None:
        from miramedia.background_services import bg_subtitle_service

        cfg = MiraMediaConfig().subtitles
        if not (cfg.enabled and cfg.native.enabled):
            return
        log.info("Running scheduled subtitle scan")
        async with bg_subtitle_service() as subtitle_service:
            await subtitle_service.scan_all_missing_subtitles()

    from miramedia.scheduler_tasks.locks import run_unless_locked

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


def _requested_seasons(show: Show, season_number: int | None) -> list[Season]:
    return [
        season
        for season in show.seasons
        if season_number is None or int(season.number) == season_number
    ]


async def _show_request_progress(
    show: Show, season_number: int | None
) -> RequestStatus:
    from miramedia.background_services import bg_show_service

    async with bg_show_service() as show_service:
        for season in _requested_seasons(show, season_number):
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
        for season in _requested_seasons(show, season_number)
        for episode in season.episodes
        for file in episode.episode_files
    ):
        return RequestStatus.downloading
    return RequestStatus.approved


async def fulfill_approved_requests() -> None:
    """Fulfil approved media requests."""
    from miramedia.background_services import (
        bg_movie_service,
        bg_request_service,
        bg_show_service,
    )

    if not MiraMediaConfig().requests.enabled:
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
    async with bg_request_service() as (request_service, _):
        approved = await request_service.get_approved_not_downloaded()
    if not approved:
        return
    log.info("Found %s approved requests not yet downloaded", len(approved))

    for request in approved:
        try:
            provider_name = request.metadata_provider or "native"
            metadata_provider = resolve_metadata_provider(provider_name)
            if metadata_provider is None:
                log.warning(
                    "No metadata provider available for request: %s",
                    request.title,
                )
                continue

            effective_id = request.external_id
            if metadata_provider.name == "native" and not effective_id.startswith("tt"):
                if not request.imdb_id:
                    async with bg_request_service() as (request_service, _):
                        request = await request_service.heal_missing_imdb_id(request)
                if request.imdb_id:
                    effective_id = request.imdb_id
                else:
                    log.warning(
                        "Cannot fulfill request %s: native provider requires IMDb ID but request has external_id=%s and no imdb_id stored",
                        request.title,
                        request.external_id,
                    )
                    continue

            if request.media_type.value == "movie":
                from miramedia.movies.service import (
                    _try_auto_download_movie_id_impl,
                )

                async with bg_movie_service() as movie_service:
                    movie = await movie_service.add_movie(
                        external_id=effective_id,
                        metadata_provider=metadata_provider,
                    )
                progress = request.status
                if progress == RequestStatus.downloading:
                    progress = await _movie_request_progress(movie)
                if progress == RequestStatus.approved:
                    await _try_auto_download_movie_id_impl(movie.id)
                    progress = await _movie_request_progress(movie)

            else:
                from miramedia.shows.service import (
                    _try_auto_download_show_id_impl,
                )

                async with bg_show_service() as show_service:
                    show = await show_service.add_show(
                        external_id=effective_id,
                        metadata_provider=metadata_provider,
                    )
                progress = request.status
                if progress == RequestStatus.downloading:
                    progress = await _show_request_progress(show, request.season_number)
                if progress == RequestStatus.approved:
                    await _try_auto_download_show_id_impl(
                        show.id, season_number=request.season_number
                    )
                    progress = await _show_request_progress(show, request.season_number)

            if progress != request.status:
                async with bg_request_service() as (
                    request_service,
                    request_repository,
                ):
                    if progress == RequestStatus.downloaded:
                        await request_service.mark_downloaded(request.id)
                    elif progress == RequestStatus.downloading:
                        await request_service.mark_downloading(request.id)
                    else:
                        await request_repository.update_request(
                            request.id, status=RequestStatus.approved
                        )
            log.info("Request %s is %s", request.title, progress.value)

        except Exception:
            log.exception("Failed to fulfill request: %s", request.title)
