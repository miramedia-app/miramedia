"""Imports service.

Composes per-torrent import status (already produced by ``TorrentService``)
and library-scan candidates (cached in ``scan_result_cache``) into a single
import stream, grouped into four user-facing tabs:

* ``review``  — needs human decision (ambiguous / no-match torrents + scan)
* ``retry``   — stuck or currently retrying download imports
* ``done``    — recently imported torrents (confirmation log)
* ``all``     — every ImportItem

The service does not own the import or scan logic itself; it delegates to
``TorrentService`` / ``ShowService`` / ``MovieService`` and surfaces a thin
unified API for the imports UI.
"""

from __future__ import annotations

import asyncio
import logging
import types
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from miramedia.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    UnprocessableEntityError,
)
from miramedia.file_status import (
    STUCK_IMPORT_ATTEMPTS,
    ImportOutcome,
    can_auto_retry_import,
)
from miramedia.imports.repository import ImportsRepository, ScanClaimResult
from miramedia.imports.scan_resolve import (
    validate_scan_resolve_request,
    validate_scan_resolve_target,
)
from miramedia.imports.schemas import (
    IgnoreRequest,
    ImportCounts,
    ImportItem,
    ImportTab,
    IntegrityImportItem,
    MediaImportItem,
    PaginatedImports,
    ResolveImportTaskPayload,
    ResolveRequest,
    ResolveResult,
    ScanImportItem,
    ScanResult,
    ScanRunState,
    ScanRunStatus,
    ScanTriggerResult,
    TorrentImportItem,
    TorrentResolveAction,
)
from miramedia.imports.source_folder import existing_source_folder
from miramedia.media_paths import (
    PathNotDirectoryError,
    PathNotFoundError,
    PathOutsideRootsError,
    library_roots_for_media_type,
    resolve_path_within_roots,
)
from miramedia.movies.service import MovieService
from miramedia.owned_tasks import wait_owned
from miramedia.shows.service import ShowService
from miramedia.torrents.schemas import (
    ImportFileDetail,
    ImportProgress,
    ImportStatusEntry,
    MediaType,
)
from miramedia.torrents.service import TorrentService

if TYPE_CHECKING:
    from miramedia.torrents.models import TorrentHistory

log = logging.getLogger(__name__)

_SCAN_ENTRY_NOT_FOUND = "scan entry not found"
_SCAN_ENTRY_NOT_ELIGIBLE = "scan entry not eligible"
_TORRENT_ID_MUST_BE_UUID = "torrent id must be a uuid"
_IMPORT_NOT_QUEUED = "failed to queue import"

_IMPORT_ITEM_ADAPTER = TypeAdapter(ImportItem)


class ImportsService:
    def __init__(
        self,
        *,
        repository: ImportsRepository,
        torrent_service: TorrentService,
        show_service: ShowService,
        movie_service: MovieService,
    ) -> None:
        self.repository = repository
        self.torrent_service = torrent_service
        self.show_service = show_service
        self.movie_service = movie_service

    # ---- listing ----------------------------------------------------------

    async def list_imports(
        self,
        *,
        tab: ImportTab,
        offset: int,
        limit: int,
        include_integrity: bool = False,
        q: str | None = None,
    ) -> PaginatedImports:
        from miramedia.imports.queue.sync import list_queue_page_for_request

        db = self.repository.db
        payloads, total = await list_queue_page_for_request(
            db,
            self,
            tab=tab,
            offset=offset,
            limit=limit,
            include_integrity=include_integrity,
            q=q,
        )
        items = [_IMPORT_ITEM_ADAPTER.validate_python(p) for p in payloads]
        return PaginatedImports(
            items=items,
            total=total,
            offset=offset,
            limit=limit,
        )

    async def get_counts(self, *, include_integrity: bool = False) -> ImportCounts:
        from miramedia.imports.queue.sync import count_queue_by_tab_for_request

        db = self.repository.db
        by_tab = await count_queue_by_tab_for_request(
            db, self, include_integrity=include_integrity
        )
        return ImportCounts(
            review=by_tab.get(ImportTab.review.value, 0),
            retry=by_tab.get(ImportTab.retry.value, 0),
            done=by_tab.get(ImportTab.done.value, 0),
            all=by_tab.get(ImportTab.all.value, 0),
            importing=await self.repository.count_queued_scans(),
            import_total=await self.repository.get_import_batch_total(),
        )

    async def _collect_items(
        self,
    ) -> list[TorrentImportItem | ScanImportItem | IntegrityImportItem]:
        out: list[TorrentImportItem | ScanImportItem | IntegrityImportItem] = []

        entries = await self.torrent_service.build_all_import_status_entries()
        for entry in entries:
            if entry.progress.total == 0:
                continue
            out.append(
                TorrentImportItem(
                    id=str(entry.torrent_id),
                    entry=entry,
                    backoff_seconds=self._backoff_seconds(entry),
                )
            )

        # Scan items: read the persisted cache, not the filesystem.
        for raw in await self.repository.list_scan_cache():
            try:
                result = ScanResult.model_validate(raw)
            except Exception:
                log.exception("Skipping corrupt scan_result_cache row")
                continue
            out.append(ScanImportItem(id=result.directory, result=result))

        # Done entries are torrent-independent: they come from the durable
        # ``torrent_history`` log, so successful imports survive
        # cleanup_after_import deleting the live torrent row.
        out.extend(await self._collect_history_items())

        out.extend(await self._collect_integrity_items())
        return out

    async def _collect_integrity_items(self) -> list[IntegrityImportItem]:
        """All integrity-audit mismatches, as needs-review rows.

        The queue stores every mismatch (they are rare — bit-rot on imported
        files); superuser gating happens at page/count time via
        ``include_integrity``, not here.
        """
        from miramedia.torrents.integrity import INTEGRITY_MISMATCH_MAX_LIMIT

        items: list[IntegrityImportItem] = []
        offset = 0
        while True:
            try:
                page = await self.torrent_service.list_integrity_mismatches(
                    offset=offset,
                    limit=INTEGRITY_MISMATCH_MAX_LIMIT,
                    show_service=self.show_service,
                    movie_service=self.movie_service,
                )
            except Exception:
                # A failing audit listing must not blank the torrent/scan rows.
                log.exception("Failed to collect integrity mismatches for queue")
                return items
            items.extend(
                IntegrityImportItem(
                    id=f"integrity:{m.media_type}:{m.file_id}",
                    mismatch=m,
                )
                for m in page.items
            )
            if page.next_offset is None:
                break
            offset = page.next_offset
        return items

    async def build_scan_import_item(self, directory: str) -> ScanImportItem | None:
        cache_row = await self.repository.get_scan_cache_entry(directory)
        if cache_row is None:
            return None
        try:
            result = ScanResult.model_validate(cache_row)
        except Exception:
            log.exception("Skipping corrupt scan_result_cache row for %s", directory)
            return None
        return ScanImportItem(id=result.directory, result=result)

    async def build_media_import_item(
        self, history_id: uuid.UUID
    ) -> MediaImportItem | None:
        from miramedia.torrents.schemas import TorrentHistoryOutcome

        history = (
            await self.torrent_service.torrent_repository.get_torrent_history_by_id(
                history_id
            )
        )
        if history is None or history.outcome != TorrentHistoryOutcome.imported.value:
            return None
        return self._media_import_item_from_history(history)

    async def build_integrity_import_item(
        self, *, media_type: str, file_id: uuid.UUID
    ) -> IntegrityImportItem | None:
        from miramedia.imports.queue.projector import integrity_ref_id
        from miramedia.torrents.schemas import MediaType

        mismatch = await self.torrent_service.get_integrity_mismatch(
            media_type=MediaType(media_type),
            file_id=file_id,
            show_service=self.show_service,
            movie_service=self.movie_service,
        )
        if mismatch is None:
            return None
        return IntegrityImportItem(
            id=integrity_ref_id(media_type, file_id),
            mismatch=mismatch,
        )

    def _media_import_item_from_history(
        self, h: TorrentHistory
    ) -> MediaImportItem | None:
        if not h.media_type:
            return None
        try:
            files = [ImportFileDetail.model_validate(f) for f in (h.files or [])]
        except Exception:
            files = []
        progress = ImportProgress(
            total=h.files_total,
            imported=h.files_imported,
            last_attempt_at=h.imported_at,
        )
        return MediaImportItem(
            id=str(h.id),
            media_type=MediaType(h.media_type),
            media_name=h.media_name or h.title,
            media_year=h.media_year,
            torrent_title=h.title or "",
            imported_at=h.imported_at,
            progress=progress,
            files=files,
        )

    async def _collect_history_items(self) -> list[MediaImportItem]:
        items: list[MediaImportItem] = []
        rows = await self.torrent_service.torrent_repository.list_imported_torrent_history()
        for h in rows:
            item = self._media_import_item_from_history(h)
            if item is not None:
                items.append(item)
        return items

    def _tab_matches(
        self,
        item: TorrentImportItem
        | ScanImportItem
        | MediaImportItem
        | IntegrityImportItem,
        tab: ImportTab,
    ) -> bool:
        # A fully-imported live torrent is represented by its torrent_history
        # row (kind=media). Hide the live torrent from every tab so Done isn't
        # duplicated and All doesn't show both the torrent and its history.
        if isinstance(item, TorrentImportItem) and item.entry.progress.all_imported:
            return False

        if tab == ImportTab.all:
            return True

        if isinstance(item, IntegrityImportItem):
            # A corrupt file needs a human decision → Review.
            return tab == ImportTab.review

        if isinstance(item, ScanImportItem):
            # Imported scans are finished → Done; pending ones need a human
            # pick → Review.
            if item.result.status == "imported":
                return tab == ImportTab.done
            return tab == ImportTab.review

        if isinstance(item, MediaImportItem):
            # Durable history of a finished import → Done only.
            return tab == ImportTab.done

        entry = item.entry
        progress = entry.progress
        has_failed_no_match = any(
            f.import_status == ImportOutcome.failed_no_match for f in entry.files
        )
        has_failed_io = any(
            f.import_status == ImportOutcome.failed_io for f in entry.files
        )
        is_capped = any(
            (f.attempt_count or 0) >= STUCK_IMPORT_ATTEMPTS
            and f.import_status != ImportOutcome.imported
            for f in entry.files
        )
        # Done is sourced from torrent_history, not live torrents.
        if tab == ImportTab.review:
            return progress.ambiguous > 0 or has_failed_no_match
        if tab == ImportTab.retry:
            return has_failed_io or is_capped
        return False

    @staticmethod
    def _backoff_seconds(entry: ImportStatusEntry) -> int | None:
        """Approximate seconds until next auto-retry sweep, or None if N/A."""
        retryable = [
            f
            for f in entry.files
            if can_auto_retry_import(f.import_status, f.attempt_count)
        ]
        if not retryable:
            return None
        max_attempts = 0
        latest: datetime | None = None
        for f in retryable:
            if (f.attempt_count or 0) > max_attempts:
                max_attempts = f.attempt_count or 0
            if f.last_attempt_at is not None:
                if latest is None or f.last_attempt_at > latest:
                    latest = f.last_attempt_at
        if latest is None:
            return 0
        backoff_minutes = min(2 ** max(max_attempts - 1, 0), 120)
        now = datetime.now(UTC)
        latest_utc = latest
        if latest_utc.tzinfo is None:
            latest_utc = latest_utc.replace(tzinfo=UTC)
        elapsed = now - latest_utc
        remaining = timedelta(minutes=backoff_minutes) - elapsed
        return max(int(remaining.total_seconds()), 0)

    @staticmethod
    def _naive(ts: datetime) -> datetime:
        return ts.astimezone(tz=None).replace(tzinfo=None) if ts.tzinfo else ts

    def _sort_key(self, item: TorrentImportItem | ScanImportItem) -> tuple:
        # Highest-urgency first within each tab. Scan items rank between
        # ambiguous torrents and the rest.
        if isinstance(item, ScanImportItem):
            top = item.result.candidates[0] if item.result.candidates else None
            return (1, -(top.confidence if top else 0.0), item.result.directory)
        entry = item.entry
        progress = entry.progress
        urgency = 0 if (progress.ambiguous or progress.failed) else 2
        ts = progress.last_attempt_at
        ts_score = -self._naive(ts).timestamp() if ts is not None else 0.0
        return (urgency, ts_score, entry.torrent_title)

    # ---- resolve ----------------------------------------------------------

    async def queue_resolve(self, body: ResolveRequest) -> ResolveResult:
        """Check and claim the entry, then let the worker import it."""
        from miramedia.imports.tasks import resolve_import_task

        if body.kind != "scan":
            payload = ResolveImportTaskPayload(body=body)
            await resolve_import_task.enqueue(payload.model_dump(mode="json"))
            return ResolveResult(ok=True, detail="queued")

        if body.media_type is None:
            msg = "media_type required for scan resolve"
            raise BadRequestError(msg)
        validate_scan_resolve_target(body)
        cache_key = await validate_scan_resolve_request(self.repository, body)
        claim = await self.repository.claim_scan_cache_row(
            cache_key, media_type=body.media_type.value
        )
        if claim.result is ScanClaimResult.not_found:
            raise NotFoundError(_SCAN_ENTRY_NOT_FOUND)
        if claim.result is ScanClaimResult.not_eligible:
            raise ConflictError(_SCAN_ENTRY_NOT_ELIGIBLE)
        if claim.claim_token is None:
            raise ServiceUnavailableError(_IMPORT_NOT_QUEUED)
        payload = ResolveImportTaskPayload(
            body=body.model_copy(update={"id": cache_key}),
            scan_claim_token=claim.claim_token,
        )
        try:
            await resolve_import_task.enqueue(payload.model_dump(mode="json"))
        except Exception as exc:
            await self.repository.compensate_scan_cache_claim(
                cache_key,
                claim_token=claim.claim_token,
                error="Failed to queue import task. Press Import to retry.",
            )
            raise ServiceUnavailableError(_IMPORT_NOT_QUEUED) from exc
        return ResolveResult(ok=True, detail="queued")

    async def resolve(self, body: ResolveRequest) -> ResolveResult:
        if body.kind == "torrent":
            return await self._resolve_torrent(body)
        msg = "scan resolve requires claim token via worker payload"
        raise BadRequestError(msg)

    async def resolve_manual_scan(
        self, body: ResolveRequest, *, claim_token: str
    ) -> ResolveResult:
        if body.kind != "scan":
            msg = "manual scan resolve payload mismatch"
            raise BadRequestError(msg)
        return await self._resolve_scan(body, claim_token=claim_token)

    async def _resolve_torrent(self, body: ResolveRequest) -> ResolveResult:
        try:
            torrent_id = uuid.UUID(body.id)
        except ValueError:
            raise BadRequestError(_TORRENT_ID_MUST_BE_UUID) from None
        torrent = await self.torrent_service.torrent_repository.get_torrent_by_id(
            torrent_id=torrent_id
        )
        show = await self.torrent_service.get_show_of_torrent(torrent=torrent)
        movie = await self.torrent_service.get_movie_of_torrent(torrent=torrent)
        if show is None and movie is None:
            msg = "torrent not linked to any media"
            raise BadRequestError(msg)

        action = body.action or TorrentResolveAction.retry
        if action == TorrentResolveAction.retry:
            await self.torrent_service.reset_import_status(torrent=torrent)
            if show is not None:
                await self.show_service.import_show_from_torrent(
                    torrent=torrent, show=show
                )
            else:
                assert movie is not None  # noqa: S101 — invariant guard
                await self.movie_service.import_movie_from_torrent(
                    torrent=torrent, movie=movie
                )
            return ResolveResult(ok=True, detail="retried")
        if action == TorrentResolveAction.map:
            # Map flow is interactive on the frontend; it uses the existing
            # /torrents/{id}/files + /torrents/{id}/map endpoints.
            return ResolveResult(
                ok=False,
                detail="map action must use /torrents/{id}/map dialog",
            )
        msg = f"Unknown action: {action}"
        raise BadRequestError(msg)

    async def _resolve_scan(
        self, body: ResolveRequest, *, claim_token: str
    ) -> ResolveResult:
        if body.media_type is None:
            msg = "media_type required for scan resolve"
            raise BadRequestError(msg)
        directory = body.id
        cache_row = await self.repository.get_scan_cache_entry(directory)
        if cache_row is None:
            raise NotFoundError(_SCAN_ENTRY_NOT_FOUND)
        if cache_row.get("status") != "queued":
            raise ConflictError(_SCAN_ENTRY_NOT_ELIGIBLE)
        if cache_row.get("media_type_hint") != body.media_type.value:
            raise ConflictError(_SCAN_ENTRY_NOT_ELIGIBLE)
        if cache_row.get("claim_token") != claim_token:
            raise ConflictError(_SCAN_ENTRY_NOT_ELIGIBLE)
        if not cache_row.get("worker_started_at"):
            raise ConflictError(_SCAN_ENTRY_NOT_ELIGIBLE)

        # Snapshot request scalars before releasing the session — the import
        # path below performs filesystem and metadata-provider I/O.
        media_type = body.media_type
        roots = library_roots_for_media_type(media_type)

        from miramedia.database import release_session_before_external_io

        await release_session_before_external_io(self.repository.db)

        try:
            path = await asyncio.to_thread(
                resolve_path_within_roots,
                existing_source_folder(Path(directory)),
                roots,
                require_directory=True,
            )
        except (PathNotFoundError, PathNotDirectoryError) as exc:
            raise NotFoundError(_SCAN_ENTRY_NOT_FOUND) from exc
        except PathOutsideRootsError as exc:
            raise NotFoundError(_SCAN_ENTRY_NOT_FOUND) from exc

        # File threads outlive a cancelled job, so the import must settle first.
        media = await wait_owned(
            asyncio.create_task(
                self._import_scan_folder(body, claim_token=claim_token, path=path)
            )
        )

        # Re-apply global-default behaviour so a partial import is completed
        # (missing episodes / movie) and subtitles are fetched.
        from miramedia.imports.followup import run_post_import_completion

        await run_post_import_completion(
            db=self.repository.db,
            media_type=media_type,
            media=media,
            show_service=self.show_service,
            movie_service=self.movie_service,
        )
        return ResolveResult(ok=True, detail="imported")

    async def _import_scan_folder(
        self, body: ResolveRequest, *, claim_token: str, path: Path
    ) -> types.SimpleNamespace:
        """Import the folder and store the result on the scan row."""
        directory = body.id
        media_type = body.media_type
        media_id = body.media_id
        external_id = body.external_id
        metadata_provider_name = body.metadata_provider
        assert media_type is not None  # noqa: S101 — checked by the caller

        if media_id is not None:
            # Pick an existing tracked show/movie.
            if media_type == MediaType.show:
                show = await self.show_service.get_show_by_id(show_id=media_id)
                ok = await self.show_service.import_show_from_directory(
                    show=show, source_directory=path
                )
                imported_media = show
            else:
                movie = await self.movie_service.get_movie_by_id(media_id)
                ok = await self.movie_service.import_movie_from_directory(
                    movie=movie, source_directory=path
                )
                imported_media = movie
        elif external_id and metadata_provider_name:
            # Create the media from a metadata-provider hit, then import.
            from miramedia.metadata.dependencies import (
                get_metadata_provider,
            )

            metadata_provider = get_metadata_provider(metadata_provider_name)
            try:
                if media_type == MediaType.show:
                    show = await self.show_service.add_show(
                        external_id=external_id,
                        metadata_provider=metadata_provider,
                    )
                    ok = await self.show_service.import_show_from_directory(
                        show=show, source_directory=path
                    )
                    imported_media = show
                else:
                    movie = await self.movie_service.add_movie(
                        external_id=external_id,
                        metadata_provider=metadata_provider,
                    )
                    ok = await self.movie_service.import_movie_from_directory(
                        movie=movie, source_directory=path
                    )
                    imported_media = movie
            except ValueError as exc:
                # Metadata provider couldn't resolve the chosen candidate
                # (TVMaze missing the IMDb ID, TMDB API key wrong, etc.).
                # Surface as a 422 with the provider's message + leave the
                # scan row in failed state so the user can pick a different
                # candidate without retrying the broken one.
                await self.repository.fail_manual_scan_import(
                    directory, claim_token=claim_token, error=str(exc)
                )
                msg = str(exc)
                raise UnprocessableEntityError(msg) from exc
        else:
            msg = (
                "scan resolve needs either media_id or external_id + metadata_provider"
            )
            raise BadRequestError(msg)

        if not ok:
            # Keep the row visible as a needs-attention entry, never finished.
            await self.repository.fail_manual_scan_import(
                directory, claim_token=claim_token, error="import failed"
            )
            msg = "import failed"
            raise BadRequestError(msg)

        completed = await self.repository.complete_manual_scan_import(
            directory,
            claim_token=claim_token,
            imported_name=imported_media.name,
            imported_media_id=str(imported_media.id),
            imported_media_type=media_type.value,
        )
        if not completed:
            raise ConflictError(_SCAN_ENTRY_NOT_ELIGIBLE)
        # Plain values: the commit above can expire the loaded object.
        return types.SimpleNamespace(id=imported_media.id, name=imported_media.name)

    # ---- ignore -----------------------------------------------------------

    async def ignore(self, body: IgnoreRequest) -> ResolveResult:
        if body.kind == "torrent":
            try:
                torrent_id = uuid.UUID(body.id)
            except ValueError:
                raise BadRequestError(_TORRENT_ID_MUST_BE_UUID) from None

            try:
                torrent = (
                    await self.torrent_service.torrent_repository.get_torrent_by_id(
                        torrent_id=torrent_id
                    )
                )
            except NotFoundError:
                torrent = None
            if torrent is not None:
                from miramedia.database import release_session_before_external_io

                await release_session_before_external_io(self.repository.db)
                await self.torrent_service.remove_download(
                    torrent, delete_files=body.delete_files
                )
            # The imports page is queue-backed: prune the queue rows in-request
            # so the entry is gone by the time the UI refetches.
            from miramedia.imports.queue.refresh import remove_import_queue_reference
            from miramedia.imports.queue.tickets import take_queue_ticket

            db = self.repository.db
            await remove_import_queue_reference(
                db,
                kind="torrent",
                ref_id=str(torrent_id),
                ticket=await take_queue_ticket(db),
            )
            return ResolveResult(ok=True, detail="torrent removed")
        if body.kind == "scan":
            await self.repository.add_ignored_path(body.id)
            await self.repository.delete_scan_cache_entry(body.id)
            return ResolveResult(ok=True, detail="path ignored")
        msg = f"Unknown kind: {body.kind}"
        raise BadRequestError(msg)

    # ---- scan trigger -----------------------------------------------------

    async def trigger_scan(self) -> ScanTriggerResult:
        # The row shows "running" at once, before the worker takes the job.
        token = await self.repository.reserve_scan_run()
        if token is None:
            return ScanTriggerResult(
                state=ScanRunState.running, detail="scan already in progress"
            )
        from miramedia.imports.tasks import run_library_scan_task

        try:
            await run_library_scan_task.enqueue(str(token))
        except Exception as exc:
            await self.repository.finish_scan_run(token, error=str(exc) or repr(exc))
            log.exception("Failed to enqueue scan task")
            return ScanTriggerResult(state=ScanRunState.error, detail=str(exc))
        return ScanTriggerResult(state=ScanRunState.running, detail="enqueued")

    async def get_scan_status(self) -> ScanRunStatus:
        return await self.repository.get_scan_run()


__all__ = ["_IMPORT_ITEM_ADAPTER", "ImportsService"]
