"""What the API shows of a show: the list rows and the page of one show."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import TYPE_CHECKING

from miramedia.disk_scan import (
    _DISK_SCAN_CACHE_TTL,
    _scan_cache,
    _scan_cache_lock,
)
from miramedia.media_state import ProgressStatus, progress_status
from miramedia.media_status import MediaStatus
from miramedia.naming import (
    episode_file_stem_candidates,
)
from miramedia.shows import log
from miramedia.shows.models import Show as ShowOrm
from miramedia.shows.schemas import (
    Episode,
    PublicSeason,
    PublicShow,
    SeasonId,
    SeasonNumber,
    Show,
)
from miramedia.torrents.parsing import (
    VIDEO_EXTENSIONS,
)
from miramedia.torrents.quality_naming import NameParts

if TYPE_CHECKING:
    from miramedia.shows.service import ShowService


def show_status(skipped: bool, progress: str) -> MediaStatus:
    if skipped or progress == ProgressStatus.skipped:
        return MediaStatus.skipped
    if progress == ProgressStatus.complete:
        return MediaStatus.downloaded
    return MediaStatus.wanted


def shows_to_public_list(shows: list[ShowOrm]) -> list[PublicShow]:
    """Fast list transform using denormalized counters (no disk scan)."""
    from sqlalchemy import inspect as sa_inspect

    out: list[PublicShow] = []
    for show in shows:
        data = {
            c.key: getattr(show, c.key) for c in sa_inspect(show).mapper.column_attrs
        }
        data["prune_exempt"] = bool(show.prune_exempt)
        data["wanted_episode_count"] = int(show.wanted_episode_count)
        data["downloaded_episode_count"] = int(show.downloaded_episode_count)
        data["seasons"] = []
        data["status"] = show_status(show.skipped, show.list_progress_status)
        out.append(PublicShow.model_validate(data))
    return out


def scan_season_video_files(season_dir: Path) -> set[str]:
    """Sync helper: list lowercase video filenames in a season directory.

    Uses ``os.scandir`` so the whole listing is one syscall batch and the
    is-file check reads the cached dirent type — no per-entry ``stat()``,
    which is the expensive part on a NAS spinning disk.
    """
    if _DISK_SCAN_CACHE_TTL > 0:
        key = str(season_dir)
        with _scan_cache_lock:
            hit = _scan_cache.get(key)
        if hit is not None:
            return hit

    names: set[str] = set()
    try:
        with os.scandir(season_dir) as it:
            for entry in it:
                name = entry.name
                dot = name.rfind(".")
                if dot == -1:
                    continue
                if name[dot:].lower() not in VIDEO_EXTENSIONS:
                    continue
                try:
                    if entry.is_file():
                        names.add(name.lower())
                except OSError:
                    continue
    except FileNotFoundError:
        # Cache the empty result too — a missing season dir is stable, no
        # point re-scandir'ing it every list load.
        if _DISK_SCAN_CACHE_TTL > 0:
            with _scan_cache_lock:
                _scan_cache[str(season_dir)] = set()
        return set()
    except OSError as e:
        # Transient (permissions/IO) — don't cache, let the next call retry.
        log.error("Disk scan failed for %s: %s", season_dir, e)
        return set()
    if _DISK_SCAN_CACHE_TTL > 0:
        with _scan_cache_lock:
            _scan_cache[str(season_dir)] = names
    return names


def _has_token(name: str, token: str) -> bool:
    """Whether ``name`` has the episode token, but not of a longer number.

    This runs for each episode and each file of a season, so the cheap test for
    the text comes first.
    """
    return token in name and any(
        not tail[:1].isdigit() for tail in name.split(token)[1:]
    )


def episode_downloaded_from_cache(
    show: Show,
    episode: Episode,
    season_number: SeasonNumber,
    season_files: set[str],
) -> bool:
    """Sync helper: decide download status from precomputed inputs.

    ``episode.episode_files`` is eager-loaded by the Show repository, so
    no DB roundtrip happens here. ``season_files`` is a single per-season
    disk scan shared across every episode in that season.
    """
    if not episode.episode_files:
        return False
    if not season_files:
        return False
    token = f"s{season_number:02d}e{episode.number:02d}"
    if any(_has_token(name, token) for name in season_files):
        return True
    # A file name template does not have to contain the SxxEyy token.
    stems = {
        stem.casefold()
        for row in episode.episode_files
        for stem in episode_file_stem_candidates(
            show,
            season_number=season_number,
            episode_number=episode.number,
            quality=row.quality,
            parts=NameParts.from_row(row),
        )
    }
    return any(Path(name).stem.casefold() in stems for name in season_files)


def show_to_public(
    show: Show,
    *,
    disk_by_season: dict[SeasonId, set[str]],
    include_seasons: bool = True,
) -> PublicShow:
    """Pure transform: Show + pre-scanned disk maps → PublicShow.

    Used by detail and per-show disk-scan paths so season directories are
    scanned once and shared across episodes.
    """
    public_show = PublicShow.model_validate(show)
    public_show.skipped = show.skipped
    public_show.prune_exempt = bool(show.prune_exempt)
    public_seasons: list[PublicSeason] = []

    # Specials (Season 0) are persisted as skipped at add time when specials
    # auto-download is off (see ``add_show``), so the skipped flags below are
    # the single source of truth — a user can mark an individual special
    # wanted and it sticks.
    for season in show.seasons:
        public_season = PublicSeason.model_validate(season)
        season_files = disk_by_season.get(season.id, set())

        for public_episode, episode in zip(
            public_season.episodes, season.episodes, strict=True
        ):
            public_episode.downloaded = episode_downloaded_from_cache(
                show=show,
                episode=episode,
                season_number=season.number,
                season_files=season_files,
            )
            if public_episode.skipped:
                public_episode.status = MediaStatus.skipped
            elif public_episode.downloaded:
                public_episode.status = MediaStatus.downloaded
            else:
                public_episode.status = MediaStatus.wanted

        # Season status: season.skipped is sticky (never auto-changes to downloaded)
        has_episodes = bool(public_season.episodes)
        any_downloaded = any(ep.downloaded for ep in public_season.episodes)
        all_skipped = has_episodes and all(ep.skipped for ep in public_season.episodes)
        all_accounted_for = has_episodes and all(
            ep.downloaded or ep.skipped for ep in public_season.episodes
        )
        public_season.downloaded = has_episodes and any_downloaded and all_accounted_for
        if season.skipped:
            public_season.status = MediaStatus.skipped
        elif not has_episodes:
            public_season.status = MediaStatus.wanted
        elif all_skipped:
            # No episodes wanted — effective skip even if season flag is False
            public_season.status = MediaStatus.skipped
        elif all_accounted_for and any_downloaded:
            public_season.status = MediaStatus.downloaded
        else:
            public_season.status = MediaStatus.wanted
        public_seasons.append(public_season)

    public_show.seasons = public_seasons

    # Aggregate counts over wanted (non-skipped) episodes — matches the
    # frontend's per-show progress badge. Computed from the built tree so it
    # stays consistent with the per-episode ``downloaded`` flags above.
    wanted = 0
    downloaded = 0
    for s in public_seasons:
        for ep in s.episodes:
            if ep.skipped:
                continue
            wanted += 1
            if ep.downloaded:
                downloaded += 1
    public_show.wanted_episode_count = wanted
    public_show.downloaded_episode_count = downloaded
    public_show.status = show_status(
        show.skipped,
        progress_status(
            sum(len(s.episodes) for s in public_seasons), wanted, downloaded
        ),
    )

    if not include_seasons:
        # List path: drop the heavy season/episode tree from the response —
        # the grid only needs the counts above. Detail keeps the full tree.
        public_show.seasons = []

    return public_show


async def get_public_show_by_id(service: ShowService, show: Show) -> PublicShow:
    """
    Get a public show from a Show object.

    :param show: The show object.
    :return: A public show.
    """
    # Scan every season directory in parallel, off the event loop, so the
    # per-episode download check is a pure set lookup instead of a
    # blocking iterdir() per episode.
    season_dirs = await asyncio.to_thread(
        service.season_directories, show, show.seasons
    )
    if season_dirs:
        scanned = await asyncio.gather(
            *(
                asyncio.to_thread(scan_season_video_files, d)
                for d in season_dirs.values()
            )
        )
        disk_by_season: dict[SeasonId, set[str]] = dict(
            zip(season_dirs.keys(), scanned, strict=True)
        )
    else:
        disk_by_season = {}

    return show_to_public(show, disk_by_season=disk_by_season)
