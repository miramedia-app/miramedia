from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from miramedia.config import MiraMediaConfig
from miramedia.database import release_sessions_before_external_io
from miramedia.exceptions import NotFoundError
from miramedia.file_status import ImportOutcome
from miramedia.imports.files import files_matching_stem
from miramedia.movies.schemas import Movie, MovieId
from miramedia.movies.schemas import MovieFile as MovieFileSchema
from miramedia.movies.service import MovieService
from miramedia.naming import (
    episode_file_stem_candidates,
    movie_file_stem_candidates,
)
from miramedia.shows.schemas import Episode, EpisodeId, Season, Show, ShowId
from miramedia.shows.service import ShowService
from miramedia.subtitles.bazarr_client import BazarrClient
from miramedia.subtitles.file_names import (
    SubtitleName,
    belongs_to,
    missing_languages,
    normalize_language,
    parse_subtitle_name,
)
from miramedia.subtitles.schemas import (
    EpisodeSubtitleStatus,
    ShowSubtitleStatus,
    SubtitleFile,
    SubtitleStatus,
)
from miramedia.torrents.parsing import is_video_file
from miramedia.torrents.quality_naming import NameParts
from miramedia.torrents.schemas import Quality

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)


def _bulk_subtitle_scan_concurrency_limit() -> int:
    """Read the bulk subtitle provider fan-out cap from env, default 4."""
    raw = os.getenv("MIRAMEDIA_BULK_SUBTITLE_SCAN_CONCURRENCY", "4")
    try:
        parsed = int(raw)
    except ValueError:
        log.warning(
            "Invalid MIRAMEDIA_BULK_SUBTITLE_SCAN_CONCURRENCY=%r, falling back to 4",
            raw,
        )
        return 4
    return max(1, parsed)


_BULK_SUBTITLE_SCAN_CONCURRENCY = _bulk_subtitle_scan_concurrency_limit()
_BULK_SUBTITLE_SCAN_CHUNK_SIZE = 200

# Maps config field name → subliminal provider registry name
PROVIDER_MAP: dict[str, str] = {
    "gestdown": "gestdown",
    # tvsubtitles is the catalog replacement registered under the same name
    # (subliminal's dead built-in is evicted in miramedia.subtitles.plugins).
    "tvsubtitles": "tvsubtitles",
    "yifysubtitles": "yifysubtitles",
    "subsource": "subsource",
    "opensubtitlescom": "opensubtitlescom",
    "addic7ed": "addic7ed",
    "subdl": "subdl",
    "napiprojekt": "napiprojekt",
    "subtis": "subtis",
    "subtitulamos": "subtitulamos",
    # Keyless plugin providers (LavX/bazarr-provider-catalog), see
    # miramedia.subtitles.plugins.
    "subtitlecat": "subtitlecat",
    "subf2m": "subf2m",
    "isubtitles": "isubtitles",
    "my_subs": "my_subs",
    "embeddedsubtitles": "embeddedsubtitles",
}

# Providers that accept username/password credentials
CREDENTIALED_PROVIDERS = {"opensubtitlescom", "addic7ed"}

# Providers that accept an api_key credential
API_KEY_PROVIDERS = {"subdl", "subsource"}


def _downloaded_movie_ids_sync(
    movies: dict[MovieId, Movie],
    files_by_movie: dict[MovieId, list[MovieFileSchema]],
    get_root: Callable[[Movie], Path],
) -> list[MovieId]:
    """Mirror ``MovieService.is_movie_downloaded`` for many movies in one pass."""
    downloaded: list[MovieId] = []
    for movie_id, movie in movies.items():
        movie_files = files_by_movie.get(movie_id, [])
        if not movie_files:
            continue
        movie_root = get_root(movie)
        if not movie_root.exists():
            continue
        for movie_file in movie_files:
            stems = movie_file_stem_candidates(
                movie, movie_file.quality, NameParts.from_row(movie_file)
            )
            if any(
                is_video_file(path)
                for stem in stems
                for path in files_matching_stem(movie_root, stem)
            ):
                downloaded.append(movie_id)
                break
    return downloaded


async def _filter_downloaded_movie_ids(
    movie_service: MovieService,
    movie_ids: list[MovieId],
) -> list[MovieId]:
    if not movie_ids:
        return []
    movies = await movie_service.movie_repository.get_movies_by_ids(movie_ids)
    if not movies:
        return []
    files_by_movie = await movie_service.movie_repository.get_movie_files_for_movies(
        list(movies.keys())
    )
    return await asyncio.to_thread(
        _downloaded_movie_ids_sync,
        movies,
        files_by_movie,
        movie_service.get_movie_root_path,
    )


async def _enumerate_subtitle_scan_targets(
    show_service: ShowService,
    movie_service: MovieService,
) -> tuple[list[EpisodeId], list[MovieId]]:
    episode_ids = (
        await show_service.show_repository.get_episode_ids_with_imported_files()
    )
    movie_ids = await movie_service.get_all_movie_ids()
    downloaded_movie_ids = await _filter_downloaded_movie_ids(movie_service, movie_ids)
    return episode_ids, downloaded_movie_ids


class SubtitleService:
    def __init__(
        self,
        show_service: ShowService | None = None,
        movie_service: MovieService | None = None,
    ) -> None:
        self.show_service = show_service
        self.movie_service = movie_service

    def _get_config(self) -> MiraMediaConfig:
        return MiraMediaConfig()

    def _desired_languages(self, title: Show | Movie) -> list[str]:
        """The languages of the title. An empty list means the global list."""
        return (
            title.subtitle_languages or self._get_config().subtitles.desired_languages
        )

    async def _release_sessions(self) -> None:
        """Hold no connection during slow disk or network work.

        The show and movie services can have separate sessions.
        """
        sessions = []
        if self.show_service is not None:
            sessions.append(self.show_service.show_repository.db)
        if self.movie_service is not None:
            sessions.append(self.movie_service.movie_repository.db)
        await release_sessions_before_external_io(*sessions)

    # --- Disk scanning ---

    @staticmethod
    def _scan_subtitle_names(directory: Path) -> list[SubtitleName]:
        """List the subtitle files of a directory. Blocks: run it in a thread."""
        if not directory.exists():
            return []
        names = [
            parse_subtitle_name(path.name)
            for path in sorted(directory.iterdir())
            if path.is_file()
        ]
        return [name for name in names if name is not None]

    @staticmethod
    def _match_names(
        file_stems: list[str], names: list[SubtitleName]
    ) -> list[SubtitleName]:
        """Keep the names that belong to a title. The stems have no quality part."""
        return [
            name
            for name in names
            if any(belongs_to(name.video_name, stem) for stem in file_stems)
        ]

    def _find_names(self, directory: Path, file_stems: list[str]) -> list[SubtitleName]:
        return self._match_names(file_stems, self._scan_subtitle_names(directory))

    def _unlink_subtitle_if_candidate(
        self,
        media_dir: Path,
        file_stems: list[str],
        file_name: str,
    ) -> bool:
        """Delete one listed subtitle file. Blocks: run it in a thread.

        ``file_name`` comes from the request. Only a name that the listing of
        this title gives can match, so it cannot leave the directory.
        """
        names = self._find_names(media_dir, file_stems)
        if file_name not in {name.file_name for name in names}:
            log.warning(
                "Rejected subtitle delete: %r is not a file of this title", file_name
            )
            return False

        target = media_dir / file_name
        if target.is_symlink():
            log.warning("Rejected subtitle delete on symlink: %s", target)
            return False
        try:
            target.unlink()
        except FileNotFoundError:
            return False
        return True

    async def _load_episode(
        self, episode_id: EpisodeId
    ) -> tuple[Episode, Season, Show]:
        episode = await self.show_service.get_episode(episode_id=episode_id)
        season = await self.show_service.get_season_by_episode(episode_id=episode_id)
        show = await self.show_service.show_repository.get_show_by_season_id(
            season_id=season.id
        )
        return episode, season, show

    async def _episode_location(
        self, episode: Episode, season: Season, show: Show
    ) -> tuple[Path, list[str]]:
        """Give the season directory and the stems of an episode without a quality."""
        season_dir = await asyncio.to_thread(
            self.show_service.get_root_season_directory,
            show=show,
            season_number=season.number,
        )
        return season_dir, self._episode_stems(show, season, episode)

    @staticmethod
    def _episode_stems(show: Show, season: Season, episode: Episode) -> list[str]:
        return episode_file_stem_candidates(
            show,
            season_number=season.number,
            episode_number=episode.number,
            quality=Quality.unknown,
            parts=NameParts(),
        )

    async def _movie_location(self, movie: Movie) -> tuple[Path, list[str]]:
        movie_root = await asyncio.to_thread(
            self.movie_service.get_movie_root_path, movie=movie
        )
        return movie_root, movie_file_stem_candidates(
            movie, Quality.unknown, NameParts()
        )

    @staticmethod
    def _status(
        media_type: str,
        media_id: uuid.UUID,
        desired: list[str],
        names: list[SubtitleName],
    ) -> SubtitleStatus:
        return SubtitleStatus(
            media_type=media_type,
            media_id=media_id,
            desired_languages=desired,
            available_languages=sorted({n.language for n in names if not n.forced}),
            missing_languages=missing_languages(desired, names),
        )

    async def get_episode_subtitle_status(
        self, episode_id: EpisodeId
    ) -> SubtitleStatus:
        """Get subtitle status for a specific episode."""
        episode, season, show = await self._load_episode(episode_id)
        return await self._episode_status(episode, season, show)

    async def _episode_status(
        self, episode: Episode, season: Season, show: Show
    ) -> SubtitleStatus:
        season_dir, file_stems = await self._episode_location(episode, season, show)
        names = await asyncio.to_thread(self._find_names, season_dir, file_stems)
        return self._status("episode", episode.id, self._desired_languages(show), names)

    async def get_show_subtitle_status(
        self,
        show_id: ShowId,
        season_number: int | None = None,
        episode_number: int | None = None,
    ) -> ShowSubtitleStatus:
        """Subtitle status for every episode of a show.

        Optionally filtered to a single season and/or episode number. One call
        replaces per-episode status fetches. Disk scans are batched per season
        (one for video files + one for subtitles) and dispatched concurrently
        so the dashboard doesn't pay per-episode iterdir cost.
        """
        show = await self.show_service.get_show_by_id(show_id=show_id)
        desired = self._desired_languages(show)

        seasons_in_scope = [
            s
            for s in show.seasons
            if season_number is None or s.number == season_number
        ]
        season_dirs = await asyncio.to_thread(
            self.show_service.season_directories, show, seasons_in_scope
        )
        # One iterdir per season for videos + one for subtitle files, all run
        # off the event loop in parallel.
        scans = await asyncio.gather(
            *(
                asyncio.gather(
                    asyncio.to_thread(ShowService._scan_season_video_files, d),
                    asyncio.to_thread(self._scan_subtitle_names, d),
                )
                for d in season_dirs.values()
            )
        )
        season_video_files = {
            sid: vids for sid, (vids, _) in zip(season_dirs.keys(), scans, strict=True)
        }
        season_subtitle_files = {
            sid: subs for sid, (_, subs) in zip(season_dirs.keys(), scans, strict=True)
        }

        episodes_out: list[EpisodeSubtitleStatus] = []
        for season in seasons_in_scope:
            sub_files = season_subtitle_files.get(season.id, [])
            video_set = season_video_files.get(season.id, set())
            for episode in season.episodes:
                if episode_number is not None and episode.number != episode_number:
                    continue
                names = self._match_names(
                    self._episode_stems(show, season, episode), sub_files
                )
                downloaded = ShowService._episode_downloaded_from_cache(
                    show=show,
                    episode=episode,
                    season_number=season.number,
                    season_files=video_set,
                )
                episodes_out.append(
                    EpisodeSubtitleStatus(
                        episode_id=episode.id,
                        season_id=season.id,
                        season_number=season.number,
                        episode_number=episode.number,
                        title=episode.title,
                        downloaded=downloaded,
                        status=self._status("episode", episode.id, desired, names),
                    )
                )

        return ShowSubtitleStatus(
            show_id=show_id, desired_languages=desired, episodes=episodes_out
        )

    async def get_movie_subtitle_status(self, movie_id: MovieId) -> SubtitleStatus:
        """Get subtitle status for a specific movie."""
        movie = await self.movie_service.get_movie_by_id(movie_id=movie_id)
        return await self._movie_status(movie)

    async def _movie_status(self, movie: Movie) -> SubtitleStatus:
        movie_root, file_stems = await self._movie_location(movie)
        names = await asyncio.to_thread(self._find_names, movie_root, file_stems)
        return self._status("movie", movie.id, self._desired_languages(movie), names)

    async def get_episode_subtitle_files(
        self, episode_id: EpisodeId
    ) -> list[SubtitleFile]:
        """List all subtitle files for an episode."""
        season_dir, file_stems = await self._episode_location(
            *await self._load_episode(episode_id)
        )
        names = await asyncio.to_thread(self._find_names, season_dir, file_stems)
        return [SubtitleFile.from_name(name) for name in names]

    async def get_show_subtitle_files(
        self, show_id: ShowId
    ) -> dict[str, list[SubtitleFile]]:
        """Subtitle files for every episode of a show, keyed by episode id.

        One call replaces the per-episode ``/files`` fan-out. Disk is scanned
        once per season (off the event loop, in parallel) and matched per
        episode from that cache. Episodes with no subtitle files are omitted.
        """
        show = await self.show_service.get_show_by_id(show_id=show_id)

        season_dirs = await asyncio.to_thread(
            self.show_service.season_directories, show, show.seasons
        )
        scans = await asyncio.gather(
            *(
                asyncio.to_thread(self._scan_subtitle_names, d)
                for d in season_dirs.values()
            )
        )
        season_subtitle_files = dict(zip(season_dirs.keys(), scans, strict=True))

        out: dict[str, list[SubtitleFile]] = {}
        for season in show.seasons:
            sub_files = season_subtitle_files.get(season.id, [])
            if not sub_files:
                continue
            for episode in season.episodes:
                names = self._match_names(
                    self._episode_stems(show, season, episode), sub_files
                )
                if names:
                    out[str(episode.id)] = [
                        SubtitleFile.from_name(name) for name in names
                    ]
        return out

    async def delete_episode_subtitle_file(
        self, episode_id: EpisodeId, file_name: str
    ) -> None:
        """Delete a specific subtitle file for an episode."""
        episode, season, show = await self._load_episode(episode_id)
        await self._release_sessions()
        await self._delete_file(
            *await self._episode_location(episode, season, show), file_name
        )

    async def get_movie_subtitle_files(self, movie_id: MovieId) -> list[SubtitleFile]:
        """List all subtitle files for a movie."""
        movie = await self.movie_service.get_movie_by_id(movie_id=movie_id)
        movie_root, file_stems = await self._movie_location(movie)
        names = await asyncio.to_thread(self._find_names, movie_root, file_stems)
        return [SubtitleFile.from_name(name) for name in names]

    async def delete_movie_subtitle_file(
        self, movie_id: MovieId, file_name: str
    ) -> None:
        """Delete a specific subtitle file for a movie."""
        movie = await self.movie_service.get_movie_by_id(movie_id=movie_id)
        await self._release_sessions()
        await self._delete_file(*await self._movie_location(movie), file_name)

    async def _delete_file(
        self, directory: Path, file_stems: list[str], file_name: str
    ) -> None:
        deleted = await asyncio.to_thread(
            self._unlink_subtitle_if_candidate, directory, file_stems, file_name
        )
        if not deleted:
            msg = "Subtitle file not found"
            raise NotFoundError(msg)
        log.info("Deleted subtitle file: %s", directory / file_name)

    # --- Native subtitle search (subliminal) ---

    async def search_episode_subtitles(self, episode_id: EpisodeId) -> list[str]:
        """Search and download missing subtitles for an episode using subliminal.

        The database reads come first. The sessions are released before the
        provider search, because it can take minutes. A bulk scan must use a
        fresh ``bg_subtitle_service()`` for each item.
        """
        config = self._get_config()
        if not config.subtitles.native.enabled:
            log.warning("Native subtitle search is disabled")
            return []

        episode, season, show = await self._load_episode(episode_id)
        status = await self._episode_status(episode, season, show)
        if not status.missing_languages:
            log.debug("No missing subtitles for episode %s", episode_id)
            return []

        season_dir, file_stems = await self._episode_location(episode, season, show)
        video_path = await self._resolve_episode_video_for_subtitles(
            episode_id, season_dir=season_dir, file_stems=file_stems
        )
        if not video_path:
            return []

        await self._release_sessions()
        return await asyncio.to_thread(
            self._download_subtitles_subliminal,
            video_path,
            status.missing_languages,
            config,
            year=show.year,
            series_imdb_id=show.imdb_id,
        )

    async def search_movie_subtitles(self, movie_id: MovieId) -> list[str]:
        """Search and download missing subtitles for a movie using subliminal."""
        config = self._get_config()
        if not config.subtitles.native.enabled:
            log.warning("Native subtitle search is disabled")
            return []

        movie = await self.movie_service.get_movie_by_id(movie_id=movie_id)
        status = await self._movie_status(movie)
        if not status.missing_languages:
            log.debug("No missing subtitles for movie %s", movie_id)
            return []

        movie_root, file_stems = await self._movie_location(movie)
        await self._release_sessions()
        video_path = await asyncio.to_thread(
            self._find_first_video_file, movie_root, file_stems
        )
        if not video_path:
            log.debug("No video file found for movie %s", movie_id)
            return []

        return await asyncio.to_thread(
            self._download_subtitles_subliminal,
            video_path,
            status.missing_languages,
            config,
            year=movie.year,
            imdb_id=movie.imdb_id,
        )

    def _download_subtitles_subliminal(
        self,
        video_path: Path,
        languages: list[str],
        config: MiraMediaConfig,
        *,
        year: int | None = None,
        imdb_id: str | None = None,
        series_imdb_id: str | None = None,
    ) -> list[str]:
        """Use subliminal to download subtitles. Returns list of downloaded language codes."""
        try:
            import subliminal
            from babelfish import Language

            # Registers keyless plugin providers (subtitlecat, subf2m,
            # isubtitles, my_subs, tvsubtitles, embeddedsubtitles) — see
            # miramedia.subtitles.plugins.
            import miramedia.subtitles.plugins

            # Registers custom providers (yifysubtitles, subdl, subsource)
            import miramedia.subtitles.providers  # noqa: F401

            # Configure subliminal's cache region if not already done.
            # Required by providers that use dogpile.cache (tvsubtitles,
            # addic7ed, opensubtitlescom, subtitulamos, yifysubtitles).
            if not subliminal.region.is_configured:
                subliminal.region.configure("dogpile.cache.memory")
        except ImportError:
            log.exception(
                "subliminal or babelfish not installed. "
                "Install with: pip install subliminal"
            )
            return []

        lang_set = set()
        for lang_code in languages:
            try:
                lang_set.add(
                    Language.fromietf(normalize_language(lang_code) or lang_code)
                )
            except Exception:  # noqa: BLE001
                log.warning("Invalid language code: %s", lang_code)

        if not lang_set:
            return []

        try:
            video = subliminal.scan_video(str(video_path))
        except Exception:
            log.exception("Failed to scan video: %s", video_path)
            return []

        # Enrich video with database metadata for better provider matching
        if year and not video.year:
            video.year = year
        # subliminal 2.8 stores IMDb ids on ``external_ids``, not as attributes.
        external_ids = video.external_ids
        if imdb_id and not external_ids.get("imdb_id"):
            external_ids["imdb_id"] = imdb_id
        if series_imdb_id and not external_ids.get("series_imdb_id"):
            external_ids["series_imdb_id"] = series_imdb_id

        # Build provider list dynamically from config
        providers: list[str] = []
        provider_configs: dict[str, dict[str, str]] = {}
        native_config = config.subtitles.native

        for config_name, subliminal_name in PROVIDER_MAP.items():
            prov_config = getattr(native_config, config_name, None)
            if prov_config is None or not prov_config.enabled:
                continue
            # API key providers need a key to function
            if config_name in API_KEY_PROVIDERS:
                if not prov_config.api_key:
                    continue
                provider_configs[subliminal_name] = {
                    "api_key": prov_config.api_key,
                }
            if config_name in CREDENTIALED_PROVIDERS:
                if not (prov_config.username and prov_config.password):
                    continue
                provider_configs[subliminal_name] = {
                    "username": prov_config.username,
                    "password": prov_config.password,
                }
            providers.append(subliminal_name)

        if not providers:
            log.warning("No subtitle providers enabled")
            return []

        log.info("Searching subtitles with providers: %s", providers)

        try:
            subtitles = subliminal.download_best_subtitles(
                {video},
                lang_set,
                providers=providers,
                provider_configs=provider_configs,
            )
        except Exception:
            log.exception("Failed to search/download subtitles")
            return []

        if not subtitles.get(video):
            # Retry with relaxed metadata (no year) for broader results
            log.info(
                "No subtitles found for %s with full metadata, retrying without year",
                video_path.name,
            )
            original_year = video.year
            video.year = None
            try:
                subtitles = subliminal.download_best_subtitles(
                    {video},
                    lang_set,
                    providers=providers,
                    provider_configs=provider_configs,
                )
            except Exception:
                log.exception("Failed to search/download subtitles (relaxed retry)")
                return []
            finally:
                video.year = original_year

        if not subtitles.get(video):
            log.info("No subtitles found for %s", video_path.name)
            return []

        try:
            for subtitle in subtitles[video]:
                # Text that has no known encoding stays as it is.
                subtitle.reencode()
            subliminal.save_subtitles(video, subtitles[video])
        except Exception:
            log.exception("Failed to save subtitles")
            return []

        downloaded = [str(sub.language) for sub in subtitles[video]]
        log.info(
            "Downloaded %s subtitle(s) for %s: %s",
            len(downloaded),
            video_path.name,
            downloaded,
        )
        return downloaded

    def _find_video_file(self, directory: Path, file_stem: str) -> Path | None:
        """Find the video with this stem, or with this stem and a quality suffix."""
        if not directory.exists():
            return None
        stem = file_stem.casefold()
        matches = [
            path
            for path in directory.iterdir()
            if is_video_file(path)
            and belongs_to(path.stem, file_stem)
            and path.is_file()
        ]
        return min(
            matches,
            key=lambda path: (path.stem.casefold() != stem, path.name),
            default=None,
        )

    async def _resolve_episode_video_for_subtitles(
        self,
        episode_id: EpisodeId,
        *,
        season_dir: Path,
        file_stems: list[str],
    ) -> Path | None:
        """Prefer the imported library file path; fall back to stem search.

        Missing-on-disk is a skip, not a warning: bulk scans retry the same
        episodes every interval and would otherwise flood logs.
        """
        if self.show_service is not None:
            files = (
                await self.show_service.show_repository.get_episode_files_by_episode_id(
                    episode_id
                )
            )
            imported = [
                row for row in files if row.import_status == ImportOutcome.imported
            ]
            for row in imported:
                resolved = await self.show_service.resolve_episode_file_path(row)
                if resolved is not None:
                    return resolved

        video_path = await asyncio.to_thread(
            self._find_first_video_file, season_dir, file_stems
        )
        if video_path is None:
            log.debug("No video file found for episode %s", episode_id)
        return video_path

    def _find_first_video_file(
        self, directory: Path, file_stems: list[str]
    ) -> Path | None:
        for stem in file_stems:
            match = self._find_video_file(directory, stem)
            if match is not None:
                return match
        return None

    # --- Bulk scanning ---

    async def scan_all_missing_subtitles(self) -> None:
        """Scan all media for missing subtitles and download them.

        The list of items comes from one short session. Each item then gets its
        own ``bg_subtitle_service()``, so no connection waits for a provider.
        """
        from miramedia.background_services import bg_subtitle_service

        config = self._get_config()
        if not config.subtitles.enabled or not config.subtitles.native.enabled:
            return

        log.info("Starting bulk subtitle scan")

        episode_targets: list[EpisodeId] = []
        movie_targets: list[MovieId] = []
        try:
            async with bg_subtitle_service() as svc:
                if svc.show_service is None or svc.movie_service is None:
                    log.error("Bulk subtitle scan missing show/movie services")
                    return
                episode_targets, movie_targets = await _enumerate_subtitle_scan_targets(
                    svc.show_service,
                    svc.movie_service,
                )
        except Exception:
            log.exception("Failed to enumerate subtitle scan targets")
            return

        sem = asyncio.Semaphore(_BULK_SUBTITLE_SCAN_CONCURRENCY)

        async def _scan_episode(episode_id: EpisodeId) -> None:
            try:
                async with sem, bg_subtitle_service() as svc:
                    await svc.search_episode_subtitles(episode_id)
            except NotFoundError:
                log.debug("Episode %s was deleted during the scan", episode_id)
            except Exception:
                log.exception("Failed to scan subtitles for episode %s", episode_id)

        async def _scan_movie(movie_id: MovieId) -> None:
            try:
                async with sem, bg_subtitle_service() as svc:
                    await svc.search_movie_subtitles(movie_id)
            except NotFoundError:
                log.debug("Movie %s was deleted during the scan", movie_id)
            except Exception:
                log.exception("Failed to scan subtitles for movie %s", movie_id)

        for offset in range(0, len(episode_targets), _BULK_SUBTITLE_SCAN_CHUNK_SIZE):
            chunk = episode_targets[offset : offset + _BULK_SUBTITLE_SCAN_CHUNK_SIZE]
            await asyncio.gather(*(_scan_episode(episode_id) for episode_id in chunk))
        for offset in range(0, len(movie_targets), _BULK_SUBTITLE_SCAN_CHUNK_SIZE):
            chunk = movie_targets[offset : offset + _BULK_SUBTITLE_SCAN_CHUNK_SIZE]
            await asyncio.gather(*(_scan_movie(movie_id) for movie_id in chunk))

        log.info("Finished bulk subtitle scan")

    # --- Bazarr integration ---

    async def notify_bazarr_episode_imported(
        self,
        db: AsyncSession,
        episode_file_uuid: uuid.UUID,
        episode_uuid: EpisodeId,
    ) -> None:
        """Push Bazarr's Sonarr webhook after a single episode file import."""
        await self.notify_bazarr_episodes_imported(
            db, [(episode_file_uuid, episode_uuid)]
        )

    async def notify_bazarr_episodes_imported(
        self,
        db: AsyncSession,
        pairs: Sequence[tuple[uuid.UUID, EpisodeId]],
    ) -> None:
        """Push Bazarr's Sonarr webhook for a batch of imported episode files.

        Sonarr's ``Download`` webhook carries lists, so a season pack is one
        POST rather than one per file. No-op when Bazarr is disabled or the
        batch is empty. Never raises — Bazarr's periodic sync is the backstop
        when the webhook fails.
        """
        config = self._get_config()
        if not config.subtitles.bazarr.enabled or not pairs:
            return

        try:
            from miramedia.subtitles.arr_ids import get_or_create_arr_ids

            file_uuids = [file_uuid for file_uuid, _ in pairs]
            episode_uuids = [episode_uuid for _, episode_uuid in pairs]
            file_map = await get_or_create_arr_ids(db, "episode_file", file_uuids)
            episode_map = await get_or_create_arr_ids(db, "episode", episode_uuids)
            file_arr_ids = [file_map[u] for u in file_uuids if u in file_map]
            episode_arr_ids = [
                episode_map[u] for u in episode_uuids if u in episode_map
            ]
            if not file_arr_ids or not episode_arr_ids:
                log.warning(
                    "Bazarr episode notify skipped: arr id mapping missing for %s",
                    file_uuids,
                )
                return

            await release_sessions_before_external_io(db)

            with BazarrClient(
                url=config.subtitles.bazarr.url,
                api_key=config.subtitles.bazarr.api_key,
            ) as client:
                ok = await asyncio.to_thread(
                    client.notify_episode_files_imported,
                    file_arr_ids,
                    episode_arr_ids,
                )
            if not ok:
                log.warning(
                    "Bazarr episode import notify failed for files %s",
                    file_uuids,
                )
        except Exception:
            log.warning(
                "Bazarr episode import notify failed for files %s",
                [file_uuid for file_uuid, _ in pairs],
                exc_info=True,
            )

    async def notify_bazarr_movie_imported(
        self,
        db: AsyncSession,
        movie_file_uuid: uuid.UUID,
        movie_uuid: MovieId,
    ) -> None:
        """Push Bazarr's Radarr webhook after a movie file import.

        No-op when Bazarr is disabled. Never raises — Bazarr's periodic sync
        is the backstop when the webhook fails.
        """
        config = self._get_config()
        if not config.subtitles.bazarr.enabled:
            return

        try:
            from miramedia.subtitles.arr_ids import get_or_create_arr_ids

            file_map = await get_or_create_arr_ids(db, "movie_file", [movie_file_uuid])
            movie_map = await get_or_create_arr_ids(db, "movie", [movie_uuid])
            movie_file_arr_id = file_map.get(movie_file_uuid)
            movie_arr_id = movie_map.get(movie_uuid)
            if movie_file_arr_id is None or movie_arr_id is None:
                log.warning(
                    "Bazarr movie notify skipped: arr id mapping missing for %s",
                    movie_file_uuid,
                )
                return

            await release_sessions_before_external_io(db)

            with BazarrClient(
                url=config.subtitles.bazarr.url,
                api_key=config.subtitles.bazarr.api_key,
            ) as client:
                ok = await asyncio.to_thread(
                    client.notify_movie_file_imported,
                    movie_file_arr_id,
                    movie_arr_id,
                )
            if not ok:
                log.warning(
                    "Bazarr movie import notify failed for file %s",
                    movie_file_uuid,
                )
        except Exception:
            log.warning(
                "Bazarr movie import notify failed for file %s",
                movie_file_uuid,
                exc_info=True,
            )
