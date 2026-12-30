import asyncio
from collections.abc import Callable, Collection, Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, cast, overload
from uuid import UUID

from sqlalchemy import ColumnElement

from miramedia import media_state
from miramedia.config import LibraryItem, MiraMediaConfig
from miramedia.core.schemas import LibraryMoveResult
from miramedia.disk_scan import (
    invalidate_disk_scan_cache,
)
from miramedia.exceptions import (
    NotFoundError,
)
from miramedia.file_status import ImportOutcome
from miramedia.imports.files import (
    delete_files_matching_stems,
)
from miramedia.imports.single_file import FileOwner, import_single_file
from miramedia.imports.source_folder import hide_imported_folder
from miramedia.indexers.catalog import finalize_results
from miramedia.indexers.release_filters import ReleaseFilter
from miramedia.indexers.schemas import (
    IndexerQueryResult,
    IndexerQueryResultId,
)
from miramedia.indexers.scoring import evaluate_indexer_query_results
from miramedia.indexers.scoring_observer import ScoringDecisionObserver
from miramedia.indexers.service import IndexerService
from miramedia.media_mutation_lock import (
    FOLDER_IMPORT_LOCK_WAIT_SECONDS,
    MediaTarget,
    import_media_files,
)
from miramedia.media_service import (
    BgMediaSessionProtocol,
    MediaFileRowProtocol,
    MediaService,
)
from miramedia.metadata.backends.generic import AbstractMetadataProvider
from miramedia.metadata.schemas import MetaDataProviderSearchResult
from miramedia.naming import (
    episode_file_stem,
    episode_file_stem_candidates,
    find_season_directory,
    show_folder_name,
    show_folder_names,
)
from miramedia.notifications.service import NotificationService
from miramedia.shows import files, library_import, log, metadata_update, public
from miramedia.shows.repository import ShowMatchCandidate, ShowRepository
from miramedia.shows.schemas import (
    Episode,
    EpisodeFile,
    EpisodeId,
    EpisodeIntegrityContext,
    PublicEpisodeFile,
    PublicShow,
    Season,
    SeasonId,
    Show,
    ShowId,
)
from miramedia.torrents.integrity import (
    resolve_episode_file_path_in_memory,
)
from miramedia.torrents.parsing import (
    match_subtitle_file,
)
from miramedia.torrents.schemas import (
    MediaType,
    Quality,
    RichTorrent,
    Torrent,
    TorrentId,
)
from miramedia.torrents.service import TorrentService


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def filter_results_to_episode(
    torrents: list[IndexerQueryResult],
    season_number: int,
    episode_number: int,
) -> list[IndexerQueryResult]:
    return [
        t
        for t in torrents
        if (episode_number in t.episode and season_number in t.season)
        or (not t.episode and season_number in t.season)
    ]


def filter_results_to_season(
    torrents: list[IndexerQueryResult],
    season_number: int,
) -> list[IndexerQueryResult]:
    return [t for t in torrents if season_number in t.season]


class ShowService(MediaService[Show, ShowId]):
    def __init__(
        self,
        show_repository: ShowRepository,
        torrent_service: TorrentService,
        indexer_service: IndexerService,
        notification_service: NotificationService,
    ) -> None:
        self.show_repository = show_repository
        self.torrent_service = torrent_service
        self.indexer_service = indexer_service
        self.notification_service = notification_service

    @property
    def media_repository(self) -> ShowRepository:
        return self.show_repository

    async def _update_media_attributes(
        self, media_id: ShowId, **kwargs: object
    ) -> tuple[Show, object]:
        return await self.show_repository.update_show_attributes(
            show_id=media_id, **kwargs
        )

    def _media_id(self, media: Show) -> ShowId:
        return media.id

    def _configured_libraries(self) -> list[LibraryItem]:
        return MiraMediaConfig().misc.show_libraries

    def _default_media_directory(self) -> Path:
        return MiraMediaConfig().misc.show_directory

    def _media_library_name(self, media: Show) -> str | None:
        return media.library

    def _warn_library_not_found(self, media: Show) -> None:
        log.warning(
            "Library '%s' for show '%s' not found in configured show_libraries, falling back to default show directory.",
            media.library,
            media.name,
        )

    def _folder_name(self, media: Show) -> str:
        return show_folder_name(media)

    def _folder_names(self, media: Show) -> list[str]:
        return show_folder_names(media)

    async def _native_imdb_index(self) -> dict[str, ShowId]:
        return await self.show_repository.native_imdb_index()

    def _provider_imdb_lookup(
        self, provider: AbstractMetadataProvider, external_id: str
    ) -> str | None:
        return provider.get_show_imdb_id(external_id)

    async def _existing_by_identifiers(
        self, imdb_ids: list[str], provider_keys: list[tuple[str, str]]
    ) -> list[tuple[str | None, str, str, ShowId]]:
        return await self.show_repository.shows_existing_by_identifiers(
            imdb_ids, provider_keys
        )

    def _valid_library_names(self) -> set[str]:
        misc_config = MiraMediaConfig().misc
        return {"Default", *(lib.name for lib in misc_config.show_libraries)}

    def _unknown_library_message(self, target_library: str) -> str:
        return f"Unknown show library '{target_library}'"

    async def _set_media_library(self, media_id: ShowId, library: str) -> None:
        await self.show_repository.set_show_library(show_id=media_id, library=library)

    def _move_library_log_label(self) -> str:
        return "move_show_library"

    async def _get_orphaned_failed_files(self) -> list[MediaFileRowProtocol]:
        files = await self.show_repository.get_orphaned_failed_episode_files()
        return cast(list[MediaFileRowProtocol], files)

    async def _resolve_media_file_path(
        self, file_row: MediaFileRowProtocol
    ) -> Path | None:
        return await self.resolve_episode_file_path(cast(EpisodeFile, file_row))

    async def _update_media_file_import_status(
        self, file_id: UUID, status: ImportOutcome, error: str | None
    ) -> None:
        await self.show_repository.update_episode_file_import_status(
            file_id=file_id, status=status, error=error
        )

    def _reconcile_orphan_log_noun(self) -> str:
        return "episode"

    def _bg_service(self) -> AbstractAsyncContextManager["ShowService"]:
        from miramedia.background_services import bg_show_service

        return bg_show_service()

    async def _iter_torrent_import_files(
        self, svc: BgMediaSessionProtocol, torrent_id: TorrentId
    ) -> list[MediaFileRowProtocol]:
        show_svc = cast(ShowService, svc)
        files = await show_svc.torrent_service.torrent_repository.get_episode_files_of_torrent(
            torrent_id=torrent_id
        )
        return cast(list[MediaFileRowProtocol], files)

    async def _stamp_file_import_failed(
        self, svc: BgMediaSessionProtocol, file_id: UUID, error: str
    ) -> None:
        show_svc = cast(ShowService, svc)
        await show_svc.show_repository.update_episode_file_import_status(
            file_id=file_id, status=ImportOutcome.failed_io, error=error
        )

    async def _get_media_of_torrent(
        self, svc: BgMediaSessionProtocol, torrent: Torrent
    ) -> Show | None:
        show_svc = cast(ShowService, svc)
        return await show_svc.torrent_service.get_show_of_torrent(torrent=torrent)

    async def _import_media_from_torrent(
        self, svc: BgMediaSessionProtocol, torrent: Torrent, media: Show
    ) -> None:
        show_svc = cast(ShowService, svc)
        await show_svc.import_show_from_torrent(torrent=torrent, show=media)

    def _import_all_success_log(self, count: int) -> None:
        log.info("Imported %d show torrent(s)", count)

    def _log_import_all_failure(
        self, torrent_title: str, media: Show | None, exc: BaseException
    ) -> None:
        show_name = media.name if media is not None else "<unknown>"
        log.error(
            "Error importing torrent %s for show %s: %s",
            torrent_title,
            show_name,
            exc,
            exc_info=True,
        )

    def _invalidate_disk_scan_cache(self) -> None:
        invalidate_disk_scan_cache()

    async def _refresh_update_metadata(
        self,
        media: Show,
        metadata_provider: AbstractMetadataProvider,
        *,
        fresh_data: Show | None = None,
    ) -> Show | None:
        return await self.update_show_metadata(
            db_show=media,
            metadata_provider=metadata_provider,
            fresh_show_data=fresh_data,
        )

    def _metadata_by_imdb(
        self, provider: AbstractMetadataProvider, imdb_id: str
    ) -> Show | None:
        return provider.get_show_metadata_by_imdb(imdb_id)

    def _search_provider(
        self, provider: AbstractMetadataProvider, query: str
    ) -> list[MetaDataProviderSearchResult]:
        return provider.search_show(query)

    def _fetch_metadata(
        self, provider: AbstractMetadataProvider, external_id: str
    ) -> Show | None:
        return provider.get_show_metadata(external_id)

    def _refresh_not_found_message(self, media: Show) -> str:
        return (
            f"Cannot refresh metadata: {media.metadata_provider} provider is not "
            "enabled and could not find a matching show on any enabled provider."
        )

    def _torrent_media_type(self) -> MediaType:
        return MediaType.show

    def _torrent_repository_kwargs(self) -> dict[str, object]:
        return {"show_repository": self.show_repository}

    async def add_show(
        self,
        external_id: str,
        metadata_provider: AbstractMetadataProvider,
        language: str | None = None,
    ) -> Show:
        """Persist a show row + poster.

        Does NOT trigger auto-download — callers that want it must run
        ``_try_auto_download_show_id_impl(saved.id)`` AFTER the surrounding
        ``bg_show_service`` session has closed. Doing it inline would pin
        the add session through the slow indexer fan-out (cloudflare bypass
        + parallel HTTP across sites), risking
        ``InterfaceError: connection is closed`` from
        ``idle_in_transaction_session_timeout`` plus a
        ``PendingRollbackError`` on the bg-session commit that follows.
        """
        show_with_metadata = await asyncio.to_thread(
            partial(
                metadata_provider.get_show_metadata,
                show_id=external_id,
                language=language,
            )
        )
        # Prevent duplicates across providers by checking imdb_id
        if show_with_metadata.imdb_id:
            await self.show_repository.lock_title(show_with_metadata.imdb_id)
            existing = await self.show_repository.show_exists_by_imdb_id(
                show_with_metadata.imdb_id
            )
            if existing:
                return await self.show_repository.get_show_by_id(show_id=existing.id)
        # Specials (Season 0) are persisted as skipped on add unless specials
        # auto-download is enabled — so the skipped flag is the single source of
        # truth (a user can later mark an individual special wanted and it
        # sticks). See _show_to_public for the display side.
        if not MiraMediaConfig().misc.download_specials:
            for season in show_with_metadata.seasons:
                if season.number == 0:
                    season.skipped = True
                    for episode in season.episodes:
                        episode.skipped = True
        saved_show = await self.show_repository.save_show(show=show_with_metadata)
        await media_state.refresh_media_state(
            self.show_repository.db, show_id=saved_show.id
        )
        log.info(
            "Added show %s (%s) [id=%s, provider=%s]",
            saved_show.name,
            saved_show.year,
            saved_show.id,
            metadata_provider.name,
        )
        from miramedia.database import release_session_before_external_io

        await release_session_before_external_io(self.show_repository.db)
        try:
            await asyncio.to_thread(
                partial(metadata_provider.download_show_poster_image, show=saved_show)
            )
        except Exception:  # noqa: BLE001
            log.warning(
                "Failed to download poster for show: %s",
                saved_show.name,
                exc_info=True,
            )

        return saved_show

    async def get_total_downloaded_episoded_count(self) -> int:
        """
        Get total number of downloaded episodes.
        """

        return await self.show_repository.get_total_downloaded_episodes_count()

    async def set_show_library(self, show: Show, library: str) -> None:
        """Change only the library name. The files stay where they are."""
        self.check_library_name(library)
        await self._set_media_library(show.id, library)

    async def delete_show(
        self,
        show: Show,
        delete_files_on_disk: bool = False,
    ) -> None:
        return await files.delete_show(self, show, delete_files_on_disk)

    async def delete_episode_file(
        self,
        file_id: UUID,
        delete_from_disk: bool = True,
        block_source: bool = False,
        *,
        remove_files: Callable[[Path, Iterable[str]], None] = (
            delete_files_matching_stems
        ),
    ) -> None:
        return await files.delete_episode_file(
            self, file_id, delete_from_disk, block_source, remove_files=remove_files
        )

    async def delete_season_files(
        self,
        season: Season,
        delete_from_disk: bool = True,
    ) -> None:
        return await files.delete_season_files(self, season, delete_from_disk)

    async def get_public_episode_files_by_season_id(
        self, season: Season
    ) -> list[PublicEpisodeFile]:
        return await files.get_public_episode_files_by_season_id(self, season)

    async def get_public_episode_files_by_season_ids(
        self,
        season_ids: list[SeasonId],
        *,
        show_id: ShowId | None = None,
    ) -> tuple[dict[SeasonId, list[PublicEpisodeFile]], dict[SeasonId, str]]:
        return await files.get_public_episode_files_by_season_ids(
            self, season_ids, show_id=show_id
        )

    @overload
    async def check_if_show_exists(
        self, *, external_id: str, metadata_provider: str
    ) -> bool:
        """
        Check if a show exists in the database.

        :param external_id: The provider's ID of the show.
        :param metadata_provider: The metadata provider.
        :return: True if the show exists, False otherwise.
        """

    @overload
    async def check_if_show_exists(self, *, show_id: ShowId) -> bool:
        """
        Check if a show exists in the database.

        :param show_id: The ID of the show.
        :return: True if the show exists, False otherwise.
        """

    async def check_if_show_exists(
        self, *, external_id=None, metadata_provider=None, show_id=None
    ) -> bool:
        if not (external_id is None or metadata_provider is None):
            try:
                await self.show_repository.get_show_by_external_id(
                    external_id=external_id, metadata_provider=metadata_provider
                )
            except NotFoundError:
                return False
        elif show_id is not None:
            try:
                await self.show_repository.get_show_by_id(show_id=show_id)
            except NotFoundError:
                return False
        else:
            msg = "Use one of the provided overloads for this function!"
            raise ValueError(msg)

        return True

    async def get_all_available_torrents_for_a_season(
        self,
        season_number: int,
        show_id: ShowId,
        search_query_override: str | None = None,
        *,
        observer: ScoringDecisionObserver | None = None,
        local_filter: ReleaseFilter | None = None,
    ) -> list[IndexerQueryResult]:
        """
        Get all available torrents for a given season.

        :param season_number: The number of the season.
        :param show_id: The ID of the show.
        :param search_query_override: Optional override for the search query.
        :param observer: Evaluator trace.
        :return: A list of indexer query results.
        """
        from miramedia.database import release_session_before_external_io

        show = await self.show_repository.get_show_by_id(show_id=show_id)

        if search_query_override:
            await release_session_before_external_io(self.show_repository.db)
            torrents = await self.indexer_service.search(
                query=search_query_override, is_tv=True
            )
            quality_allowed, codec_allowed = self._get_effective_preferences(show)
            scored = evaluate_indexer_query_results(
                is_tv=True,
                query_results=torrents,
                media=show,
                quality_allowed=quality_allowed,
                codec_allowed=codec_allowed,
                query_override=search_query_override,
                observer=observer,
            )
            return await finalize_results(
                scored, show, local_filter=local_filter, observe=False
            )

        # Release the session BEFORE the slow indexer fan-out so the
        # asyncpg connection doesn't sit idle-in-TX through cloudflare
        # bypass + parallel HTTP. Session re-checks out a fresh conn on
        # the next statement (the per-result save_result writes inside
        # search_season).
        await release_session_before_external_io(self.show_repository.db)

        torrents = await self.indexer_service.search_season(
            show=show, season_number=season_number
        )

        results = filter_results_to_season(torrents, season_number)

        quality_allowed, codec_allowed = self._get_effective_preferences(show)
        scored = evaluate_indexer_query_results(
            is_tv=True,
            query_results=results,
            media=show,
            quality_allowed=quality_allowed,
            codec_allowed=codec_allowed,
            observer=observer,
        )
        return await finalize_results(scored, show, local_filter=local_filter)

    async def get_all_available_torrents_for_an_episode(
        self,
        season_number: int,
        episode_number: int,
        show_id: ShowId,
        search_query_override: str | None = None,
        *,
        observer: ScoringDecisionObserver | None = None,
        local_filter: ReleaseFilter | None = None,
    ) -> list[IndexerQueryResult]:
        """
        Get all available torrents for a given episode.

        :param season_number: The number of the season.
        :param episode_number: The number of the episode.
        :param show_id: The ID of the show.
        :param search_query_override: Optional override for the search query.
        :param observer: Evaluator trace.
        :return: A list of indexer query results.
        """
        from miramedia.database import release_session_before_external_io

        show = await self.show_repository.get_show_by_id(show_id=show_id)

        if search_query_override:
            await release_session_before_external_io(self.show_repository.db)
            torrents = await self.indexer_service.search(
                query=search_query_override, is_tv=True
            )
            quality_allowed, codec_allowed = self._get_effective_preferences(show)
            scored = evaluate_indexer_query_results(
                is_tv=True,
                query_results=torrents,
                media=show,
                quality_allowed=quality_allowed,
                codec_allowed=codec_allowed,
                query_override=search_query_override,
                observer=observer,
            )
            return await finalize_results(
                scored, show, local_filter=local_filter, observe=False
            )

        # Specials (Season 0) are rarely named "S00E00" by release groups — they
        # carry the special's own title instead. Search by that title and match
        # results on title overlap rather than the S/E parse.
        if season_number == 0:
            return await self._search_special_episode(
                show=show,
                episode_number=episode_number,
                observer=observer,
                local_filter=local_filter,
            )

        # Release session before slow indexer fan-out. See companion
        # comment in get_all_available_torrents_for_a_season.
        await release_session_before_external_io(self.show_repository.db)

        torrents = await self.indexer_service.search_episode(
            show=show, season_number=season_number, episode_number=episode_number
        )

        # Include torrents that contain this specific episode, or season packs
        # for the right season (they contain the episode too)
        results = filter_results_to_episode(torrents, season_number, episode_number)

        quality_allowed, codec_allowed = self._get_effective_preferences(show)
        scored = evaluate_indexer_query_results(
            is_tv=True,
            query_results=results,
            media=show,
            quality_allowed=quality_allowed,
            codec_allowed=codec_allowed,
            observer=observer,
        )
        return await finalize_results(scored, show, local_filter=local_filter)

    async def _search_special_episode(
        self,
        show: Show,
        episode_number: int,
        *,
        observer: ScoringDecisionObserver | None = None,
        local_filter: ReleaseFilter | None = None,
    ) -> list[IndexerQueryResult]:
        """Search indexers for a Season 0 special by its episode title.

        Release groups name specials after the special's title (not ``S00E00``),
        so we query ``"{show} {special title}"`` and keep results whose title
        overlaps the special title. Falls back to ``"{show} special"`` when the
        episode has no usable title.
        """
        from miramedia.database import release_session_before_external_io
        from miramedia.imports.matching import _normalize_title_for_matching
        from miramedia.indexers.query_text import sanitize_search_query

        title = ""
        for season in show.seasons:
            if season.number != 0:
                continue
            for episode in season.episodes:
                if episode.number == episode_number:
                    title = (episode.title or "").strip()
                    break

        title_words = set(_normalize_title_for_matching(title).lower().split())
        # Drop the show's own words from the match set so e.g. "The Bear" in the
        # special title doesn't let an unrelated S01 pack pass the overlap test.
        show_words = set(_normalize_title_for_matching(show.name).lower().split())
        match_words = title_words - show_words

        query = f"{show.name} {title}".strip() if title else f"{show.name} special"
        query = sanitize_search_query(query)

        await release_session_before_external_io(self.show_repository.db)
        torrents = await self.indexer_service.search(query=query, is_tv=True)

        if match_words:
            results = []
            for t in torrents:
                t_words = set(_normalize_title_for_matching(t.title).lower().split())
                overlap = match_words & t_words
                if len(overlap) / len(match_words) >= 0.6:
                    results.append(t)
        else:
            # No distinguishing title words — accept results that look special.
            results = [t for t in torrents if "special" in t.title.lower()]

        quality_allowed, codec_allowed = self._get_effective_preferences(show)
        scored = evaluate_indexer_query_results(
            is_tv=True,
            query_results=results,
            media=show,
            quality_allowed=quality_allowed,
            codec_allowed=codec_allowed,
            observer=observer,
        )
        return await finalize_results(scored, show, local_filter=local_filter)

    async def get_all_shows(self) -> list[Show]:
        """
        Get all shows.

        :return: A list of all shows.
        """
        return await self.show_repository.get_shows()

    async def get_all_show_ids(self) -> list[ShowId]:
        """Return all show primary keys without loading the full library tree."""
        return await self.show_repository.get_show_ids()

    async def get_show_match_candidates(self) -> list[ShowMatchCandidate]:
        """Return slim (id, name, year) rows for fuzzy title matching."""
        return await self.show_repository.get_show_match_candidates()

    async def get_paginated_public_shows(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        query: str | None = None,
        sort: str | None = None,
        libraries: list[str] | None = None,
        excluded_libraries: list[str] | None = None,
        genres: list[str] | None = None,
        excluded_genres: list[str] | None = None,
        decades: list[int] | None = None,
        excluded_decades: list[int] | None = None,
        airing: list[str] | None = None,
        excluded_airing: list[str] | None = None,
        statuses: list[str] | None = None,
        excluded_statuses: list[str] | None = None,
        watched: ColumnElement[bool] | None = None,
    ) -> tuple[list[PublicShow], int]:
        """Paginated counterpart pushing LIMIT/OFFSET into SQL.

        Only the rows on the requested page incur a disk-scan, so the cost
        is proportional to page size instead of library size.
        """
        shows, total = await self.show_repository.get_shows_paginated(
            offset=offset,
            limit=limit,
            query=query,
            sort=sort,
            libraries=libraries,
            excluded_libraries=excluded_libraries,
            genres=genres,
            excluded_genres=excluded_genres,
            decades=decades,
            excluded_decades=excluded_decades,
            airing=airing,
            excluded_airing=excluded_airing,
            statuses=statuses,
            excluded_statuses=excluded_statuses,
            watched=watched,
        )
        return public.shows_to_public_list(shows), total

    async def discover_shows(
        self, query: str | None = None, skip: int = 0
    ) -> list[MetaDataProviderSearchResult]:
        """Search (or, with ``query=None``, fetch trending) shows across the
        enabled providers in precedence order — TMDB → TVDB → Cinemeta →
        TVMaze — returning the first provider's non-empty results.

        Falls through to the next provider when one is unreachable or returns
        nothing. Raises :class:`MetadataProviderUnavailableError` only when
        every enabled provider was unreachable, so the UI can show a retry
        affordance rather than a misleading empty grid.
        """
        from miramedia.exceptions import MetadataProviderUnavailableError
        from miramedia.metadata.dependencies import get_discovery_providers

        providers = get_discovery_providers()
        saw_reachable = False
        for provider in providers:
            try:
                results = await asyncio.to_thread(
                    partial(provider.search_show, query, skip=skip)
                )
            except MetadataProviderUnavailableError:
                continue
            saw_reachable = True
            if results:
                return await self._annotate_added_status(results)
        if providers and not saw_reachable:
            raise MetadataProviderUnavailableError
        return []

    _scan_season_video_files = staticmethod(public.scan_season_video_files)

    async def get_public_show_by_id(self, show: Show) -> PublicShow:
        return await public.get_public_show_by_id(self, show)

    async def get_show_by_id(self, show_id: ShowId) -> Show:
        """
        Get a show by its ID.

        :param show_id: The ID of the show.
        :return: The show.
        """
        return await self.show_repository.get_show_by_id(show_id=show_id)

    async def is_season_downloaded(self, season: Season, show: Show) -> bool:
        """
        Check if a season is downloaded.

        :param season: The season object.
        :param show: The show object.
        :return: True if the season is downloaded, False otherwise.
        """
        episodes = season.episodes

        if not episodes:
            return False

        season_dir = await asyncio.to_thread(
            self.get_root_season_directory, show, season.number
        )
        season_files = await asyncio.to_thread(
            self._scan_season_video_files, season_dir
        )
        for episode in episodes:
            if not self._episode_downloaded_from_cache(
                show=show,
                episode=episode,
                season_number=season.number,
                season_files=season_files,
            ):
                return False
        return True

    _episode_downloaded_from_cache = staticmethod(public.episode_downloaded_from_cache)

    async def is_episode_downloaded(
        self, episode: Episode, season: Season, show: Show
    ) -> bool:
        """
        Check if an episode is downloaded and imported (file exists on disk).

        An episode is considered downloaded if:
        - There is at least one EpisodeFile in the database AND
        - A matching episode file exists in the season directory on disk.

        :param episode: The episode object.
        :param season: The season object.
        :param show: The show object.
        :return: True if the episode is downloaded and imported, False otherwise.
        """
        if not episode.episode_files:
            return False
        season_dir = await asyncio.to_thread(
            self.get_root_season_directory, show, season.number
        )
        season_files = await asyncio.to_thread(
            self._scan_season_video_files, season_dir
        )
        return self._episode_downloaded_from_cache(
            show=show,
            episode=episode,
            season_number=season.number,
            season_files=season_files,
        )

    async def set_show_skipped(self, show_id: ShowId, skipped: bool) -> None:
        """Set the show-level skipped flag without changing its seasons."""
        await self.show_repository.update_show_skipped(show_id=show_id, skipped=skipped)

    async def set_season_skipped(self, season_id: SeasonId, skipped: bool) -> None:
        """
        Set season skipped flag and cascade to its episodes.

        Skipping a season skips every non-downloaded episode; making a season
        wanted clears the skipped flag on every non-downloaded episode.
        Downloaded episodes keep their existing flag because their file on
        disk represents an explicit user choice.
        """
        season = await self.show_repository.get_season(season_id=season_id)
        show = await self.show_repository.get_show_by_id(show_id=season.show_id)
        await self.show_repository.update_season_skipped(
            season_id=season_id, skipped=skipped
        )
        season_dir = await asyncio.to_thread(
            self.get_root_season_directory, show, season.number
        )
        season_files = await asyncio.to_thread(
            self._scan_season_video_files, season_dir
        )
        for episode in season.episodes:
            downloaded = bool(
                episode.episode_files
            ) and self._episode_downloaded_from_cache(
                show=show,
                episode=episode,
                season_number=season.number,
                season_files=season_files,
            )
            if downloaded:
                continue
            if bool(episode.skipped) == skipped:
                continue
            await self.show_repository.update_episode_skipped(
                episode_id=episode.id, skipped=skipped
            )
        await media_state.refresh_media_state(self.show_repository.db, show_id=show.id)

    async def set_episode_skipped(self, episode_id: EpisodeId, skipped: bool) -> None:
        """
        Set episode skipped flag and propagate intent upward.

        Marking an episode wanted while its season is flagged skipped flips the
        season to wanted without touching sibling episodes — sibling state is
        preserved so users can still maintain per-episode skips.
        """
        await self.show_repository.update_episode_skipped(
            episode_id=episode_id, skipped=skipped
        )
        season = await self.show_repository.get_season_by_episode(episode_id=episode_id)
        if season.skipped and not skipped:
            await self.show_repository.update_season_skipped(
                season_id=season.id, skipped=False
            )
        await media_state.refresh_media_state(
            self.show_repository.db, show_id=season.show_id
        )

    async def get_show_by_external_id(
        self, external_id: str, metadata_provider: str
    ) -> Show | None:
        """
        Get a show by its metadata provider ID.
        """
        return await self.show_repository.get_show_by_external_id(
            external_id=external_id, metadata_provider=metadata_provider
        )

    async def get_season(self, season_id: SeasonId) -> Season:
        """
        Get a season by its ID.

        :param season_id: The ID of the season.
        :return: The season.
        """
        return await self.show_repository.get_season(season_id=season_id)

    async def get_episode(self, episode_id: EpisodeId) -> Episode:
        """
        Get an episode by its ID.

        :param episode_id: The ID of the episode.
        :return: The episode.
        """
        return await self.show_repository.get_episode(episode_id=episode_id)

    async def get_season_by_episode(self, episode_id: EpisodeId) -> Season:
        """
        Get a season by the episode ID.

        :param episode_id: The ID of the episode.
        :return: The season.
        """
        return await self.show_repository.get_season_by_episode(episode_id=episode_id)

    async def get_show_by_season_id(self, season_id: SeasonId) -> Show:
        return await self.show_repository.get_show_by_season_id(season_id=season_id)

    async def get_episode_file_by_id(self, file_id: UUID) -> EpisodeFile | None:
        return await self.show_repository.get_episode_file_by_id(file_id)

    async def get_torrents_for_show(self, show: Show) -> list[RichTorrent]:
        """
        Get torrents for a given show.

        Enrichment (live status, show context, import progress) is batched via
        ``TorrentService._rich_torrents_for_ids`` — three set-based repository
        queries plus concurrent live-status RPC with the DB session released first.

        :param show: The show.
        :return: A list of RichTorrent objects.
        """
        raw_torrents = await self.show_repository.get_torrents_by_show_id(
            show_id=show.id
        )
        return await self.torrent_service._rich_torrents_for_ids(
            raw_torrents,
            live_status=True,
            single_season_episodes_only=True,
        )

    async def _auto_download_first_valid(
        self,
        results: list,
        show: Show,
        label: str,
        episode_target: tuple[int, int] | None = None,
        variant: Callable[[IndexerQueryResult], str | None] | None = None,
    ) -> IndexerQueryResult | None:
        """See ``_download_first_valid``.

        *episode_target* pins linking to an explicit ``(season, episode)`` for
        releases whose title can't be parsed (Season 0 specials). *variant* gives
        the variant of the new file. It is empty by default.
        """
        return await self._download_first_valid(
            results,
            f"{show.name} {label}",
            lambda candidate: self.download_torrent(
                public_indexer_result_id=candidate.id,
                show_id=show.id,
                episode_target=episode_target,
                override_variant=(variant(candidate) or "") if variant else "",
            ),
        )

    async def download_torrent(
        self,
        public_indexer_result_id: IndexerQueryResultId,
        show_id: ShowId,
        override_variant: str = "",
        episode_target: tuple[int, int] | None = None,
    ) -> Torrent:
        """
        Download a torrent for a given indexer result and show.
        Delegates to TorrentService.download_and_link().

        *episode_target* pins the link to an explicit ``(season, episode)`` when
        the release title can't be parsed — used for Season 0 specials.
        """
        return await self._download_and_link_torrent(
            public_indexer_result_id,
            show_id,
            override_variant,
            episode_target=episode_target,
        )

    def _show_library_parent(self, show: Show) -> Path:
        return self._library_parent(show)

    def get_root_show_directory(self, show: Show, *, write: bool = False) -> Path:
        return self.get_root_media_directory(show, write=write)

    def get_root_season_directory(
        self, show: Show, season_number: int, *, write: bool = False
    ) -> Path:
        return find_season_directory(
            self.get_root_show_directory(show, write=write), season_number
        )

    def season_directories(
        self, show: Show, seasons: Sequence[Season]
    ) -> dict[SeasonId, Path]:
        """The folder of each season. This reads the disk, so call it in a thread."""
        root = self.get_root_show_directory(show)
        return {
            season.id: find_season_directory(root, season.number) for season in seasons
        }

    async def move_show_library(
        self,
        show: Show,
        target_library: str,
        *,
        delete_source: bool = True,
    ) -> LibraryMoveResult:
        """Re-home a show's directory under a different configured library.

        Hardlinks every file from the existing show directory to the new
        location (cross-FS falls back to copy via ``import_file``), then
        rewrites ``show.library`` so future writes land under the new root.
        Source files are removed when ``delete_source=True``.
        """
        return await self.move_media_library(
            show, target_library, delete_source=delete_source
        )

    async def resolve_episode_file_path(self, episode_file) -> Path | None:  # noqa: ANN001
        """Find the on-disk video file for an EpisodeFile row, or ``None``.

        Used by the integrity audit task. Globs ``{stem}.*`` in the season
        directory and returns the first video extension found.
        """
        try:
            episode = await self.show_repository.get_episode(
                episode_id=episode_file.episode_id
            )
            season = await self.show_repository.get_season_by_episode(
                episode_id=episode_file.episode_id
            )
            show = await self.show_repository.get_show_by_id(show_id=season.show_id)
        except NotFoundError:
            return None
        season_dir = await asyncio.to_thread(
            self.get_root_season_directory, show=show, season_number=season.number
        )
        return resolve_episode_file_path_in_memory(
            show=show,
            season_number=season.number,
            episode_number=episode.number,
            episode_file=episode_file,
            season_dir=season_dir,
        )

    async def batch_resolve_episode_file_paths(
        self,
        rows: list[EpisodeFile],
        episode_context: dict[EpisodeId, EpisodeIntegrityContext],
        shows: dict[ShowId, Show],
    ) -> dict[UUID, Path | None]:
        """Resolve on-disk paths for a batch with one directory scan per season."""
        from miramedia.database import release_session_before_external_io
        from miramedia.torrents.integrity import (
            IntegrityPathLayout,
            batch_resolve_episode_paths_async,
        )

        await release_session_before_external_io(self.show_repository.db)
        layout = IntegrityPathLayout.from_config()
        return await batch_resolve_episode_paths_async(
            rows, episode_context, shows, layout
        )

    async def import_episode_from_file(
        self,
        *,
        show: Show,
        season: Season,
        episode: Episode,
        source_file: Path,
        subtitle_files: list[Path] = (),
        torrent_id: TorrentId | None,
        source_info_hash: str | None = None,
        variant: str = "",
        quality: Quality | None = None,
        existing_file_id: UUID | None = None,
    ) -> tuple[ImportOutcome, str | None]:
        """Put ``source_file`` into the season folder as the file of ``episode``.
        See :func:`miramedia.imports.single_file.import_single_file`."""
        numbers = {"season_number": season.number, "episode_number": episode.number}

        async def add_row(values: dict[str, Any]) -> UUID:
            row = EpisodeFile(episode_id=episode.id, **values)
            return (await self.show_repository.add_episode_file(episode_file=row)).id

        async def episode_rows() -> list[EpisodeFile]:
            rows = await self.show_repository.get_episode_files_by_season_id(
                season_id=season.id
            )
            return [row for row in rows if row.episode_id == episode.id]

        async def after_import(file_id: UUID) -> None:
            await self._trigger_subtitle_search_for_episode(episode.id)
            await self._trigger_bazarr_notify_for_episode(file_id, episode.id)
            await media_state.refresh_media_state(
                self.show_repository.db, show_id=show.id
            )

        owner = FileOwner(
            db=self.show_repository.db,
            folder=partial(
                self.get_root_season_directory, show, season.number, write=True
            ),
            rows=episode_rows,
            stem=lambda quality, parts: episode_file_stem(
                show, quality=quality, parts=parts, **numbers
            ),
            stem_candidates=lambda quality, parts: episode_file_stem_candidates(
                show, quality=quality, parts=parts, **numbers
            ),
            match_subtitle=lambda sub: match_subtitle_file(
                sub.name, season=season.number, episode=episode.number
            ),
            add_row=add_row,
            finalize_row=self.show_repository.finalize_episode_file_import,
            after_import=after_import,
        )
        return await import_single_file(
            owner,
            source_file=source_file,
            subtitle_files=subtitle_files,
            torrent_id=torrent_id,
            source_info_hash=source_info_hash,
            variant=variant,
            quality=quality,
            existing_file_id=existing_file_id,
        )

    async def _trigger_subtitle_search_for_episode(self, episode_id: EpisodeId) -> None:
        """Best-effort native subtitle search for a just-imported episode.

        No-op unless a native subtitle provider is enabled. Never raises into
        the import flow.
        """
        config = MiraMediaConfig()
        if not (config.subtitles.enabled and config.subtitles.native.enabled):
            return
        try:
            from miramedia.subtitles.service import SubtitleService

            subtitle_service = SubtitleService(
                show_service=self,
            )
            downloaded = await subtitle_service.search_episode_subtitles(episode_id)
            if downloaded:
                log.info(
                    "Downloaded subtitles %s for episode %s after import",
                    downloaded,
                    episode_id,
                )
        except Exception:  # noqa: BLE001
            log.exception(
                "Subtitle search failed for episode %s after import",
                episode_id,
            )

    async def _trigger_bazarr_notify_for_episode(
        self, episode_file_id: UUID, episode_id: EpisodeId
    ) -> None:
        """Best-effort Bazarr webhook after a just-imported episode file.

        No-op unless Bazarr is enabled. Never raises into the import flow.
        """
        try:
            from miramedia.subtitles.service import SubtitleService

            subtitle_service = SubtitleService(
                show_service=self,
            )
            await subtitle_service.notify_bazarr_episode_imported(
                self.show_repository.db, episode_file_id, episode_id
            )
        except Exception:  # noqa: BLE001
            log.exception(
                "Bazarr notify failed for episode file %s after import",
                episode_file_id,
            )

    @staticmethod
    def _import_targets(show: Show) -> list[MediaTarget]:
        episodes = (e.id for season in show.seasons for e in season.episodes)
        return [("show", show.id), *(("episode", e) for e in episodes)]

    async def import_show_from_torrent(self, show: Show, torrent: Torrent) -> None:
        """Public import entry point. Runs the import then notifies the imports
        queue so the dashboard reflects the new file statuses (incl. the Done
        tab for a fully-imported torrent). The sync fires on every path —
        success, partial, failed_io, early-return — via ``finally``.
        """
        try:
            await import_media_files(
                self.show_repository.db,
                self._import_targets(show),
                lambda: library_import.import_torrent_files(self, show, torrent),
            )
        finally:
            # Targeted torrent + history sync: cleanup_after_import may delete the
            # live torrent while the durable Done row is upserted separately.
            from miramedia.imports.queue_hooks import (
                schedule_import_completion_queue_sync,
            )

            schedule_import_completion_queue_sync(torrent.id)

    async def update_show_metadata(
        self,
        db_show: Show,
        metadata_provider: AbstractMetadataProvider,
        fresh_show_data: Show | None = None,
    ) -> Show | None:
        return await metadata_update.update_show_metadata(
            self, db_show, metadata_provider, fresh_show_data
        )

    async def set_show_continuous_download(
        self, show: Show, continuous_download: bool | None
    ) -> Show:
        """
        Set the continuous download flag for a show.

        :param show: The show object.
        :param continuous_download: True/False to override, None to use global default.
        :return: The updated Show object.
        """
        return await self._set_continuous_download(show, continuous_download)

    async def set_show_preferred_quality(
        self, show: Show, preferred_quality: list[str] | None
    ) -> Show:
        return await self._set_preferred_quality(show, preferred_quality)

    async def set_show_preferred_codec(
        self, show: Show, preferred_codec: list[str] | None
    ) -> Show:
        return await self._set_preferred_codec(show, preferred_codec)

    async def set_show_subtitle_languages(
        self, show: Show, subtitle_languages: list[str] | None
    ) -> Show:
        return await self._set_subtitle_languages(show, subtitle_languages)

    async def set_show_custom_alternative_titles(
        self, show: Show, titles: list[str]
    ) -> Show:
        show, _ = await self._update_media_attributes(
            media_id=show.id, custom_alternative_titles=titles or None
        )
        return show

    async def import_show_from_directory(
        self, show: Show, source_directory: Path
    ) -> bool:
        """Link matching episodes of the folder into the show folder, then hide
        the source folder. Return ``True`` if at least one episode imported.

        The folder of the show itself keeps its name (see
        ``hide_imported_folder``). A scan uses this path when files are dropped
        into an already-tracked show folder; linking the canonical-stem target
        inside the same dir is a safe no-op (``import_file`` is inode-checked).
        """
        canonical_dir = await asyncio.to_thread(
            self.get_root_show_directory, show=show, write=False
        )
        # A download import of the same title can copy for minutes.
        imported = await import_media_files(
            self.show_repository.db,
            self._import_targets(show),
            lambda: library_import.import_folder_files(self, show, source_directory),
            wait_seconds=FOLDER_IMPORT_LOCK_WAIT_SECONDS,
        )
        if imported:
            await asyncio.to_thread(
                hide_imported_folder, source_directory, canonical_dir
            )
        return imported

    async def update_all_shows_metadata(self) -> None:
        """Thin wrapper around :func:`_update_all_shows_metadata_impl`.

        Per-iteration session lifetime lives in the module-level helper so
        the same code path is safe whether called from an existing service
        instance or from a scheduler task that opens its own fresh
        ``bg_show_service``.
        """
        await _update_all_shows_metadata_impl()

    async def auto_download_missing_episodes(self) -> None:
        """Thin wrapper around :func:`_auto_download_missing_episodes_impl`.

        Per-iteration session lifetime lives in the module-level helper so
        the same code path is safe whether called from an existing service
        instance or from a scheduler task that opens its own fresh
        ``bg_show_service``.
        """
        await _auto_download_missing_episodes_impl()


async def _auto_download_for_show_impl(
    show: Show, max_downloads: int, *, season_numbers: Collection[int] = ()
) -> None:
    from miramedia.media_service import _auto_download_for_show_impl as _impl

    await _impl(show, max_downloads, season_numbers=season_numbers)


async def _try_auto_download_show_id_impl(
    show_id: ShowId, max_downloads: int = 5, *, season_numbers: Collection[int] = ()
) -> None:
    from miramedia.background_services import bg_show_service
    from miramedia.media_service import (
        AutoDownloadIdHooks,
        _auto_download_for_show_impl,
        _try_auto_download_media_id_impl,
    )

    await _try_auto_download_media_id_impl(
        show_id,
        max_downloads=max_downloads,
        hooks=AutoDownloadIdHooks(
            bg_service=bg_show_service,
            media_noun="show",
            lock_key_prefix="auto_dl_show",
            get_media=lambda svc, sid: svc.show_repository.get_show_by_id(show_id=sid),
            run_for_media=partial(
                _auto_download_for_show_impl, season_numbers=season_numbers
            ),
        ),
    )


async def _auto_download_missing_episodes_impl() -> None:
    from miramedia.background_services import bg_show_service
    from miramedia.media_service import _auto_download_missing_media_impl

    await _auto_download_missing_media_impl(
        bg_service=bg_show_service,
        get_candidate_flags=lambda svc: (
            svc.show_repository.get_show_auto_download_candidate_flags()
        ),
        try_auto_download_id=_try_auto_download_show_id_impl,
        media_noun="show",
        max_downloads_per_item=5,
    )


async def _mark_show_metadata_failure(show_id: ShowId, reason: str) -> None:
    from miramedia.background_services import bg_show_service
    from miramedia.media_service import _mark_media_metadata_failure

    await _mark_media_metadata_failure(
        show_id,
        reason,
        bg_service=bg_show_service,
        repository_attr="show_repository",
        media_noun="show",
    )


async def _try_update_show_metadata_id_impl(show_id: ShowId) -> None:
    from miramedia.background_services import bg_show_service
    from miramedia.media_service import (
        MetadataRefreshHooks,
        _try_update_media_metadata_id_impl,
    )

    hooks = MetadataRefreshHooks(
        bg_service=bg_show_service,
        media_noun="show",
        get_media=lambda svc, sid: svc.show_repository.get_show_by_id(show_id=sid),
        update_metadata=lambda svc, show, provider, fresh: svc.update_show_metadata(
            db_show=show,
            metadata_provider=provider,
            fresh_show_data=fresh,
        ),
        mark_failure=_mark_show_metadata_failure,
        fetch_native_metadata=lambda provider, imdb_id, language: (
            provider.get_show_metadata(show_id=imdb_id, language=language)
        ),
    )
    await _try_update_media_metadata_id_impl(show_id, hooks=hooks)


async def _update_all_shows_metadata_impl() -> None:
    from miramedia.background_services import bg_show_service
    from miramedia.media_service import (
        MetadataRefreshHooks,
        _update_all_media_metadata_impl,
    )

    hooks = MetadataRefreshHooks(
        bg_service=bg_show_service,
        media_noun="show",
        get_media=lambda svc, sid: svc.show_repository.get_show_by_id(show_id=sid),
        update_metadata=lambda svc, show, provider, fresh: svc.update_show_metadata(
            db_show=show,
            metadata_provider=provider,
            fresh_show_data=fresh,
        ),
        mark_failure=_mark_show_metadata_failure,
        fetch_native_metadata=lambda provider, imdb_id, language: (
            provider.get_show_metadata(show_id=imdb_id, language=language)
        ),
    )
    await _update_all_media_metadata_impl(
        hooks=hooks,
        get_ids_due_for_metadata=lambda svc, cutoff, limit: (
            svc.show_repository.get_show_ids_due_for_metadata(
                older_than=cutoff, limit=limit
            )
        ),
        try_update_one=_try_update_show_metadata_id_impl,
    )
