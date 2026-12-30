"""Shared base for ShowService and MovieService.

Design (plan 031): ``MediaService[TMedia, TMediaId]`` holds identical algorithms;
media-specific wiring is expressed as overridable hooks, not ``if is_show`` branches.

Base (shared verbatim):
  - ``_get_effective_preferences``
  - ``_library_parent`` / ``get_root_media_directory`` (via folder-name hooks)
  - preference setters (``_set_preferred_quality`` etc.)
  - ``_bridge_native_added_status`` (via imdb-index hooks)
  - ``annotate_search_results`` / ``_annotate_added_status`` (via identifier hooks)
  - ``_link_tree`` (static helper for move-library)
  - ``move_media_library`` (via set-library hook)
  - ``reconcile_orphaned_failed_imports`` (via orphan hooks)
  - ``_mark_torrent_import_failed`` (via bg-session + file hooks)
  - ``import_all_torrents`` (via bg-session + import hooks)
  - ``refresh_metadata_with_fallback`` (via metadata update hooks)
  - ``download_torrent`` (via media-type hook; show adds ``episode_target``)

Hooks (subclass overrides):
  - ``media_repository``, ``_configured_libraries``, ``_default_media_directory``
  - ``_media_library_name``, ``_warn_library_not_found``
  - ``_folder_name``, ``_folder_names``
  - ``_update_media_attributes``, ``_media_id``
  - ``_existing_by_identifiers``, ``_native_imdb_index``, ``_provider_imdb_lookup``
  - ``_valid_library_names``, ``_unknown_library_message``, ``_set_media_library``
  - ``_move_library_log_label``
  - ``_get_orphaned_failed_files``, ``_resolve_media_file_path``
  - ``_update_media_file_import_status``, ``_reconcile_orphan_log_noun``
  - ``_bg_service``, ``_iter_torrent_import_files``, ``_stamp_file_import_failed``
  - ``_get_media_of_torrent``, ``_import_media_from_torrent``
  - ``_import_all_success_log``, ``_log_import_all_failure``
  - ``_invalidate_disk_scan_cache``
  - ``_refresh_update_metadata``, ``_search_provider``, ``_metadata_by_imdb``
  - ``_fetch_metadata``, ``_refresh_not_found_message``
  - ``_torrent_media_type``, ``_torrent_repository_kwargs``
  - ``download_torrent`` media-type / repository kwargs (show keeps episode_target locally)

Show-only (NOT in base): season/episode tree, specials, ``get_root_season_directory``,
``import_episode_from_file``, ``import_show_from_torrent``, episode targeting, etc.
"""

# ruff: noqa: ANN401, UP046, UP047 — generic base uses duck-typed hooks across show/movie repos

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Collection, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Generic, Literal, Protocol, TypeVar, cast
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.config import LibraryItem, MiraMediaConfig, configured_timezone
from miramedia.core.schemas import LibraryMoveResult
from miramedia.exceptions import (
    BadRequestError,
    ConflictError,
    MetadataProviderUnavailableError,
)
from miramedia.file_status import ImportOutcome
from miramedia.imports.files import (
    DiskSpaceError,
    ImportConflictError,
    import_file,
)
from miramedia.indexers.schemas import IndexerQueryResult, IndexerQueryResultId
from miramedia.indexers.scoring import evaluate_indexer_query_results
from miramedia.indexers.scoring_observer import ScoringDecisionObserver
from miramedia.indexers.service import IndexerService
from miramedia.media_state import refresh_media_state
from miramedia.metadata.backends.generic import AbstractMetadataProvider
from miramedia.metadata.schemas import MetaDataProviderSearchResult
from miramedia.movies.schemas import Movie, MovieFile, MovieId
from miramedia.notifications.service import NotificationService
from miramedia.quality_upgrades import (
    Grade,
    UpgradeRule,
    checked_recently,
    upgrade_rule,
)
from miramedia.shows.schemas import EpisodeFile, Show, ShowId
from miramedia.torrents.schemas import (
    MediaType,
    Torrent,
    TorrentId,
    TorrentStatus,
)
from miramedia.torrents.service import TorrentService

log = logging.getLogger(__name__)

MetadataProviderName = Literal["native", "tmdb", "tvdb"]


class MediaModelProtocol(Protocol):
    id: ShowId | MovieId
    name: str
    year: int | None
    library: str
    metadata_provider: str
    imdb_id: str | None
    preferred_quality: list[str] | None
    preferred_codec: list[str] | None


class MediaRepositoryProtocol(Protocol):
    db: AsyncSession

    async def get_title_folder_rows(
        self, *, without_folder_name: bool = False
    ) -> Sequence[Any]: ...

    async def set_folder_names(self, names: dict[UUID, str]) -> None: ...

    # The parameter has the type of the title id, so its name is not the same.
    async def stamp_metadata_check(self, media_id: Any, /) -> None: ...


class MediaFileRowProtocol(Protocol):
    id: UUID
    import_status: ImportOutcome


class BgMediaSessionProtocol(Protocol):
    torrent_service: TorrentService

    async def reconcile_orphaned_failed_imports(self) -> int: ...

    async def store_folder_names(self) -> None: ...


# A client that is down fails for each release.
_MAX_START_FAILURES = 3

TMedia = TypeVar("TMedia", Show, Movie)
TMediaId = TypeVar("TMediaId", ShowId, MovieId)


def _metadata_provider_for(name: str) -> AbstractMetadataProvider:
    from miramedia.metadata.dependencies import get_metadata_provider

    return get_metadata_provider(cast(MetadataProviderName, name))


def _assign_search_result_id(
    copy: MetaDataProviderSearchResult, media_id: TMediaId | None
) -> None:
    # Also clear the id of a title that was deleted after the cache stored it.
    copy.id = media_id


class MediaService(ABC, Generic[TMedia, TMediaId]):
    """Generic base for show/movie service twins."""

    torrent_service: TorrentService
    indexer_service: IndexerService
    notification_service: NotificationService

    # --- repository / config hooks ---

    @property
    @abstractmethod
    def media_repository(self) -> MediaRepositoryProtocol: ...

    @abstractmethod
    def _configured_libraries(self) -> list[LibraryItem]: ...

    @abstractmethod
    def _default_media_directory(self) -> Path: ...

    @abstractmethod
    def _media_library_name(self, media: TMedia) -> str | None: ...

    @abstractmethod
    def _warn_library_not_found(self, media: TMedia) -> None: ...

    @abstractmethod
    def _folder_name(self, media: TMedia) -> str: ...

    @abstractmethod
    def _folder_names(self, media: TMedia) -> list[str]: ...

    @abstractmethod
    def _media_id(self, media: TMedia) -> TMediaId: ...

    @abstractmethod
    async def _update_media_attributes(
        self, media_id: TMediaId, **kwargs: Any
    ) -> tuple[TMedia, Any]: ...

    @abstractmethod
    async def _native_imdb_index(self) -> dict[str, TMediaId]: ...

    @abstractmethod
    def _provider_imdb_lookup(
        self, provider: AbstractMetadataProvider, external_id: str
    ) -> str | None: ...

    @abstractmethod
    async def _existing_by_identifiers(
        self, imdb_ids: list[str], provider_keys: list[tuple[str, str]]
    ) -> list[tuple[str | None, str, str, TMediaId]]: ...

    @abstractmethod
    def _valid_library_names(self) -> set[str]: ...

    @abstractmethod
    def _unknown_library_message(self, target_library: str) -> str: ...

    @abstractmethod
    async def _set_media_library(self, media_id: TMediaId, library: str) -> None: ...

    @abstractmethod
    def _move_library_log_label(self) -> str: ...

    @abstractmethod
    async def _get_orphaned_failed_files(self) -> list[MediaFileRowProtocol]: ...

    @abstractmethod
    async def _resolve_media_file_path(
        self, file_row: MediaFileRowProtocol
    ) -> Path | None: ...

    @abstractmethod
    async def _update_media_file_import_status(
        self, file_id: UUID, status: ImportOutcome, error: str | None
    ) -> None: ...

    @abstractmethod
    def _reconcile_orphan_log_noun(self) -> str: ...

    @abstractmethod
    def _bg_service(self) -> AbstractAsyncContextManager[BgMediaSessionProtocol]: ...

    @abstractmethod
    async def _iter_torrent_import_files(
        self, svc: BgMediaSessionProtocol, torrent_id: TorrentId
    ) -> list[MediaFileRowProtocol]: ...

    @abstractmethod
    async def _stamp_file_import_failed(
        self, svc: BgMediaSessionProtocol, file_id: UUID, error: str
    ) -> None: ...

    @abstractmethod
    async def _get_media_of_torrent(
        self, svc: BgMediaSessionProtocol, torrent: Torrent
    ) -> TMedia | None: ...

    @abstractmethod
    async def _import_media_from_torrent(
        self, svc: BgMediaSessionProtocol, torrent: Torrent, media: TMedia
    ) -> None: ...

    @abstractmethod
    def _import_all_success_log(self, count: int) -> None: ...

    @abstractmethod
    def _log_import_all_failure(
        self, torrent_title: str, media: TMedia | None, exc: BaseException
    ) -> None: ...

    @abstractmethod
    def _invalidate_disk_scan_cache(self) -> None: ...

    @abstractmethod
    async def _refresh_update_metadata(
        self,
        media: TMedia,
        metadata_provider: AbstractMetadataProvider,
        *,
        fresh_data: TMedia | None = None,
    ) -> TMedia | None: ...

    @abstractmethod
    def _metadata_by_imdb(
        self, provider: AbstractMetadataProvider, imdb_id: str
    ) -> TMedia | None: ...

    @abstractmethod
    def _search_provider(
        self, provider: AbstractMetadataProvider, query: str
    ) -> list[MetaDataProviderSearchResult]: ...

    @abstractmethod
    def _fetch_metadata(
        self, provider: AbstractMetadataProvider, external_id: str
    ) -> TMedia | None: ...

    @abstractmethod
    def _refresh_not_found_message(self, media: TMedia) -> str: ...

    @abstractmethod
    def _torrent_media_type(self) -> MediaType: ...

    @abstractmethod
    def _torrent_repository_kwargs(self) -> dict[str, Any]: ...

    def _get_effective_preferences(
        self, media: TMedia
    ) -> tuple[list[str] | None, list[str] | None]:
        """Return per-title quality/codec preferences (tri-state list semantics)."""
        preferred_quality = media.preferred_quality
        preferred_codec = media.preferred_codec
        q = list(preferred_quality) if preferred_quality is not None else None
        c = list(preferred_codec) if preferred_codec is not None else None
        return q, c

    def explain_release(
        self,
        media: TMedia,
        release: IndexerQueryResult,
        *,
        observer: ScoringDecisionObserver,
        query: str | None = None,
    ) -> None:
        """Evaluate one known release again. No search and no download."""
        quality_allowed, codec_allowed = self._get_effective_preferences(media)
        evaluate_indexer_query_results(
            # The score starts at zero, as in a new search.
            query_results=[release.model_copy(update={"score": 0})],
            media=media,
            is_tv=isinstance(media, Show),
            quality_allowed=quality_allowed,
            codec_allowed=codec_allowed,
            query_override=query,
            observer=observer,
        )

    def _library_parent(self, media: TMedia) -> Path:
        library_name = self._media_library_name(media)
        if library_name and library_name != "Default":
            for library in self._configured_libraries():
                if library.name == library_name:
                    return Path(library.path)
            self._warn_library_not_found(media)
        return self._default_media_directory()

    def get_root_media_directory(self, media: TMedia, *, write: bool = False) -> Path:
        parent = self._library_parent(media)
        if write:
            # New files go to the stored folder while it is there.
            stored = parent / media.folder_name if media.folder_name else None
            if stored is not None and stored.exists():
                return stored
            return parent / self._folder_name(media)
        names = self._folder_names(media)
        existing = (parent / name for name in names if (parent / name).exists())
        return next(existing, parent / names[0])

    @staticmethod
    def _refreshed_optional_fields(
        stored: Any, fresh: Any, fields: tuple[str, ...]
    ) -> dict[str, Any]:
        """Return the fields to store from a metadata refresh.

        A fallback provider does not know every field, so its empty values say
        nothing about the title. Only the title's own provider can clear one.
        """
        values = {field: getattr(fresh, field) for field in fields}
        if fresh.metadata_provider == stored.metadata_provider:
            return values
        return {field: value for field, value in values.items() if value is not None}

    async def _titles_sharing_folder(self, media: TMedia) -> list[Any]:
        """Return the other titles whose library folder is, or is in, this one.

        A folder template without a year or an id gives two titles one folder.
        Names are compared without disk access and without case, so a title that
        only could use the folder counts too. That is the safe direction.
        """
        from miramedia.database import release_session_before_external_io

        rows = await self.media_repository.get_title_folder_rows()
        await release_session_before_external_io(self.media_repository.db)

        def _find() -> list[Any]:
            parents: dict[str | None, Path] = {}

            def _paths(title: Any) -> set[Path]:
                if title.library not in parents:
                    parent = self._library_parent(title).resolve()
                    parents[title.library] = Path(str(parent).casefold())
                return {
                    parents[title.library] / name.casefold()
                    for name in self._folder_names(title)
                }

            own = _paths(media)
            return [
                row
                for row in rows
                if row.id != self._media_id(media)
                and any(
                    path in own or not own.isdisjoint(path.parents)
                    for path in _paths(row)
                )
            ]

        return await asyncio.to_thread(_find)

    async def _set_continuous_download(
        self, media: TMedia, continuous_download: bool | None
    ) -> TMedia:
        media, _ = await self._update_media_attributes(
            media_id=self._media_id(media), continuous_download=continuous_download
        )
        return media

    async def set_quality_upgrades(
        self,
        media: TMedia,
        *,
        quality_upgrades: bool | None,
        upgrade_until_quality: str | None,
    ) -> TMedia:
        media, _ = await self._update_media_attributes(
            media_id=self._media_id(media),
            quality_upgrades=quality_upgrades,
            upgrade_until_quality=upgrade_until_quality,
        )
        return media

    async def _set_preferred_quality(
        self, media: TMedia, preferred_quality: list[str] | None
    ) -> TMedia:
        media, _ = await self._update_media_attributes(
            media_id=self._media_id(media), preferred_quality=preferred_quality
        )
        return media

    async def _set_preferred_codec(
        self, media: TMedia, preferred_codec: list[str] | None
    ) -> TMedia:
        media, _ = await self._update_media_attributes(
            media_id=self._media_id(media), preferred_codec=preferred_codec
        )
        return media

    async def _set_subtitle_languages(
        self, media: TMedia, subtitle_languages: list[str] | None
    ) -> TMedia:
        media, _ = await self._update_media_attributes(
            media_id=self._media_id(media), subtitle_languages=subtitle_languages
        )
        return media

    async def _bridge_native_added_status(
        self, annotated: list[MetaDataProviderSearchResult]
    ) -> None:
        """Second-pass match for IMDb-keyed (native/scan) library rows."""

        unresolved = [c for c in annotated if not c.added and not c.imdb_id]
        if not unresolved:
            return
        native_index = await self._native_imdb_index()
        if not native_index:
            return
        from miramedia.database import release_session_before_external_io

        await release_session_before_external_io(self.media_repository.db)

        async def _resolve(copy: MetaDataProviderSearchResult) -> None:
            try:
                provider = _metadata_provider_for(copy.metadata_provider)
            except Exception:  # noqa: BLE001
                return
            imdb = await asyncio.to_thread(
                self._provider_imdb_lookup, provider, copy.external_id
            )
            media_id = native_index.get(imdb) if imdb else None
            if media_id is not None:
                copy.added = True
                _assign_search_result_id(copy, media_id)

        await asyncio.gather(*(_resolve(c) for c in unresolved))

    async def annotate_search_results(
        self, results: list[MetaDataProviderSearchResult]
    ) -> list[MetaDataProviderSearchResult]:
        """Public re-annotation entrypoint for cached search results."""
        return await self._annotate_added_status(results)

    async def _annotate_added_status(
        self, results: list[MetaDataProviderSearchResult]
    ) -> list[MetaDataProviderSearchResult]:
        """Mark which search results are already tracked in the DB."""
        imdb_ids = [str(r.imdb_id) for r in results if r.imdb_id]
        provider_keys = [(r.external_id, r.metadata_provider) for r in results]
        rows = await self._existing_by_identifiers(imdb_ids, provider_keys)
        by_imdb = {imdb: mid for imdb, _ext, _prov, mid in rows if imdb is not None}
        by_external = {ext: mid for _imdb, ext, _prov, mid in rows}
        by_provider = {(ext, prov): mid for _imdb, ext, prov, mid in rows}
        annotated: list[MetaDataProviderSearchResult] = []
        for result in results:
            media_id = None
            if result.imdb_id:
                imdb = str(result.imdb_id)
                media_id = by_imdb.get(imdb) or by_external.get(imdb)
            if media_id is None:
                media_id = by_provider.get(
                    (result.external_id, result.metadata_provider)
                )
            copy = result.model_copy()
            copy.added = media_id is not None
            _assign_search_result_id(copy, media_id)
            annotated.append(copy)

        await self._bridge_native_added_status(annotated)
        return annotated

    _MOVE_ROOTS_SEPARATE_MSG = "Source and target library directories must be separate"
    _MOVE_ROOTS_VERIFY_MSG = "Cannot verify library move directories"

    @staticmethod
    def _resolve_move_root(path: Path) -> Path:
        try:
            return path.resolve(strict=True)
        except FileNotFoundError:
            return path.resolve(strict=False)

    @classmethod
    def _require_resolved_path_inspectable(cls, resolved: Path) -> None:
        current = resolved
        while True:
            try:
                if current.exists() and not current.is_dir():
                    raise ValueError(cls._MOVE_ROOTS_VERIFY_MSG)
                current.stat()
            except FileNotFoundError:
                parent = current.parent
                if parent == current:
                    return
                current = parent
            except OSError as exc:
                raise ValueError(cls._MOVE_ROOTS_VERIFY_MSG) from exc
            else:
                return

    @staticmethod
    def _deepest_existing_ancestor(resolved: Path) -> Path:
        current = resolved
        while True:
            try:
                current.stat()
            except FileNotFoundError:
                parent = current.parent
                if parent == current:
                    return current
                current = parent
            except OSError:
                raise
            else:
                return current

    class _MoveRootProbe:
        """One lazily created marker file that identifies a directory by content.

        Used only when a filesystem reports no inode identity (``st_ino == 0``,
        some SMB/CIFS and FUSE mounts): if the marker created in ``directory``
        is visible through another path, both paths are the same directory.
        """

        def __init__(self, directory: Path, *, required: bool) -> None:
            self.directory = directory
            self.required = required
            self.name: str | None = None
            self._attempted = False

        def get(self) -> str | None:
            if not self._attempted:
                self._attempted = True
                name = f".miramedia-move-probe-{uuid4().hex}"
                try:
                    fd = os.open(
                        self.directory / name,
                        os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                        0o600,
                    )
                except OSError:
                    log.debug(
                        "Cannot create move probe in %s", self.directory, exc_info=True
                    )
                else:
                    self.name = name  # set before close so remove() cleans up
                    os.close(fd)
            return self.name

        def remove(self) -> None:
            if self.name is None:
                return
            try:
                (self.directory / self.name).unlink(missing_ok=True)
            except OSError:
                log.debug(
                    "Cannot remove move probe in %s", self.directory, exc_info=True
                )

    @classmethod
    def _move_root_samefile(
        cls, left: Path, right: Path, probe: _MoveRootProbe
    ) -> bool:
        try:
            left_stat = left.stat()
            right_stat = right.stat()
        except FileNotFoundError:
            return False
        if left_stat.st_ino and right_stat.st_ino:
            return os.path.samestat(left_stat, right_stat)
        probe_name = probe.get()
        if probe_name is None:
            if not probe.required:
                # Metadata-only reassignment touches no files: best effort is enough.
                return cls._resolve_move_root(left) == cls._resolve_move_root(right)
            # No inode identity and no writable probe: identity is unknowable.
            # A file move must write to both roots anyway, so refuse, never guess.
            msg = "move root identity is unavailable"
            raise OSError(msg)
        return (right / probe_name).exists()

    @staticmethod
    def _move_root_suffix_prefix_equal(
        left: tuple[str, ...], right_prefix: tuple[str, ...]
    ) -> bool:
        return left == right_prefix

    @dataclass(frozen=True, slots=True)
    class _MoveRootView:
        anchor: Path
        suffix: tuple[str, ...]

    @classmethod
    def _move_root_view(cls, path: Path) -> tuple[Path, _MoveRootView]:
        resolved = cls._resolve_move_root(path)
        cls._require_resolved_path_inspectable(resolved)
        anchor = cls._deepest_existing_ancestor(resolved)
        suffix = resolved.relative_to(anchor).parts
        return resolved, cls._MoveRootView(anchor=anchor, suffix=suffix)

    @classmethod
    def _is_same_or_ancestor(
        cls, left: _MoveRootView, right: _MoveRootView, *, transfers_files: bool
    ) -> bool:
        probe = cls._MoveRootProbe(left.anchor, required=transfers_files)
        try:
            current = right.anchor
            while True:
                if not left.suffix and cls._move_root_samefile(
                    left.anchor, current, probe
                ):
                    return True
                parent = current.parent
                if parent == current:
                    break
                current = parent

            for prefix_len in range(1, len(right.suffix) + 1):
                missing_prefix = right.suffix[:prefix_len]
                if cls._move_root_samefile(
                    left.anchor, right.anchor, probe
                ) and cls._move_root_suffix_prefix_equal(left.suffix, missing_prefix):
                    return True
            return False
        finally:
            probe.remove()

    @classmethod
    def _validate_move_roots(cls, old_root: Path, new_root: Path) -> bool:
        """Reject unsafe moves; return whether the source root exists.

        The caller must use this answer, not a later ``exists()`` check, so a
        source that appears after validation is never copied unvalidated.
        """
        separate = cls._MOVE_ROOTS_SEPARATE_MSG
        verify = cls._MOVE_ROOTS_VERIFY_MSG
        try:
            resolved_old, src = cls._move_root_view(old_root)
            resolved_new, dst = cls._move_root_view(new_root)
        except ValueError:
            raise
        except OSError as exc:
            raise ValueError(verify) from exc

        if resolved_old == resolved_new:
            raise ValueError(separate)

        # A missing source root only reassigns the library; nothing is copied.
        transfers_files = not src.suffix
        try:
            overlaps = cls._is_same_or_ancestor(
                src, dst, transfers_files=transfers_files
            ) or cls._is_same_or_ancestor(dst, src, transfers_files=transfers_files)
        except OSError as exc:
            raise ValueError(verify) from exc
        if overlaps:
            raise ValueError(separate)
        return transfers_files

    @staticmethod
    def _link_tree(src_root: Path, dst_root: Path) -> tuple[int, list[str]]:
        """Link or copy each file. A second run accepts the files of the first run.

        A file with the same name and another size belongs to somebody else, so
        it is an error and not replaced.
        """
        local_moved = 0
        local_errors: list[str] = []
        for source in src_root.rglob("*"):
            if not source.is_file():
                continue
            rel = source.relative_to(src_root)
            target = dst_root / rel
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                import_file(target_file=target, source_file=source, overwrite=False)
                local_moved += 1
            except (DiskSpaceError, ImportConflictError, OSError) as exc:
                local_errors.append(f"{rel}: {exc}")
        return local_moved, local_errors

    async def _download_first_valid(
        self,
        results: list[IndexerQueryResult],
        label: str,
        download: Callable[[IndexerQueryResult], Awaitable[object]],
    ) -> IndexerQueryResult | None:
        """Start the first release that the checks and the client accept.

        Return ``None`` when the checks rejected each one. A Usenet release without
        a Usenet client counts as rejected.
        """
        from miramedia.exceptions import (
            DownloadClientNotConfiguredError,
            MediaSkippedError,
            NoVideoFilesError,
            UnsafeTorrentTitleError,
        )
        from miramedia.torrents.recovery import (
            AcquisitionAlreadyLinkedError,
            AcquisitionOutcomeUnknownError,
        )

        failure: Exception | None = None
        failures = 0
        no_client: set[bool] = set()
        for candidate in results:
            if candidate.usenet in no_client:
                continue
            log.info("Auto-download: downloading %s: %s", label, candidate.title)
            try:
                await download(candidate)
            except AcquisitionAlreadyLinkedError:
                return candidate
            except AcquisitionOutcomeUnknownError:
                # An accepted add can lose its reply. Never send a second candidate.
                raise
            except (
                NoVideoFilesError,
                UnsafeTorrentTitleError,
                MediaSkippedError,
            ) as exc:
                log.info("Auto-download: skipping %s: %s", candidate.title, exc)
            except DownloadClientNotConfiguredError as exc:
                no_client.add(candidate.usenet)
                log.info("Auto-download: skipping %s: %s", candidate.title, exc)
                if not candidate.usenet:
                    failure = exc
            except Exception as exc:
                failure = exc
                failures += 1
                log.warning(
                    "Auto-download: could not start %s", candidate.title, exc_info=True
                )
                if failures == _MAX_START_FAILURES:
                    break
            else:
                return candidate
        if failure is not None:
            raise failure
        return None

    def check_library_name(self, library: str) -> None:
        if library not in self._valid_library_names():
            raise BadRequestError(self._unknown_library_message(library))

    async def move_media_library(
        self,
        media: TMedia,
        target_library: str,
        *,
        delete_source: bool = True,
    ) -> LibraryMoveResult:
        """Re-home a title's directory under a different configured library."""
        if target_library not in self._valid_library_names():
            raise ValueError(self._unknown_library_message(target_library))

        if self._media_library_name(media) == target_library:
            return LibraryMoveResult(
                moved=0, skipped=True, reason="already in target library"
            )

        old_root = await asyncio.to_thread(self.get_root_media_directory, media)
        original_library = media.library
        media.library = target_library
        try:
            new_root = await asyncio.to_thread(self.get_root_media_directory, media)
        finally:
            media.library = original_library

        from miramedia.database import release_session_before_external_io

        await release_session_before_external_io(self.media_repository.db)
        source_exists = await asyncio.to_thread(
            self._validate_move_roots, old_root, new_root
        )

        if not source_exists:
            await self._set_media_library(self._media_id(media), target_library)
            return LibraryMoveResult(
                moved=0, skipped=True, reason="source directory missing"
            )

        new_root.mkdir(parents=True, exist_ok=True)

        moved, errors = await asyncio.to_thread(self._link_tree, old_root, new_root)

        if errors:
            log.warning(
                "%s partial: %d errors", self._move_library_log_label(), len(errors)
            )
            return LibraryMoveResult(
                moved=moved,
                errors=errors,
                old_root=str(old_root),
                new_root=str(new_root),
                library_changed=False,
            )

        await self._set_media_library(self._media_id(media), target_library)

        if delete_source:
            try:
                await asyncio.to_thread(shutil.rmtree, old_root)
            except OSError as exc:
                errors.append(f"remove source: {exc}")

        return LibraryMoveResult(
            moved=moved,
            errors=errors,
            old_root=str(old_root),
            new_root=str(new_root),
            library_changed=True,
        )

    async def reconcile_orphaned_failed_imports(self) -> int:
        """Heal ghost failed file rows whose library file is already on disk."""
        orphans = await self._get_orphaned_failed_files()
        healed = 0
        for file_row in orphans:
            if await self._resolve_media_file_path(file_row) is None:
                continue
            await self._update_media_file_import_status(
                file_id=file_row.id, status=ImportOutcome.imported, error=None
            )
            healed += 1
        if healed:
            log.info(
                "Reconciled %d ghost failed %s import(s) to imported",
                healed,
                self._reconcile_orphan_log_noun(),
            )
        return healed

    async def store_folder_names(self) -> None:
        """Store the folder on disk of each imported title that has none stored."""
        from miramedia.database import release_session_before_external_io

        rows = await self.media_repository.get_title_folder_rows(
            without_folder_name=True
        )
        if not rows:
            return
        await release_session_before_external_io(self.media_repository.db)

        def _existing() -> dict[UUID, str]:
            roots = {row.id: self.get_root_media_directory(row) for row in rows}
            return {title: root.name for title, root in roots.items() if root.is_dir()}

        await self.media_repository.set_folder_names(await asyncio.to_thread(_existing))

    async def _mark_torrent_import_failed(
        self, torrent_id: TorrentId, error: str
    ) -> None:
        """Stamp every file of ``torrent_id`` failed_io in a fresh session."""
        try:
            async with self._bg_service() as svc:
                files = await self._iter_torrent_import_files(svc, torrent_id)
                for f in files:
                    if f.import_status == ImportOutcome.imported:
                        continue
                    await self._stamp_file_import_failed(svc, f.id, error)
        except Exception:
            log.exception("Failed to mark torrent %s import failed", torrent_id)

    async def _handle_stuck_import(self, torrent: Torrent) -> None:
        """React when no file of the download gets another automatic import."""
        if not await self.torrent_service.import_gave_up(torrent):
            return
        media = await self._get_media_of_torrent(self, torrent)
        if media is None:
            return
        if MiraMediaConfig().misc.replace_lost_files and _wants_automatic_download(
            media
        ):
            await self._replace_failed_download(torrent, media)
        elif self.notification_service:
            await self.notification_service.send_notification_to_all_providers(
                title="Import needs your help",
                message=(
                    f"No file of {torrent.title!r} matches {media.name} ({media.year}). "
                    "MiraMedia does not try again. Select the files in Imports, or "
                    "delete the download."
                ),
                event_key=f"import-stuck:{torrent.id}",
            )

    async def _replace_failed_download(self, torrent: Torrent, media: TMedia) -> None:
        """Make room for another release when the import of this one finally failed."""
        try:
            await self.torrent_service.replace_failed_download(torrent)
        except Exception:
            log.exception("Could not replace the failed download %s", torrent.title)
            return
        log.warning("Blocked %s, because its import finally failed", torrent.title)
        if self.notification_service:
            await self.notification_service.send_notification_to_all_providers(
                title="Release replaced",
                message=(
                    f"No file of {torrent.title!r} matches {media.name} ({media.year}). "
                    "The release is blocked, and the next automatic download looks "
                    "for another one."
                ),
            )

    async def import_all_torrents(self) -> None:
        """Iterate ready torrents and import each in a fresh bg session."""
        async with self._bg_service() as svc:
            await svc.reconcile_orphaned_failed_imports()
            await svc.store_folder_names()

        torrents = await self.torrent_service.get_finished_torrents()
        finished = [t for t in torrents if t.status == TorrentStatus.finished]
        ready_items: list[tuple[TorrentId, str]] = []
        if finished:
            imported_map = await self.torrent_service.bulk_check_torrents_imported(
                [t.id for t in finished]
            )
            for t in finished:
                if imported_map.get(t.id, False):
                    continue
                if not await self.torrent_service.is_due_for_retry(t):
                    await self._handle_stuck_import(t)
                    continue
                # Preload filters media-less torrents; loop re-resolves per item.
                media = await self._get_media_of_torrent(self, t)
                if media is None:
                    continue
                ready_items.append((t.id, t.title))

        from miramedia.database import release_session_before_external_io

        # The loop below does slow file I/O in per-item fresh sessions; the
        # entry session must not sit idle-in-transaction across it.
        await release_session_before_external_io(
            self.torrent_service.torrent_repository.db
        )

        imported_count = 0
        for torrent_id, torrent_title in ready_items:
            media: TMedia | None = None
            try:
                async with self._bg_service() as fresh_svc:
                    t = await fresh_svc.torrent_service.torrent_repository.get_torrent_by_id(
                        torrent_id=torrent_id
                    )
                    if t is None:
                        continue
                    # Re-resolve on the fresh session — only for items that passed
                    # the preload filter; avoids detached ORM instances and stale
                    # snapshots when several torrents share one title.
                    media = await self._get_media_of_torrent(fresh_svc, t)
                    if media is None:
                        continue
                    await self._import_media_from_torrent(fresh_svc, t, media)
                imported_count += 1
            except ConflictError:
                log.info(
                    "Skipping %s in this sweep: its files are in use", torrent_title
                )
            except Exception as exc:  # noqa: BLE001
                self._log_import_all_failure(torrent_title, media, exc)
                await self._mark_torrent_import_failed(
                    torrent_id, "Import raised; see logs."
                )
        if imported_count:
            self._invalidate_disk_scan_cache()
            self._import_all_success_log(imported_count)

    async def _store_manual_refresh(
        self,
        media: TMedia,
        provider: AbstractMetadataProvider,
        *,
        fresh_data: TMedia | None = None,
    ) -> None:
        if not await self._refresh_update_metadata(
            media, provider, fresh_data=fresh_data
        ):
            msg = "The metadata provider returned no data for this title."
            raise MetadataProviderUnavailableError(msg)
        await self.media_repository.stamp_metadata_check(self._media_id(media))

    async def refresh_metadata_with_fallback(self, media: TMedia) -> None:
        """Refresh metadata using the best enabled provider.

        An empty answer from the provider is an error, because the user would
        otherwise see "refreshed" for a title that did not change.
        """
        from miramedia.database import release_session_before_external_io
        from miramedia.metadata.cache import forced_metadata_refresh
        from miramedia.metadata.dependencies import get_all_enabled_providers

        with forced_metadata_refresh():
            try:
                provider = _metadata_provider_for(media.metadata_provider)
            except Exception:  # noqa: BLE001
                provider = None

            if provider is not None:
                await self._store_manual_refresh(media, provider)
                return

            imdb_id = media.imdb_id
            if imdb_id:
                for p in get_all_enabled_providers():
                    await release_session_before_external_io(self.media_repository.db)
                    fresh = await asyncio.to_thread(self._metadata_by_imdb, p, imdb_id)
                    if fresh:
                        await self._store_manual_refresh(media, p, fresh_data=fresh)
                        return

            target_name = media.name.lower().strip()
            year = media.year
            for p in get_all_enabled_providers():
                try:
                    await release_session_before_external_io(self.media_repository.db)
                    results = await asyncio.to_thread(
                        self._search_provider, p, media.name
                    )
                except Exception:  # noqa: BLE001, S112
                    continue
                for result in results:
                    if result.name.lower().strip() != target_name:
                        continue
                    if year and result.year and result.year != year:
                        continue
                    await release_session_before_external_io(self.media_repository.db)
                    fresh = await asyncio.to_thread(
                        self._fetch_metadata, p, result.external_id
                    )
                    if fresh:
                        await self._store_manual_refresh(media, p, fresh_data=fresh)
                        return

            raise BadRequestError(self._refresh_not_found_message(media))

    async def _download_and_link_torrent(
        self,
        public_indexer_result_id: IndexerQueryResultId,
        media_id: TMediaId,
        override_variant: str = "",
        **link_kwargs: Any,
    ) -> Torrent:
        indexer_result = await self.indexer_service.get_result(
            result_id=public_indexer_result_id
        )
        return await self.torrent_service.download_and_link(
            indexer_result=indexer_result,
            media_type=self._torrent_media_type(),
            media_id=media_id,
            variant=override_variant,
            **self._torrent_repository_kwargs(),
            **link_kwargs,
        )


TMediaId_inv = TypeVar("TMediaId_inv", ShowId, MovieId)
TMedia_inv = TypeVar("TMedia_inv", Show, Movie)


@dataclass(frozen=True)
class MetadataRefreshHooks(Generic[TMediaId_inv, TMedia_inv]):
    bg_service: Callable[[], AbstractAsyncContextManager[Any]]
    media_noun: Literal["show", "movie"]
    get_media: Callable[[Any, TMediaId_inv], Awaitable[TMedia_inv | None]]
    update_metadata: Callable[
        [Any, TMedia_inv, AbstractMetadataProvider, Show | Movie | None],
        Awaitable[TMedia_inv | None],
    ]
    mark_failure: Callable[[TMediaId_inv, str], Awaitable[None]]
    fetch_native_metadata: Callable[
        [AbstractMetadataProvider, str, str | None], Show | Movie | None
    ]


def _metadata_failure_backoff_until() -> datetime:
    hours = max(1, int(MiraMediaConfig().metadata.failure_backoff_hours))
    return datetime.now(UTC) + timedelta(hours=hours)


async def _mark_media_metadata_failure(
    media_id: ShowId | MovieId,
    reason: str,
    *,
    bg_service: Callable[[], AbstractAsyncContextManager[Any]],
    repository_attr: Literal["show_repository", "movie_repository"],
    media_noun: Literal["show", "movie"],
) -> None:
    """Stamp a failed metadata attempt so the scheduler backs off."""
    backoff_until = _metadata_failure_backoff_until()
    try:
        async with bg_service() as svc:
            repo = getattr(svc, repository_attr)
            await repo.mark_metadata_failure(media_id, backoff_until)
        log.info(
            "Metadata refresh for %s id=%s backed off until %s (%s)",
            media_noun,
            media_id,
            backoff_until.isoformat(),
            reason,
        )
    except Exception:
        log.exception(
            "Failed to mark %s metadata failure for id=%s", media_noun, media_id
        )


async def _try_update_media_metadata_id_impl(
    media_id: TMediaId_inv,
    *,
    hooks: MetadataRefreshHooks[TMediaId_inv, TMedia_inv],
) -> None:
    """Refresh metadata for a single title in a fresh bg session."""
    from miramedia.database import release_session_before_external_io
    from miramedia.metadata.dependencies import resolve_metadata_provider

    repo_attr = f"{hooks.media_noun}_repository"
    try:
        async with hooks.bg_service() as svc:
            media = await hooks.get_media(svc, media_id)
            if media is None:
                return
            metadata_provider = resolve_metadata_provider(media.metadata_provider)
            if not metadata_provider:
                log.warning(
                    "No available metadata provider for %s %s, skipping update.",
                    hooks.media_noun,
                    media.name,
                )
                repo = getattr(svc, repo_attr)
                await repo.mark_metadata_failure(
                    media.id, _metadata_failure_backoff_until()
                )
                return

            fresh_data = None
            if (
                metadata_provider.name != media.metadata_provider
                and metadata_provider.name == "native"
                and not media.external_id.startswith("tt")
            ):
                if not media.imdb_id:
                    log.warning(
                        "Cannot update %s: native provider requires IMDb ID "
                        "but %s only has %s ID %s",
                        media.name,
                        hooks.media_noun,
                        media.metadata_provider,
                        media.external_id,
                    )
                    repo = getattr(svc, repo_attr)
                    await repo.mark_metadata_failure(
                        media.id, _metadata_failure_backoff_until()
                    )
                    return
                log.info(
                    "Using IMDb ID %s instead of %s ID %s for native provider lookup of %s",
                    media.imdb_id,
                    media.metadata_provider,
                    media.external_id,
                    media.name,
                )
                await release_session_before_external_io(getattr(svc, repo_attr).db)
                fresh_data = await asyncio.to_thread(
                    partial(
                        hooks.fetch_native_metadata,
                        metadata_provider,
                        media.imdb_id,
                        media.original_language,
                    )
                )

            updated_media = await hooks.update_metadata(
                svc, media, metadata_provider, fresh_data
            )
            if updated_media:
                repo = getattr(svc, repo_attr)
                await repo.stamp_metadata_check(media.id)
                log.debug(
                    "Updated %s metadata",
                    hooks.media_noun,
                    extra={hooks.media_noun: updated_media.name},
                )
            else:
                log.warning(
                    "Failed to update metadata for %s id=%s",
                    hooks.media_noun,
                    media_id,
                )
                repo = getattr(svc, repo_attr)
                await repo.mark_metadata_failure(
                    media.id, _metadata_failure_backoff_until()
                )
    except Exception as exc:
        from miramedia.metadata.utils import is_provider_unreachable

        if is_provider_unreachable(exc):
            log.warning(
                "Metadata provider unreachable for %s id=%s: %s",
                hooks.media_noun,
                media_id,
                exc,
            )
            await hooks.mark_failure(media_id, "provider unreachable")
        else:
            log.exception(
                "Failed to update metadata for %s id=%s", hooks.media_noun, media_id
            )
            await hooks.mark_failure(media_id, "unexpected failure")


async def _update_all_media_metadata_impl(
    *,
    hooks: MetadataRefreshHooks[TMediaId_inv, TMedia_inv],
    get_ids_due_for_metadata: Callable[
        [Any, datetime, int], Awaitable[Sequence[TMediaId_inv]]
    ],
    try_update_one: Callable[[TMediaId_inv], Awaitable[None]],
) -> None:
    """Per-iteration bg-service worker for metadata refresh."""
    check_interval = timedelta(hours=MiraMediaConfig().metadata.check_interval_hours)
    now = datetime.now(UTC)
    # The last run checked its titles some minutes after its start.
    cutoff = now - check_interval + timedelta(hours=1)
    batch_size = 200
    total_checked = 0
    seen_ids: set[TMediaId_inv] = set()
    log.info(
        "Updating metadata for %ss due since %s",
        hooks.media_noun,
        cutoff.isoformat(),
    )
    while True:
        async with hooks.bg_service() as svc:
            media_ids = await get_ids_due_for_metadata(svc, cutoff, batch_size)
        media_ids = [mid for mid in media_ids if mid not in seen_ids]
        if not media_ids:
            break
        total_checked += len(media_ids)
        for media_id in media_ids:
            seen_ids.add(media_id)
            await try_update_one(media_id)
    if total_checked:
        log.info("Metadata refresh checked %d %ss", total_checked, hooks.media_noun)


async def _auto_download_missing_media_impl(
    *,
    bg_service: Callable[[], AbstractAsyncContextManager[Any]],
    get_candidate_flags: Callable[
        [Any], Awaitable[Sequence[tuple[Any, bool, bool | None]]]
    ],
    try_auto_download_id: Callable[[Any, int], Awaitable[None]],
    media_noun: Literal["show", "movie"],
    max_downloads_per_item: int,
) -> None:
    """Per-iteration bg-service worker for continuous-download sweeps."""
    global_default = MiraMediaConfig().misc.continuous_download

    async with bg_service() as svc:
        rows = await get_candidate_flags(svc)
    candidate_ids = [
        media_id
        for media_id, skipped, continuous_download in rows
        if not skipped
        and (
            continuous_download is True
            or (continuous_download is None and global_default)
        )
    ]
    log.info(
        "Auto-download: checking %d %ss with continuous_download enabled",
        len(candidate_ids),
        media_noun,
    )

    for media_id in candidate_ids:
        await try_auto_download_id(media_id, max_downloads_per_item)


class AutoDownloadMediaProtocol(Protocol):
    """Structural type for shared auto-download gate helpers."""

    name: str
    skipped: bool
    continuous_download: bool | None
    auto_download_backoff_until: datetime | None


def _auto_download_backoff_hours() -> int:
    return max(MiraMediaConfig().misc.auto_download_interval_hours * 2, 12)


def _auto_download_in_active_backoff(media: Show | Movie, now_utc: datetime) -> bool:
    return (
        media.auto_download_backoff_until is not None
        and media.auto_download_backoff_until > now_utc
    )


def _log_auto_download_backoff_skip(media: Show | Movie) -> None:
    until = media.auto_download_backoff_until
    if until is None:
        return
    log.debug(
        "Auto-download: skipping %s (backoff until %s)",
        media.name,
        until.isoformat(),
    )


@dataclass(frozen=True)
class AutoDownloadIdHooks(Generic[TMediaId_inv, TMedia_inv]):
    bg_service: Callable[[], AbstractAsyncContextManager[Any]]
    media_noun: Literal["show", "movie"]
    lock_key_prefix: Literal["auto_dl_show", "auto_dl_movie"]
    get_media: Callable[[Any, TMediaId_inv], Awaitable[TMedia_inv | None]]
    run_for_media: Callable[[TMedia_inv, int], Awaitable[None]]


async def _try_auto_download_media_id_impl(
    media_id: TMediaId_inv,
    *,
    hooks: AutoDownloadIdHooks[TMediaId_inv, TMedia_inv],
    max_downloads: int = 5,
) -> None:
    """Run one continuous-download iteration for a single title."""
    from miramedia.scheduler_tasks.locks import import_sweep_lock

    lock = import_sweep_lock(f"{hooks.lock_key_prefix}:{media_id}")
    if lock.locked():
        log.debug(
            "Auto-download: %s id=%s already in progress; skipping overlapping run",
            hooks.media_noun,
            media_id,
        )
        return
    async with lock:
        try:
            async with hooks.bg_service() as svc:
                fresh = await hooks.get_media(svc, media_id)
            if fresh is None:
                return
            await hooks.run_for_media(fresh, max_downloads)
        except Exception:
            log.exception(
                "Auto-download: error processing %s id=%s",
                hooks.media_noun,
                media_id,
            )


def _is_lost(file: EpisodeFile | MovieFile) -> bool:
    """Whether the row of a file that is not on the disk can go away.

    A linked download can still import the file again.
    """
    return file.import_status == ImportOutcome.imported and file.torrent_id is None


def _wants_automatic_download(media: Show | Movie) -> bool:
    if media.skipped:
        return False
    if media.continuous_download is None:
        return MiraMediaConfig().misc.continuous_download
    return media.continuous_download


def _show_view_for_season_scope(show: Show, season_numbers: Collection[int]) -> Show:
    """Immutable show view limited to some seasons (request fulfillment)."""
    if not season_numbers:
        return show
    seasons = [s for s in show.seasons if int(s.number) in season_numbers]
    return show.model_copy(update={"seasons": seasons})


async def _auto_download_for_show_impl(  # noqa: C901
    show: Show, max_downloads: int, *, season_numbers: Collection[int] = ()
) -> None:
    """Self-contained auto-download for a single show."""
    from miramedia.background_services import bg_show_service

    show = _show_view_for_season_scope(show, season_numbers)

    if show.skipped:
        log.debug("Auto-download: skipping %s (show marked as skipped)", show.name)
        return
    global_cd = MiraMediaConfig().misc.continuous_download
    if show.continuous_download is False:
        log.debug(
            "Auto-download: skipping %s (continuous_download disabled)", show.name
        )
        return
    if show.continuous_download is None and not global_cd:
        log.debug(
            "Auto-download: skipping %s (no per-show override, global disabled)",
            show.name,
        )
        return

    now_utc = datetime.now(UTC)
    if _auto_download_in_active_backoff(show, now_utc):
        _log_auto_download_backoff_skip(show)
        return

    today = now_utc.astimezone(configured_timezone()).date()
    missing_by_season: dict[int, list[int]] = {}
    config = MiraMediaConfig()
    rule = upgrade_rule(show, config, enabled=config.misc.episode_quality_upgrades)
    if checked_recently(show):
        rule = None
    # The episodes that can get a better file, with the grade of the best file.
    upgrades: dict[int, dict[int, tuple[Grade, list[EpisodeFile]]]] = {}
    first_regular_season = min(
        (
            int(season.number)
            for season in show.seasons
            if season.number > 0 and season.episodes
        ),
        default=0,
    )
    latest_aired_season = max(
        (
            int(season.number)
            for season in show.seasons
            if season.number > 0
            and any(
                episode.air_date is not None and episode.air_date <= today
                for episode in season.episodes
            )
        ),
        default=0,
    )
    auto_download_through_season = max(first_regular_season, latest_aired_season)

    async with bg_show_service() as snap:
        active_torrents = await snap.show_repository.get_torrents_by_show_id(
            show_id=show.id
        )
        active_count = 0
        if active_torrents:
            imported_map = await snap.torrent_service.bulk_check_torrents_imported(
                [t.id for t in active_torrents]
            )
            active_count = sum(1 for imported in imported_map.values() if not imported)
        if active_count > 0:
            log.debug(
                "Auto-download: show %s has %s active downloads, skipping",
                show.name,
                active_count,
            )
            return

        # A folder that is absent can mean that the disk is not mounted.
        show_dir_exists = await asyncio.to_thread(
            lambda: snap.get_root_show_directory(show).is_dir()
        )
        lost_file_ids: list[UUID] = []
        for season in show.seasons:
            if season.skipped:
                continue
            if season.number > auto_download_through_season > 0:
                log.debug(
                    "Auto-download: skipping %s S%02d (no episode has aired)",
                    show.name,
                    season.number,
                )
                continue
            season_dir = await asyncio.to_thread(
                snap.get_root_season_directory, show, season.number
            )
            season_files = await asyncio.to_thread(
                snap._scan_season_video_files, season_dir
            )
            for episode in season.episodes:
                if episode.skipped:
                    continue
                if episode.air_date is not None and episode.air_date > today:
                    continue
                if not snap._episode_downloaded_from_cache(
                    show=show,
                    episode=episode,
                    season_number=season.number,
                    season_files=season_files,
                ):
                    lost = episode.episode_files
                    if lost and not (
                        show_dir_exists and config.misc.replace_lost_files
                    ):
                        continue
                    if any(not _is_lost(file) for file in lost):
                        continue
                    lost_file_ids += [file.id for file in lost]
                    missing_by_season.setdefault(season.number, []).append(
                        episode.number
                    )
                elif rule is not None and season.number > 0:
                    # The title of a special seldom has its episode number.
                    files = episode.episode_files
                    best = rule.best(
                        f for f in files if f.import_status == ImportOutcome.imported
                    )
                    if best is not None and not rule.satisfied(best):
                        upgrades.setdefault(season.number, {})[episode.number] = (
                            best,
                            files,
                        )

        if lost_file_ids:
            log.info(
                "Auto-download: %d file(s) of %s are lost; searching again",
                len(lost_file_ids),
                show.name,
            )
            await snap.show_repository.delete_episode_files(lost_file_ids)
            await refresh_media_state(snap.show_repository.db, show_id=show.id)

    if not missing_by_season:
        log.debug("Auto-download: no missing episodes for %s", show.name)
        if rule is not None and upgrades:
            await _upgrade_episodes(show, rule, upgrades, max_downloads)
        return

    log.info(
        "Auto-download: %s has missing episodes in %s season(s)",
        show.name,
        len(missing_by_season),
    )

    downloads_started = 0
    had_blocked_only = False
    had_unblocked = False

    for season_number in sorted(missing_by_season.keys()):
        missing_episodes = sorted(missing_by_season[season_number])
        if downloads_started >= max_downloads:
            break

        season = next((s for s in show.seasons if s.number == season_number), None)
        if season is None:
            continue

        total_episodes = len(season.episodes)
        missing_count = len(missing_episodes)

        if season_number != 0 and missing_count > total_episodes / 2:
            try:
                async with bg_show_service() as iter_svc:
                    results = await iter_svc.get_all_available_torrents_for_a_season(
                        season_number=season_number, show_id=show.id
                    )
                    season_packs = [r for r in results if not r.episode]
                    raw_count = len(season_packs)
                    season_packs = await iter_svc.torrent_service.filter_deny_listed(
                        season_packs
                    )
                    if season_packs:
                        had_unblocked = True
                    elif raw_count:
                        had_blocked_only = True
                    if season_packs:
                        picked = await iter_svc._auto_download_first_valid(
                            results=season_packs,
                            show=show,
                            label=f"season pack S{season_number:02d}",
                        )
                        if picked is not None:
                            downloads_started += 1
                            if iter_svc.notification_service:
                                await iter_svc.notification_service.send_notification_to_all_providers(
                                    title="Auto-download started",
                                    message=(
                                        f"Downloading season pack S{season_number:02d} "
                                        f"of {show.name} ({show.year}): {picked.title}"
                                    ),
                                )
                            continue
            except Exception:
                log.exception(
                    "Auto-download: failed to find season pack for %s S%02d",
                    show.name,
                    season_number,
                )

        for ep_number in missing_episodes:
            if downloads_started >= max_downloads:
                break
            try:
                async with bg_show_service() as iter_svc:
                    results = await iter_svc.get_all_available_torrents_for_an_episode(
                        season_number=season_number,
                        episode_number=ep_number,
                        show_id=show.id,
                    )
                    raw_count = len(results)
                    results = await iter_svc.torrent_service.filter_deny_listed(results)
                    if results:
                        had_unblocked = True
                    elif raw_count:
                        had_blocked_only = True
                    if not results:
                        log.debug(
                            "Auto-download: no results for %s S%02dE%02d",
                            show.name,
                            season_number,
                            ep_number,
                        )
                        continue

                    picked = await iter_svc._auto_download_first_valid(
                        results=results,
                        show=show,
                        label=f"S{season_number:02d}E{ep_number:02d}",
                        episode_target=(
                            (season_number, ep_number) if season_number == 0 else None
                        ),
                    )
                    if picked is None:
                        continue
                    downloads_started += 1

                    if iter_svc.notification_service:
                        await iter_svc.notification_service.send_notification_to_all_providers(
                            title="Auto-download started",
                            message=(
                                f"Downloading {show.name} ({show.year}) "
                                f"S{season_number:02d}E{ep_number:02d}: {picked.title}"
                            ),
                        )
            except Exception:
                log.exception(
                    "Auto-download: failed to download %s S%02dE%02d",
                    show.name,
                    season_number,
                    ep_number,
                )

    if rule is not None and upgrades and downloads_started < max_downloads:
        await _upgrade_episodes(show, rule, upgrades, max_downloads - downloads_started)

    try:
        if downloads_started > 0:
            if show.auto_download_backoff_until is not None:
                async with bg_show_service() as backoff_svc:
                    await backoff_svc.show_repository.set_auto_download_backoff(
                        show.id,
                        None,
                    )
        elif had_blocked_only and not had_unblocked:
            until = now_utc + timedelta(hours=_auto_download_backoff_hours())
            async with bg_show_service() as backoff_svc:
                await backoff_svc.show_repository.set_auto_download_backoff(
                    show.id, until
                )
            log.info(
                "Auto-download: %s — all candidate(s) deny-listed across sweeps, backing off until %s",
                show.name,
                until.isoformat(),
            )
    except Exception:
        log.exception("Auto-download: failed to update backoff state for %s", show.name)


async def _upgrade_episodes(
    show: Show,
    rule: UpgradeRule,
    upgrades: dict[int, dict[int, tuple[Grade, list[EpisodeFile]]]],
    max_downloads: int,
) -> None:
    """Search each season one time, and start a better release of its episodes.

    A pack is no upgrade: it can contain episodes that need no better file.
    """
    from miramedia.background_services import bg_show_service

    async with bg_show_service() as svc:
        await svc.show_repository.stamp_quality_upgrade_check(show.id)

    started = 0
    for season_number, episodes in sorted(upgrades.items()):
        if started >= max_downloads:
            break
        try:
            async with bg_show_service() as svc:
                results = await svc.get_all_available_torrents_for_a_season(
                    season_number=season_number, show_id=show.id
                )
                results = await svc.torrent_service.filter_deny_listed(results)
                for number, (best, files) in sorted(episodes.items()):
                    if started >= max_downloads:
                        break
                    better = rule.better(
                        (
                            r
                            for r in results
                            if r.season == [season_number] and r.episode == [number]
                        ),
                        best,
                        files,
                    )
                    if not better:
                        continue
                    label = f"S{season_number:02d}E{number:02d}"
                    picked = await svc._auto_download_first_valid(
                        results=better,
                        show=show,
                        label=label,
                        variant=lambda release, files=files: rule.variant(
                            release, files
                        ),
                    )
                    if picked is None:
                        continue
                    started += 1
                    if svc.notification_service:
                        await (
                            svc.notification_service.send_notification_to_all_providers(
                                title="Quality upgrade started",
                                message=(
                                    f"Upgrading {show.name} ({show.year}) {label}: "
                                    f"{picked.title}"
                                ),
                            )
                        )
        except Exception:
            log.exception(
                "Quality upgrade: failed for %s S%02d", show.name, season_number
            )


async def _auto_download_for_movie_impl(movie: Movie, max_downloads: int) -> None:
    """Self-contained auto-download for a single movie."""
    _ = max_downloads
    from miramedia.background_services import bg_movie_service
    from miramedia.database import release_session_before_external_io

    today = datetime.now(configured_timezone()).date()
    async with bg_movie_service() as svc:
        fresh = await svc.movie_repository.get_movie_by_id(movie_id=movie.id)
        if fresh is None:
            return
        if fresh.skipped:
            return
        if fresh.continuous_download is False:
            log.debug(
                "Auto-download: skipping %s (continuous_download disabled)",
                fresh.name,
            )
            return
        if fresh.release_date is not None and fresh.release_date > today:
            log.debug(
                "Auto-download: skipping %s (release date %s in the future)",
                fresh.name,
                fresh.release_date,
            )
            return

        now_utc = datetime.now(UTC)
        if _auto_download_in_active_backoff(fresh, now_utc):
            _log_auto_download_backoff_skip(fresh)
            return

        config = MiraMediaConfig()
        rule = upgrade_rule(fresh, config, enabled=config.misc.quality_upgrades)
        downloaded = await svc.is_movie_downloaded(movie=fresh)
        if downloaded and (rule is None or checked_recently(fresh)):
            return

        movie_files = await svc.movie_repository.get_movie_files_by_movie_id(
            movie_id=fresh.id
        )
        active_torrents = [
            mf
            for mf in movie_files
            if mf.torrent_id is not None and mf.import_status != ImportOutcome.imported
        ]
        if active_torrents:
            log.debug(
                "Auto-download: movie %s has active downloads, skipping",
                fresh.name,
            )
            return

        if not downloaded and config.misc.replace_lost_files:
            lost = [file for file in movie_files if _is_lost(file)]
            # A folder that is absent can mean that the disk is not mounted.
            if lost and await asyncio.to_thread(
                lambda: svc.get_movie_root_path(movie=fresh).is_dir()
            ):
                log.info("Auto-download: the file of %s is lost", fresh.name)
                for file in lost:
                    await svc.movie_repository.delete_movie_file(file.id)
                await refresh_media_state(svc.movie_repository.db, movie_id=fresh.id)
                movie_files = [file for file in movie_files if file not in lost]

        best: Grade | None = None
        if downloaded and rule is not None:
            best = rule.best(await svc.get_on_disk_movie_files(movie=fresh))
            if best is None or rule.satisfied(best):
                log.debug(
                    "Quality upgrade: nothing to do for %s (best=%s cutoff=%s)",
                    fresh.name,
                    best,
                    rule.cutoff.name,
                )
                return
            await svc.movie_repository.stamp_quality_upgrade_check(fresh.id)

        await release_session_before_external_io(svc.movie_repository.db)

        raw_results = await svc.get_all_available_torrents_for_movie(movie=fresh)
        results = await svc.torrent_service.filter_deny_listed(raw_results)
        if best is not None and rule is not None:
            results = rule.better(results, best, movie_files)
            if not results:
                log.info(
                    "Quality upgrade: no better release of %s in %d result(s)",
                    fresh.name,
                    len(raw_results),
                )
                return
        else:
            # A missing or renamed path can leave a file row behind. Auto-download
            # uses the empty variant, and _link_movie rejects an occupied pair.
            occupied = {mf.quality for mf in movie_files if mf.variant == ""}
            free = [r for r in results if r.quality not in occupied]
            if results and not free:
                log.info(
                    "Auto-download: all eligible qualities already linked for movie id=%s",
                    fresh.id,
                )
                return
            results = free
        if not results:
            if raw_results:
                until = now_utc + timedelta(hours=_auto_download_backoff_hours())
                await svc.movie_repository.set_auto_download_backoff(fresh.id, until)
                log.info(
                    "Auto-download: %s — all %d candidate(s) deny-listed, backing off until %s",
                    fresh.name,
                    len(raw_results),
                    until.isoformat(),
                )
            else:
                log.debug("Auto-download: no results for %s", fresh.name)
            return

        if fresh.auto_download_backoff_until is not None:
            await svc.movie_repository.set_auto_download_backoff(fresh.id, None)

        upgrade = best is not None and rule is not None
        picked = await svc._try_download_first_valid(
            results=results,
            movie=fresh,
            variant=(lambda release: rule.variant(release, movie_files))
            if best is not None and rule is not None
            else None,
        )
        if picked is None:
            log.info("Auto-download: no usable release of %s", fresh.name)
            return
        if svc.notification_service:
            await svc.notification_service.send_notification_to_all_providers(
                title="Quality upgrade started" if upgrade else "Auto-download started",
                message=(
                    f"{'Upgrading' if upgrade else 'Downloading'} "
                    f"{fresh.name} ({fresh.year}): {picked.title}"
                ),
            )
