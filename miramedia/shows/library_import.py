"""Import the files of a download or of a folder as episodes."""

from __future__ import annotations

import asyncio
import pprint
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from miramedia.config import MiraMediaConfig
from miramedia.exceptions import (
    NotFoundError,
)
from miramedia.file_status import ImportOutcome
from miramedia.imports.files import (
    get_files_for_import,
)
from miramedia.shows import log
from miramedia.shows.schemas import (
    EpisodeId,
    Show,
)
from miramedia.torrents.parsing import (
    match_episode_file,
    match_special_file,
    parse_release,
)
from miramedia.torrents.paths import get_torrent_filepath
from miramedia.torrents.schemas import (
    Torrent,
)

if TYPE_CHECKING:
    from miramedia.shows.service import ShowService


async def import_torrent_files(
    service: ShowService, show: Show, torrent: Torrent
) -> None:
    """Map torrent files onto the pre-created EpisodeFile rows for this
    torrent. Per-row: match a video via guessit, then delegate to
    ``import_episode_from_file``.
    """
    video_files, subtitle_files, _all_files = await asyncio.to_thread(
        get_files_for_import, get_torrent_filepath(torrent=torrent)
    )
    # Warm the guessit cache off-loop so the per-episode match loop below
    # (match_episode_file → parse_release) hits cache instead of blocking
    # the event loop with synchronous guessit calls. See the matching note
    # in import_show_from_directory.
    await asyncio.to_thread(lambda: [parse_release(f.name) for f in video_files])

    outcomes: list[ImportOutcome] = []

    log.debug(
        f"Importing these {len(video_files)} files:\n" + pprint.pformat(video_files)
    )

    episode_files = await service.torrent_service.get_episode_files_of_torrent(
        torrent=torrent
    )
    if not episode_files:
        log.warning(
            "No episode files associated with torrent %s, skipping import.",
            torrent.title,
        )
        return

    log.info(
        "Found %s episode files associated with torrent %s",
        len(episode_files),
        torrent.title,
    )

    if not video_files:
        log.error(
            "No video files found in source for show %s; marking failed_io.",
            show.name,
        )
        if service.notification_service:
            await service.notification_service.send_notification_to_all_providers(
                title="Source Files Missing",
                message=(
                    f"No video files on disk for show {show.name}. "
                    "Re-download or remove the torrent via Imports."
                ),
            )
        await service.show_repository.update_episode_file_import_status_bulk(
            file_ids=[ef.id for ef in episode_files],
            status=ImportOutcome.failed_io,
            error="Source files missing on disk.",
        )
        await service.torrent_service.record_import_history(torrent)
        return

    imported_episodes_by_season: dict[int, list[int]] = {}

    lookup = await service.show_repository.get_episodes_with_seasons(
        [ef.episode_id for ef in episode_files]
    )

    for episode_file in episode_files:
        pair = lookup.get(episode_file.episode_id)
        if pair is None:
            msg = f"Season not found for episode {episode_file.episode_id}"
            raise NotFoundError(msg)
        season, episode = pair

        # An earlier attempt imported this file already.
        if episode_file.import_status == ImportOutcome.imported:
            outcomes.append(ImportOutcome.imported)
            continue

        matched_video = next(
            (
                f
                for f in video_files
                if match_episode_file(
                    f.name,
                    season=season.number,
                    episode=episode.number,
                )
            ),
            None,
        )

        # Season 0 specials rarely carry S00E00 markers — fall back to
        # title-overlap matching (mirrors the download-time search).
        if matched_video is None and season.number == 0:
            matched_video = next(
                (
                    f
                    for f in video_files
                    if match_special_file(
                        f.name,
                        episode_title=episode.title,
                        show_name=show.name,
                        accept_lone_file=len(video_files) == 1,
                    )
                ),
                None,
            )

        if matched_video is None:
            await service.show_repository.update_episode_file_import_status(
                file_id=episode_file.id,
                status=ImportOutcome.failed_no_match,
                error="No matching video file",
            )
            if service.notification_service:
                await service.notification_service.send_notification_to_all_providers(
                    title="Missing Episode File",
                    message=(
                        f"No video file found for S{season.number:02d}E{episode.number:02d} "
                        f"for show {show.name}. Manual intervention may be required."
                    ),
                )
            log.warning(
                "File for S%sE%s not found when trying to import episode for show %s.",
                season.number,
                episode.number,
                show.name,
            )
            outcomes.append(ImportOutcome.failed_no_match)
            continue

        outcome, error = await service.import_episode_from_file(
            show=show,
            season=season,
            episode=episode,
            source_file=matched_video,
            subtitle_files=subtitle_files,
            torrent_id=torrent.id,
            source_info_hash=torrent.deny_key,
            variant=episode_file.variant,
            # quality omitted on purpose: detect it from the actual file
            # (mediainfo) so torrent imports name files identically to scan
            # imports. The indexer's claimed quality can be wrong.
            existing_file_id=episode_file.id,
        )

        if outcome != ImportOutcome.imported:
            await service.show_repository.update_episode_file_import_status(
                file_id=episode_file.id,
                status=outcome,
                error=error,
            )
        outcomes.append(outcome)

        if outcome == ImportOutcome.imported:
            imported_episodes_by_season.setdefault(season.number, []).append(
                episode.number
            )
            log.info(
                "Episode %s from Season %s successfully imported from torrent %s",
                episode.number,
                season.number,
                torrent.title,
            )
        else:
            log.warning(
                "Episode %s from Season %s failed (%s) from torrent %s: %s",
                episode.number,
                season.number,
                outcome,
                torrent.title,
                error,
            )

    success_messages: list[str] = []
    for season_number, episodes in imported_episodes_by_season.items():
        episode_list = ",".join(str(e) for e in sorted(episodes))
        success_messages.append(
            f"Episode(s): {episode_list} from Season {season_number}"
        )

    episodes_summary = "; ".join(success_messages)
    all_imported = bool(outcomes) and all(o == ImportOutcome.imported for o in outcomes)

    # Snapshot the outcome into the durable history log BEFORE any
    # cleanup_after_import removes the live torrent row.
    await service.torrent_service.record_import_history(torrent)

    if all_imported:
        if service.notification_service:
            await service.notification_service.send_notification_to_all_providers(
                title="TV Show imported successfully",
                message=(
                    f"Successfully imported {episodes_summary} "
                    f"of {show.name} ({show.year}) "
                    f"from torrent {torrent.title}."
                ),
            )

        if MiraMediaConfig().misc.cleanup_after_import:
            try:
                await service.torrent_service.cancel_download(
                    torrent, delete_files=True
                )
                await service.torrent_service.delete_torrent(torrent_id=torrent.id)
                log.info(
                    "Cleaned up torrent %s after successful import",
                    torrent.title,
                )
            except Exception:  # noqa: BLE001
                log.exception(
                    "Failed to clean up torrent %s after import",
                    torrent.title,
                )
    else:
        if service.notification_service:
            await service.notification_service.send_notification_to_all_providers(
                title="Failed to import TV Show",
                message=f"Importing {show.name} ({show.year}) from torrent {torrent.title} completed with errors. Please check the logs for details.",
            )

    log.info(
        "Finished importing files for torrent %s %s errors",
        torrent.title,
        "without" if all_imported else "with",
    )


async def import_folder_files(
    service: ShowService, show: Show, source_directory: Path
) -> bool:
    video_files, subtitle_files, _all_files = await asyncio.to_thread(
        partial(get_files_for_import, directory=source_directory)
    )

    # Warm the guessit cache for every video in ONE worker thread before the
    # episodexfile match loop. guessit is synchronous CPU work; called
    # inline on the event loop (match_episode_file → parse_release) across a
    # large show it blocks the loop for seconds and freezes the UI. Parsing
    # off-loop here means every subsequent parse_release on the loop is a
    # cheap cache hit. (lru_cache is thread-safe; the cache is process-wide.)
    await asyncio.to_thread(lambda: [parse_release(f.name) for f in video_files])

    any_imported = False
    total_matched = 0
    total_skipped_already_imported = 0
    season_ids_for_files = [
        season.id for season in show.seasons if not getattr(season, "skipped", False)
    ]
    files_by_season_id = await service.show_repository.get_episode_files_by_season_ids(
        season_ids_for_files
    )
    for season in show.seasons:
        if getattr(season, "skipped", False):
            log.info(
                "Scan import: season %s of show %s is skipped; not importing any episodes",
                season.number,
                show.name,
            )
            continue
        season_files = files_by_season_id.get(season.id, [])

        # Per-episode physical identities of already-linked library files.
        # Source videos matching one of *this episode's* identities are
        # already imported under a different stem — skip them so we don't
        # insert a duplicate row + double-link. Multi-episode sources share
        # one inode across episodes; dedupe only within the same episode.
        # ``import_episode_from_file`` derives the collision ``extra`` from
        # the file's detected components, so the scan loop no longer
        # pre-computes any variant.
        paths_by_episode_id: dict[EpisodeId, list[Path]] = {}
        for ef in season_files:
            try:
                path = await service.resolve_episode_file_path(ef)
            except Exception:  # noqa: BLE001
                path = None
            if path is not None:
                paths_by_episode_id.setdefault(ef.episode_id, []).append(path)

        def _collect_episode_identities(
            by_episode: dict[EpisodeId, list[Path]],
        ) -> dict[EpisodeId, set[tuple[int, int]]]:
            identities: dict[EpisodeId, set[tuple[int, int]]] = {}
            for episode_id, paths in by_episode.items():
                episode_identities: set[tuple[int, int]] = set()
                for path in paths:
                    try:
                        st = path.stat()
                        episode_identities.add((st.st_dev, st.st_ino))
                    except OSError:
                        continue
                identities[episode_id] = episode_identities
            return identities

        existing_identities_by_episode: dict[
            EpisodeId, set[tuple[int, int]]
        ] = await asyncio.to_thread(_collect_episode_identities, paths_by_episode_id)

        for episode in season.episodes:
            if getattr(episode, "skipped", False):
                log.info(
                    "Scan import: episode S%02dE%02d of show %s is skipped; not importing",
                    season.number,
                    episode.number,
                    show.name,
                )
                continue
            matched_videos = [
                f
                for f in video_files
                if match_episode_file(
                    f.name,
                    season=season.number,
                    episode=episode.number,
                )
            ]
            # Season 0 specials: title-overlap fallback when no S00E00 marker.
            # Only accept a lone file when this season has a single special,
            # so a generic filename can't be claimed by the wrong special.
            if not matched_videos and season.number == 0:
                lone = len(video_files) == 1 and len(season.episodes) == 1
                matched_videos = [
                    f
                    for f in video_files
                    if match_special_file(
                        f.name,
                        episode_title=episode.title,
                        show_name=show.name,
                        accept_lone_file=lone,
                    )
                ]
            if not matched_videos:
                continue
            await asyncio.to_thread(
                partial(
                    matched_videos.sort,
                    key=lambda p: p.stat().st_size,
                    reverse=True,
                )
            )

            episode_identities = existing_identities_by_episode.setdefault(
                episode.id, set()
            )
            for video in matched_videos:
                total_matched += 1
                try:
                    st = video.stat()
                    if (st.st_dev, st.st_ino) in episode_identities:
                        log.debug(
                            "Skipping %s: file already imported for %s S%02dE%02d",
                            video,
                            show.name,
                            season.number,
                            episode.number,
                        )
                        total_skipped_already_imported += 1
                        continue
                except OSError:
                    pass

                outcome, _ = await service.import_episode_from_file(
                    show=show,
                    season=season,
                    episode=episode,
                    source_file=video,
                    subtitle_files=subtitle_files,
                    torrent_id=None,
                    variant="",
                )
                if outcome == ImportOutcome.imported:
                    any_imported = True
                    try:
                        st = video.stat()
                        episode_identities.add((st.st_dev, st.st_ino))
                    except OSError:
                        pass

    # Treat "every matched video already linked" as success — nothing
    # new to do. Caller (scan task) records the dir as imported so the
    # next scan's _still_resolved snapshot drops it from the imports UI.
    return any_imported or (
        total_matched > 0 and total_skipped_already_imported == total_matched
    )
