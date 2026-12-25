"""The episode files of a show: read them for the API and delete them."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from miramedia import media_state
from miramedia.disk_scan import (
    invalidate_disk_scan_cache,
    scan_rows_for_files,
)
from miramedia.exceptions import (
    NotFoundError,
)
from miramedia.file_status import ImportOutcome
from miramedia.imports.files import (
    delete_files_matching_stems,
)
from miramedia.media_status import MediaStatus
from miramedia.naming import (
    default_season_folder_name,
    episode_file_stem_candidates,
    season_folder_name,
)
from miramedia.shows import log
from miramedia.shows.schemas import (
    EpisodeFile,
    PublicEpisodeFile,
    Season,
    SeasonId,
    SeasonNumber,
    Show,
    ShowId,
)
from miramedia.torrents.parsing import (
    VIDEO_EXTENSIONS,
)
from miramedia.torrents.quality_naming import NameParts
from miramedia.torrents.schemas import (
    TorrentId,
)

if TYPE_CHECKING:
    from miramedia.shows.service import ShowService


async def stems_by_season(
    service: ShowService, show: Show, sharing: Sequence[Any]
) -> dict[SeasonNumber, set[str]]:
    """Return the file name stems per season that only ``show`` can use."""
    others = await service.show_repository.get_shows_by_ids([s.id for s in sharing])
    titles = [show, *others.values()]
    files = await service.show_repository.get_episode_files_by_season_ids(
        [season.id for title in titles for season in title.seasons]
    )

    def _stems(title: Show) -> dict[SeasonNumber, set[str]]:
        return {
            season.number: {
                stem
                for episode in season.episodes
                for row in files.get(season.id, [])
                if row.episode_id == episode.id
                for stem in episode_file_stem_candidates(
                    title,
                    season_number=season.number,
                    episode_number=episode.number,
                    quality=row.quality,
                    parts=NameParts.from_row(row),
                )
            }
            for season in title.seasons
        }

    own = _stems(show)
    for other in others.values():
        for number, stems in _stems(other).items():
            if number in own:
                own[number] -= stems
    return own


async def delete_show(
    service: ShowService,
    show: Show,
    delete_files_on_disk: bool = False,
) -> None:
    """
    Delete a show from the database, optionally deleting files from disk.

    :param show: The show to delete.
    :param delete_files_on_disk: Whether to delete the show's files from disk.
    """
    log.debug("Deleting ID: %s - Name: %s", show.id, show.name)

    # Snapshot linked torrents before the cascade removes episode_file rows
    # (FK ON DELETE CASCADE), so the now-orphaned torrents can be reaped and
    # don't survive as "Unlinked" ghosts on the torrents page.
    torrents = await service.show_repository.get_torrents_by_show_id(show_id=show.id)
    torrent_ids = [t.id for t in torrents]

    if delete_files_on_disk:
        from miramedia.database import release_session_before_external_io

        sharing = await service._titles_sharing_folder(show)
        stems = await stems_by_season(service, show, sharing) if sharing else {}
        await release_session_before_external_io(service.show_repository.db)

        def _delete_show_directory() -> None:
            show_dir = service.get_root_show_directory(show=show)
            log.debug("Attempt to delete show directory: %s", show_dir)
            if sharing:
                for number, season_stems in stems.items():
                    delete_files_matching_stems(
                        service.get_root_season_directory(show, number),
                        season_stems,
                        strict=True,
                    )
                log.info("Deleted show files in shared directory: %s", show_dir)
            elif show_dir.is_dir():
                shutil.rmtree(show_dir)
                log.info("Deleted show directory: %s", show_dir)

        await asyncio.to_thread(_delete_show_directory)

    # Delete the show (cascades season/episode/episode_file rows), then reap
    # orphaned torrents. ``cleanup_torrent_if_orphaned`` only removes a
    # torrent with no remaining media link, so running it unconditionally is
    # safe.
    await service.show_repository.delete_show(show_id=show.id)
    for tid in torrent_ids:
        await service.torrent_service.cleanup_torrent_if_orphaned(tid)


async def delete_episode_file(
    service: ShowService,
    file_id: UUID,
    delete_from_disk: bool = True,
    block_source: bool = False,
    *,
    remove_files: Callable[[Path, Iterable[str]], None] = (delete_files_matching_stems),
) -> None:
    """
    Delete an episode file record (by surrogate id) and optionally its
    files from disk.

    Idempotent: a missing row is a no-op so a repeat DELETE after a
    successful delete (or a stale UI retry) is not a 404.
    """
    row = await service.show_repository.get_episode_file_by_id(file_id=file_id)
    if row is None:
        return

    # Capture the linked torrent before we drop the file row so we can
    # reap a now-orphaned, still-downloading torrent afterwards.
    torrent_id = row.torrent_id
    if block_source and row.source_info_hash:
        await service.torrent_service.torrent_repository.add_blocked_hash(
            row.source_info_hash, reason="user_blocked"
        )
    episode = await service.show_repository.get_episode(episode_id=row.episode_id)
    season = await service.show_repository.get_season_by_episode(
        episode_id=row.episode_id
    )
    if delete_from_disk:
        show = await service.get_show_by_season_id(season.id)
        from miramedia.database import release_session_before_external_io

        await release_session_before_external_io(service.show_repository.db)
        season_dir = await asyncio.to_thread(
            service.get_root_season_directory, show=show, season_number=season.number
        )
        stems = episode_file_stem_candidates(
            show,
            season_number=season.number,
            episode_number=episode.number,
            quality=row.quality,
            parts=NameParts.from_row(row),
        )

        # iterdir + unlink are blocking syscalls; running them inline in
        # an ``async def`` freezes the event loop and stalls every other
        # request until the delete finishes.
        await asyncio.to_thread(remove_files, season_dir, stems)
    await service.show_repository.delete_episode_file(file_id=file_id)
    if torrent_id is not None:
        await service.torrent_service.cleanup_torrent_if_orphaned(torrent_id)

    await media_state.refresh_media_state(
        service.show_repository.db, show_id=season.show_id
    )


async def delete_season_files(
    service: ShowService,
    season: Season,
    delete_from_disk: bool = True,
) -> None:
    """
    Delete all episode files for a season and mark all episodes as skipped.

    A folder that another season or show can use too loses only the files of
    this season.
    """
    rows = await service.show_repository.get_episode_files_by_season_id(
        season_id=season.id
    )
    if delete_from_disk:
        from miramedia.database import release_session_before_external_io

        show = await service.get_show_by_season_id(season.id)
        sharing = await service._titles_sharing_folder(show)
        season_stems = await stems_by_season(service, show, sharing)
        stems = season_stems.pop(season.number, set())
        stems = stems.difference(*season_stems.values())
        other_folders = {
            name.casefold()
            for other in show.seasons
            if other.id != season.id
            for name in (
                season_folder_name(other.number),
                default_season_folder_name(other.number),
            )
        }
        await release_session_before_external_io(service.show_repository.db)

        def _delete_season_directory() -> None:
            season_dir = service.get_root_season_directory(
                show=show, season_number=season.number
            )
            if sharing or season_dir.name.casefold() in other_folders:
                delete_files_matching_stems(season_dir, stems, strict=True)
                log.info("Deleted season files in shared directory: %s", season_dir)
            elif season_dir.is_dir():
                shutil.rmtree(season_dir)
                log.info("Deleted season directory: %s", season_dir)

        await asyncio.to_thread(_delete_season_directory)
        invalidate_disk_scan_cache()
    await service.show_repository.delete_episode_files([row.id for row in rows])
    for torrent_id in {row.torrent_id for row in rows if row.torrent_id}:
        await service.torrent_service.cleanup_torrent_if_orphaned(torrent_id)
    await service.show_repository.update_episodes_skipped_bulk(
        [episode.id for episode in season.episodes],
        skipped=True,
    )

    await media_state.refresh_media_state(
        service.show_repository.db, show_id=season.show_id
    )


def enrich_public_episode_files(
    *,
    public_episode_files: list[PublicEpisodeFile],
    imported_by_torrent: dict[TorrentId, bool],
    disk_names: Mapping[UUID, str | None],
) -> list[PublicEpisodeFile]:
    from miramedia.file_status import FileStatus

    result: list[PublicEpisodeFile] = []
    for episode_file in public_episode_files:
        tid = episode_file.torrent_id
        considered_imported = (
            episode_file.import_status == ImportOutcome.imported
            or tid is None
            or imported_by_torrent.get(tid, False)
        )
        if considered_imported:
            episode_file.downloaded = True
            episode_file.status = MediaStatus.downloaded

        file_name = disk_names.get(episode_file.id)
        file_on_disk = file_name is not None
        if file_on_disk:
            episode_file.file_name = file_name

        if file_on_disk:
            episode_file.file_status = FileStatus.imported
        elif episode_file.import_status == ImportOutcome.imported:
            episode_file.file_status = FileStatus.removed
        elif tid is None:
            episode_file.file_status = FileStatus.orphaned
        elif episode_file.downloaded:
            episode_file.file_status = FileStatus.removed
        else:
            episode_file.file_status = FileStatus.queued

        result.append(episode_file)
    return result


async def get_public_episode_files_by_season_id(
    service: ShowService, season: Season
) -> list[PublicEpisodeFile]:
    """
    Get all public episode files for a given season.

    :param season: The season object.
    :return: A list of public episode files.
    """
    results, errors = await get_public_episode_files_by_season_ids(service, [season.id])
    if season.id in errors:
        raise NotFoundError(errors[season.id])
    return results.get(season.id, [])


async def get_public_episode_files_by_season_ids(
    service: ShowService,
    season_ids: list[SeasonId],
    *,
    show_id: ShowId | None = None,
) -> tuple[dict[SeasonId, list[PublicEpisodeFile]], dict[SeasonId, str]]:
    """Batch-fetch public episode files for many seasons in bounded set-oriented queries."""
    from miramedia.database import release_session_before_external_io

    distinct_ids = list(dict.fromkeys(season_ids))
    results: dict[SeasonId, list[PublicEpisodeFile]] = {}
    errors: dict[SeasonId, str] = {}

    if not distinct_ids:
        return results, errors

    seasons_by_id = await service.show_repository.get_seasons_by_ids(distinct_ids)

    for season_id in distinct_ids:
        if season_id not in seasons_by_id:
            errors[season_id] = f"Season with ID {season_id} not found."
            continue
        season = seasons_by_id[season_id]
        if show_id is not None and season.show_id != show_id:
            errors[season_id] = f"Season {season_id} does not belong to show {show_id}."

    valid_ids = [season_id for season_id in distinct_ids if season_id not in errors]
    if not valid_ids:
        return results, errors

    files_by_season = await service.show_repository.get_episode_files_by_season_ids(
        valid_ids
    )

    show_ids = list(
        {
            show_id
            for season_id in valid_ids
            if (show_id := seasons_by_id[season_id].show_id) is not None
        }
    )
    shows_by_id = await service.show_repository.get_shows_by_ids(show_ids)

    public_files_by_season: dict[SeasonId, list[PublicEpisodeFile]] = {
        season_id: [
            PublicEpisodeFile.model_validate(episode_file)
            for episode_file in files_by_season.get(season_id, [])
        ]
        for season_id in valid_ids
    }

    torrent_ids = [
        episode_file.torrent_id
        for season_id in valid_ids
        for episode_file in public_files_by_season[season_id]
        if episode_file.torrent_id is not None
    ]
    imported_by_torrent = (
        await service.torrent_service.bulk_check_torrents_imported(torrent_ids)
        if torrent_ids
        else {}
    )

    await release_session_before_external_io(service.show_repository.db)

    async def scan_one(season_id: SeasonId) -> tuple[SeasonId, dict[UUID, str]]:
        season = seasons_by_id[season_id]
        show = shows_by_id.get(season.show_id)
        if show is None:
            return season_id, {}
        season_dir = await asyncio.to_thread(
            service.get_root_season_directory, show=show, season_number=season.number
        )
        public_episode_files = public_files_by_season[season_id]
        episode_map = {episode.id: episode for episode in season.episodes}

        def _stems_for_episode_file(episode_file: EpisodeFile) -> list[str]:
            episode = episode_map.get(episode_file.episode_id)
            if episode is None:
                return []
            return episode_file_stem_candidates(
                show,
                season_number=season.number,
                episode_number=episode.number,
                quality=episode_file.quality,
                parts=NameParts.from_row(episode_file),
            )

        disk_names = await asyncio.to_thread(
            scan_rows_for_files,
            season_dir,
            public_episode_files,
            key=lambda ef: ef.id,
            stems=_stems_for_episode_file,
            video_exts=VIDEO_EXTENSIONS,
        )
        return season_id, disk_names

    scan_results = await asyncio.gather(
        *(scan_one(season_id) for season_id in valid_ids)
    )
    disk_names_by_season = dict(scan_results)

    for season_id in valid_ids:
        season = seasons_by_id[season_id]
        show = shows_by_id.get(season.show_id)
        if show is None:
            errors[season_id] = f"Show for season {season_id} not found."
            continue
        disk_names = disk_names_by_season.get(season_id, {})
        results[season_id] = enrich_public_episode_files(
            public_episode_files=public_files_by_season[season_id],
            imported_by_torrent=imported_by_torrent,
            disk_names=disk_names,
        )

    return results, errors
