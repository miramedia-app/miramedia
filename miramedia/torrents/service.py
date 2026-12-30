import asyncio
import logging
import os
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.exc import IntegrityError

from miramedia import database, media_mutation_lock
from miramedia.events.bus import Event, get_event_bus
from miramedia.exceptions import (
    ConflictError,
    DownloadClientNotConfiguredError,
    DownloadClientUnavailableError,
    MediaSkippedError,
    NotFoundError,
    NoVideoFilesError,
    UnsafeTorrentTitleError,
)
from miramedia.file_status import ImportOutcome, can_auto_retry_import
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.movies.schemas import Movie, MovieFile
from miramedia.owned_tasks import wait_owned
from miramedia.shows.schemas import Episode, EpisodeFile, EpisodeNumber, Show
from miramedia.torrents.backends.native import NativeDownloadClient
from miramedia.torrents.integrity import (
    INTEGRITY_MISMATCH_MAX_LIMIT,
    IntegrityPathLayout,
    batch_resolve_episode_paths_async,
    batch_resolve_movie_paths_async,
)
from miramedia.torrents.manager import DownloadManager, get_download_manager
from miramedia.torrents.recovery import (
    AcquisitionAlreadyLinkedError,
    AcquisitionOutcomeUnknownError,
    ClientRejectedError,
    build_attempt,
    check_review,
)
from miramedia.torrents.recovery_models import AcquisitionAttempt
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.schemas import (
    ImportFileDetail,
    ImportProgress,
    ImportStatusEntry,
    IntegrityActionResult,
    IntegrityMismatch,
    MediaType,
    PaginatedIntegrityMismatches,
    Quality,
    RichTorrent,
    Torrent,
    TorrentAcquisition,
    TorrentClientAddResult,
    TorrentId,
    TorrentListQuery,
    TorrentMediaContext,
    TorrentStatus,
)
from miramedia.torrents.screening import TorrentScreeningMixin

if TYPE_CHECKING:
    from miramedia.movies.repository import MovieRepository
    from miramedia.movies.service import MovieService
    from miramedia.shows.repository import ShowRepository
    from miramedia.shows.service import ShowService
    from miramedia.torrents.schemas import TorrentSourceFile

log = logging.getLogger(__name__)

EXISTING_QUALITY_VARIANT_MSG = (
    "A file already exists at that quality + variant. "
    "Pick a different variant tag to keep both, or delete the existing file first."
)


def _torrent_rpc_concurrency_limit() -> int:
    """Read the live-status fan-out cap from env, default 10.

    Tuned to keep qBittorrent / libtorrent RPC queues responsive under
    big libraries — 500 simultaneous status RPCs can saturate the client.
    """
    raw = os.getenv("MIRAMEDIA_TORRENT_RPC_CONCURRENCY", "10")
    try:
        parsed = int(raw)
    except ValueError:
        log.warning(
            "Invalid MIRAMEDIA_TORRENT_RPC_CONCURRENCY=%r, falling back to 10", raw
        )
        return 10
    return max(1, parsed)


_TORRENT_RPC_CONCURRENCY = _torrent_rpc_concurrency_limit()
# Each job guard uses one autocommit lock connection and a short query session.
_JOB_LOCK_SLOTS = asyncio.Semaphore(4)


def _scan_source_files(
    root: Path,
    ep_by_se: dict[tuple[int, int], uuid.UUID],
    movie_id: uuid.UUID | None,
    *,
    has_show: bool,
) -> "list[TorrentSourceFile]":
    from miramedia.imports.files import list_files_recursively
    from miramedia.torrents.parsing import (
        is_subtitle_file,
        is_video_file,
        parse_release,
    )
    from miramedia.torrents.schemas import TorrentSourceFile

    files: list[TorrentSourceFile] = []
    if not root.exists():
        return files

    for path in list_files_recursively(root):
        try:
            rel = str(path.relative_to(root))
        except ValueError:
            rel = path.name
        video = is_video_file(path)
        subtitle = is_subtitle_file(path)
        info = parse_release(path.name) if (video or subtitle) else None

        seasons: list[int] = info.seasons if info else []
        episodes: list[int] = info.episodes if info else []
        quality = info.quality if info else Quality.unknown

        suggested_episode = None
        suggested_movie = None
        if has_show and seasons and episodes and (seasons[0], episodes[0]) in ep_by_se:
            suggested_episode = ep_by_se[(seasons[0], episodes[0])]
        elif movie_id is not None and video:
            suggested_movie = movie_id

        try:
            size = path.stat().st_size
        except OSError:
            size = 0

        files.append(
            TorrentSourceFile(
                relative_path=rel,
                size=size,
                is_video=video,
                is_subtitle=subtitle,
                seasons=seasons,
                episodes=episodes,
                quality=quality,
                suggested_episode_id=suggested_episode,
                suggested_movie_id=suggested_movie,
            )
        )
    return files


class TorrentService(TorrentScreeningMixin):
    def __init__(
        self,
        torrent_repository: TorrentRepository,
        download_manager: DownloadManager | None = None,
    ) -> None:
        self.torrent_repository = torrent_repository
        self.download_manager = download_manager or get_download_manager()

    @asynccontextmanager
    async def _job_guard(self, job_id: str) -> AsyncGenerator[None]:
        """Serialize the dispatch commit and orphan removal across workers.

        The job lock is always innermost. Release it before adding, moving
        media or linking. A committed attempt then protects the job.
        """
        await database.release_session_before_external_io(self.torrent_repository.db)
        key = uuid.uuid5(uuid.NAMESPACE_URL, job_id.lower())
        async with (
            _JOB_LOCK_SLOTS,
            media_mutation_lock.media_mutation_locks([("torrent-job", key)]),
        ):
            yield

    async def get_episode_files_of_torrent(self, torrent: Torrent) -> list[EpisodeFile]:
        """
        Returns all episode files of a torrent
        :param torrent: the torrent to get the episode files of
        :return: list of episode files
        """
        return await self.torrent_repository.get_episode_files_of_torrent(
            torrent_id=torrent.id
        )

    async def get_show_of_torrent(self, torrent: Torrent) -> Show | None:
        """
        Returns the show of a torrent
        :param torrent: the torrent to get the show of
        :return: the show of the torrent
        """
        return await self.torrent_repository.get_show_of_torrent(torrent_id=torrent.id)

    async def get_movie_of_torrent(self, torrent: Torrent) -> Movie | None:
        """
        Returns the movie of a torrent
        :param torrent: the torrent to get the movie of
        :return: the movie of the torrent
        """
        return await self.torrent_repository.get_movie_of_torrent(torrent_id=torrent.id)

    async def download(
        self,
        indexer_result: IndexerQueryResult,
        *,
        title_override_by: uuid.UUID | None = None,
        principal_id: uuid.UUID | None = None,
        review_id: uuid.UUID | None = None,
        library: str | None = None,
        apply_reviewed_library: Callable[[], Awaitable[None]] | None = None,
        media_type: MediaType | None = None,
        media_id: uuid.UUID | None = None,
        variant: str = "",
        quality_override: Quality | None = None,
        episode_target: tuple[int, int] | None = None,
    ) -> TorrentAcquisition:
        from miramedia.indexers.release_identity import canonical_btih
        from miramedia.indexers.repository import IndexerRepository
        from miramedia.torrents.paths import torrent_title_path_component

        if (review_id is None) != (title_override_by is None) or (
            title_override_by is not None and title_override_by != principal_id
        ):
            msg = "Review this release before you override the title check."
            raise ConflictError(msg)
        # Keep approved bytes local to this add. Inspection fills the private cache.
        result = indexer_result.model_copy()
        result._inspected_torrent = None
        sources = IndexerRepository(self.torrent_repository.db)
        await sources.require_current_source(result)
        payload_key = await self._preflight_reject(
            result,
            title_override_by=title_override_by,
            media_type=media_type,
            media_id=media_id,
        )
        if not payload_key or (not result.usenet and not canonical_btih(payload_key)):
            msg = "Cannot verify this release. Search again."
            raise ConflictError(msg)
        if media_type is None or media_id is None:
            msg = "A download must have a media destination."
            raise ValueError(msg)
        torrent_title_path_component(result.title)
        item = build_attempt(
            result=result,
            principal_id=principal_id,
            media_type=media_type,
            media_id=media_id,
            client_key=self.download_manager.client_identity(result),
            payload_key=payload_key,
            variant=variant,
            library=library,
            quality_override=quality_override,
            episode_target=episode_target,
        )
        ledger = self.torrent_repository.acquisitions
        operation_key = item.operation_key
        if review_id and title_override_by:
            review = await ledger.get(review_id)
            check_review(review, item, now=datetime.now(UTC))
            item = review
        else:
            await ledger.prepare(item)
            if principal_id is None and await ledger.linked_job(item):
                await ledger.advance(item, "rejected")
                raise AcquisitionAlreadyLinkedError(EXISTING_QUALITY_VARIANT_MSG)
        async with self._job_guard(item.job_id or item.payload_key):
            await ledger.advance(item, "dispatched", operation_key=operation_key)
        try:
            await sources.require_current_source(result)
            if apply_reviewed_library is not None:
                await apply_reviewed_library()
                await sources.require_current_source(result)
        except Exception:
            await ledger.advance(item, "rejected")
            raise
        await database.release_session_before_external_io(self.torrent_repository.db)
        try:
            reply = await asyncio.to_thread(self.download_manager.download, result)
        except ClientRejectedError as exc:
            await ledger.advance(item, "rejected")
            raise DownloadClientUnavailableError(str(exc)) from None
        except (DownloadClientNotConfiguredError, UnsafeTorrentTitleError):
            await ledger.advance(item, "rejected")
            raise
        except Exception:  # noqa: BLE001 — a lost reply cannot prove rejection
            # Cancellation/crash leaves the durable dispatched row for maintenance.
            await self._unknown_delivery(item)
            raise AcquisitionOutcomeUnknownError from None

        if reply.torrent.usenet != result.usenet or (
            not result.usenet and reply.torrent.hash.lower() != item.payload_key
        ):
            await self._unknown_delivery(item)
            raise AcquisitionOutcomeUnknownError
        if result.usenet:
            # A Usenet release key is a block key, never a client job ID.
            try:
                await ledger.advance(item, "dispatched", job_id=reply.torrent.hash)
            except Exception:  # noqa: BLE001 — a lost reply cannot prove rejection
                raise AcquisitionOutcomeUnknownError from None
        return await self._accept_download(item, reply)

    async def _unknown_delivery(self, item: AcquisitionAttempt) -> None:
        try:
            await self.torrent_repository.acquisitions.advance(item, "outcome_unknown")
        except Exception as exc:  # noqa: BLE001 — dispatched is already durable
            log.warning("Client delivery still pending (%s)", type(exc).__name__)

    async def _accept_download(
        self,
        item: AcquisitionAttempt,
        client_outcome: TorrentClientAddResult,
    ) -> TorrentAcquisition:
        torrent = client_outcome.torrent
        repo = self.torrent_repository
        try:
            blocked = await repo.is_hash_blocked(torrent.deny_key or item.payload_key)
        except Exception:  # noqa: BLE001 — delivery succeeded, do not try another release
            await self._unknown_delivery(item)
            raise AcquisitionOutcomeUnknownError from None
        if blocked:
            # A late block cannot grant ownership. Releasing this claim would
            # expose a saved but unlinked job to the next orphan sweep.
            removed = False
            if client_outcome.created_in_client:
                try:
                    async with self._job_guard(torrent.hash):
                        if await repo.can_remove_new_job(item):
                            await repo.acquisitions.advance(item, "dispatched")
                            await database.release_session_before_external_io(repo.db)
                            removed = await wait_owned(
                                asyncio.create_task(
                                    self._remove_from_client(
                                        torrent, missing_client_ok=False
                                    )
                                )
                            )
                except Exception as exc:  # noqa: BLE001 — unsafe to infer ownership
                    log.warning(
                        "Could not verify job ownership (%s)", type(exc).__name__
                    )
            if not removed:
                await self._unknown_delivery(item)
                raise AcquisitionOutcomeUnknownError
            await repo.acquisitions.advance(item, "rejected")
            msg = "This release is on the deny-list."
            raise NoVideoFilesError(msg)
        try:
            saved = await repo.save_torrent_outcome(
                torrent=torrent, on_hash_conflict="preserve"
            )
        except Exception:  # noqa: BLE001 — the upsert may have committed before the read failed
            # Neither ownership nor absence of a new link is established here.
            # Keep the client job and its durable identity for reconciliation.
            try:
                await repo.db.rollback()
            except Exception as exc:  # noqa: BLE001 — dispatched remains durable
                log.warning(
                    "Could not reset acquisition transaction (%s)", type(exc).__name__
                )
            await self._unknown_delivery(item)
            raise AcquisitionOutcomeUnknownError from None
        if saved.inserted:
            get_event_bus().publish(
                Event(type="torrent.created", data={"id": str(saved.torrent.id)})
            )
        return TorrentAcquisition(
            torrent=saved.torrent,
            owns_client_resource=client_outcome.created_in_client,
            owns_db_row=saved.inserted,
            attempt=item,
        )

    async def _apply_live_status(
        self,
        torrent: Torrent,
        status_tuple: tuple[TorrentStatus, float, int, int, int],
        *,
        persist: bool,
    ) -> Torrent:
        (
            new_status,
            new_progress,
            num_peers,
            num_seeds,
            dl_speed,
        ) = status_tuple
        stored_status = torrent.status
        # Preserve user-initiated paused status; still update transient fields
        if torrent.status == TorrentStatus.paused:
            torrent.progress = new_progress
        # Don't overwrite a meaningful DB status with 'unknown' when the
        # download client can no longer find the torrent (e.g. after restart).
        elif (
            new_status != TorrentStatus.unknown
            or torrent.status == TorrentStatus.unknown
        ):
            torrent.status = new_status
            torrent.progress = new_progress
        torrent.num_peers = num_peers
        torrent.num_seeds = num_seeds
        torrent.download_speed = dl_speed
        if persist:
            # Only detect_finished_downloads may store the change to finished: it
            # screens the payload and starts the import, and it reads active rows.
            newly_finished = (
                torrent.status == TorrentStatus.finished
                and stored_status != TorrentStatus.finished
            )
            await self.torrent_repository.save_torrent(
                torrent=torrent.model_copy(update={"status": stored_status})
                if newly_finished
                else torrent
            )
            # Only emit on the persist path — the unpersisted hot-path
            # (list endpoint fan-out) would flood the bus on every render
            # without changing anything clients can observe.
            get_event_bus().publish(
                Event(type="torrent.updated", data={"id": str(torrent.id)})
            )
        return torrent

    async def _call_client[T](self, call: Callable[..., T], *args: Torrent | bool) -> T:
        """Call the download client in a thread, without a database connection."""
        await database.release_session_before_external_io(self.torrent_repository.db)
        return await asyncio.to_thread(call, *args)

    async def get_torrent_status(
        self, torrent: Torrent, persist: bool = True
    ) -> Torrent:
        """Refresh a torrent's live fields from the download client.

        Pass ``persist=False`` from hot loops (e.g. the list endpoint) to
        skip the per-torrent DB write — the scheduler's periodic refresh
        already persists state.
        """
        status_tuple = await self._call_client(
            self.download_manager.get_torrent_status, torrent
        )
        return await self._apply_live_status(torrent, status_tuple, persist=persist)

    async def cancel_download(
        self, torrent: Torrent, delete_files: bool = False
    ) -> Torrent:
        """
        cancels download of a torrent

        :param delete_files: Deletes the downloaded files of the torrent too, deactivated by default
        :param torrent: the torrent to cancel
        """
        log.info("Cancelling download for torrent: %s", torrent.title)
        await self._call_client(
            self.download_manager.remove_torrent, torrent, delete_files
        )
        return await self.get_torrent_status(torrent=torrent)

    async def pause_download(self, torrent: Torrent) -> Torrent:
        """
        Internal pause — used during linking. Not logged at INFO to avoid noise.
        """
        log.debug("Pausing download for torrent: %s", torrent.title)
        await self._call_client(self.download_manager.pause_torrent, torrent)
        return await self.get_torrent_status(torrent=torrent)

    async def resume_download(self, torrent: Torrent) -> Torrent:
        """
        Internal resume — used after linking. Not logged at INFO to avoid noise.
        """
        log.debug("Resuming download for torrent: %s", torrent.title)
        await self._call_client(self.download_manager.resume_torrent, torrent)
        return await self.get_torrent_status(torrent=torrent)

    async def retry_download(self, torrent: Torrent) -> Torrent:
        """Stop and start the job of the client, also one that the user paused."""
        await self._call_client(self.download_manager.pause_torrent, torrent)
        return await self.user_resume_download(torrent)

    async def user_pause_download(self, torrent: Torrent) -> Torrent:
        """Pause a torrent on behalf of the user (persists paused status)."""
        log.info("User pausing download for torrent: %s", torrent.title)
        await self._call_client(self.download_manager.pause_torrent, torrent)
        torrent.status = TorrentStatus.paused
        saved = await self.torrent_repository.save_torrent(torrent=torrent)
        get_event_bus().publish(
            Event(type="torrent.updated", data={"id": str(saved.id)})
        )
        return saved

    async def user_resume_download(self, torrent: Torrent) -> Torrent:
        """Resume a user-paused torrent (clears paused status)."""
        log.info("User resuming download for torrent: %s", torrent.title)
        await self._call_client(self.download_manager.resume_torrent, torrent)
        torrent.status = TorrentStatus.downloading
        await self.torrent_repository.save_torrent(torrent=torrent)
        # get_torrent_status will emit a torrent.updated event after its
        # own persist, so we don't double-publish here.
        return await self.get_torrent_status(torrent=torrent)

    async def get_all_torrents(self) -> list[Torrent]:
        all_db_torrents = await self.torrent_repository.get_all_torrents()
        return await self._fetch_live_torrent_statuses(all_db_torrents)

    async def get_finished_torrents(self) -> list[Torrent]:
        return await self.torrent_repository.get_finished_torrents()

    async def get_torrent_by_id(self, torrent_id: TorrentId) -> Torrent:
        return await self.get_torrent_status(
            await self.torrent_repository.get_torrent_by_id(torrent_id=torrent_id)
        )

    async def pop_manual_parse_token(self, token_id: uuid.UUID) -> dict | None:
        return await self.torrent_repository.pop_manual_parse_token(token_id)

    async def delete_torrent(self, torrent_id: TorrentId) -> None:
        log.info("Deleting torrent with ID: %s", torrent_id)
        # Per-file: the repository drops only the not-yet-imported ("queued")
        # file rows and leaves imported library media in place (its torrent FK
        # is SET NULL on delete). Partially-imported torrents therefore keep
        # the files that finished and discard the rest.
        await self.torrent_repository.delete_torrent(
            torrent_id=torrent_id, delete_associated_media_files=True
        )
        get_event_bus().publish(
            Event(type="torrent.deleted", data={"id": str(torrent_id)})
        )

    async def cleanup_torrent_if_orphaned(self, torrent_id: TorrentId) -> None:
        """Remove a torrent that just lost its last media link.

        Deleting an episode/movie file from a detail page severs the only
        link to an in-progress (not-yet-imported) torrent. Without this the
        torrent keeps running in the download client and shows as an
        "Unlinked" row on the torrents page. If any linked file remains, or
        the torrent has already been imported, it is left untouched.
        """
        from miramedia.exceptions import NotFoundError

        try:
            torrent = await self.torrent_repository.get_torrent_by_id(
                torrent_id=torrent_id
            )
        except NotFoundError:
            return

        if await self._remove_orphan(torrent):
            log.info("Removed orphaned torrent after file delete: %s", torrent.title)

    async def remove_download(
        self, torrent: Torrent, *, delete_files: bool = True
    ) -> None:
        """Remove the client job, then the row.

        The row stays when the client refuses, so that no job runs unseen.
        """
        if not await self._remove_from_client(torrent, delete_files=delete_files):
            msg = (
                f"The download client did not remove {torrent.title!r}. Check the "
                "connection of the client, then try again."
            )
            raise DownloadClientUnavailableError(msg)
        await self.delete_torrent(torrent_id=torrent.id)

    async def remove_unlinked_torrents(self) -> int:
        """Remove each download that has no show and no movie, job included."""

        removed = 0
        for torrent in await self.torrent_repository.get_unlinked_torrents():
            if await self._remove_orphan(torrent):
                removed += 1
        if removed:
            log.info("Removed %d download(s) without a title", removed)
        return removed

    async def _remove_orphan(
        self, torrent: Torrent, *, acquisition: TorrentAcquisition | None = None
    ) -> bool | None:
        """True if removed, False on client failure, None if another owner needs it."""
        attempt = acquisition.attempt if acquisition else None
        repo = self.torrent_repository

        async def remove() -> bool:
            if not acquisition or acquisition.owns_client_resource:
                await database.release_session_before_external_io(repo.db)
                if not await self._remove_from_client(
                    torrent, missing_client_ok=acquisition is None
                ):
                    return False
            await self.delete_torrent(torrent_id=torrent.id)
            return True

        async with self._job_guard(torrent.hash):
            if not await repo.is_unlinked(
                torrent, excluding_attempt=attempt.id if attempt else None
            ):
                return None
            if attempt:
                # A recovery poll can claim the same attempt after the grace
                # period. Only one worker may advance the revision it read.
                await repo.acquisitions.advance(attempt, "dispatched")
            # A cancelled request cannot stop the client thread. Keep the
            # guard until the remote removal and its local delete both settle.
            return await wait_owned(asyncio.create_task(remove()))

    async def _remove_from_client(
        self,
        torrent: Torrent,
        *,
        delete_files: bool = True,
        missing_client_ok: bool = True,
    ) -> bool:
        """Remove the client job and its data; False means the job can still exist.

        Callers keep the row on False, so the user can see the job and retry.
        """
        from miramedia.exceptions import DownloadClientNotConfiguredError

        try:
            await asyncio.to_thread(
                self.download_manager.remove_torrent, torrent, delete_files
            )
        except DownloadClientNotConfiguredError:
            return missing_client_ok
        except Exception:
            log.warning(
                "Failed to remove torrent %s from the client; keeping its row",
                torrent.hash,
                exc_info=True,
            )
            return False
        return True

    async def get_movie_files_of_torrent(self, torrent: Torrent) -> list[MovieFile]:
        return await self.torrent_repository.get_movie_files_of_torrent(
            torrent_id=torrent.id
        )

    @staticmethod
    def compute_import_progress_from_files(files: list) -> ImportProgress:
        """Aggregate import outcomes from a pre-fetched file list.

        Pure helper so callers that already loaded the per-torrent files
        (e.g. ``_build_import_status_entry``) don't re-query the DB.
        """
        if not files:
            return ImportProgress()
        progress = ImportProgress(total=len(files))
        for f in files:
            status = getattr(f, "import_status", ImportOutcome.pending)
            if status == ImportOutcome.imported:
                progress.imported += 1
            elif status == ImportOutcome.ambiguous:
                progress.ambiguous += 1
            elif status in (ImportOutcome.failed_no_match, ImportOutcome.failed_io):
                progress.failed += 1
                if not progress.last_error:
                    progress.last_error = getattr(f, "import_error", None)
            else:
                progress.pending += 1
            attempt = getattr(f, "last_attempt_at", None)
            if attempt and (
                progress.last_attempt_at is None or attempt > progress.last_attempt_at
            ):
                progress.last_attempt_at = attempt
        return progress

    async def compute_import_progress(self, torrent: Torrent) -> ImportProgress:
        """Aggregate per-file import outcomes into a single progress record."""
        # Serial — same AsyncSession; concurrent use raises asyncpg's
        # "another operation is in progress".
        episode_files = await self.torrent_repository.get_episode_files_of_torrent(
            torrent_id=torrent.id,
        )
        movie_files = await self.torrent_repository.get_movie_files_of_torrent(
            torrent_id=torrent.id,
        )
        return self.compute_import_progress_from_files(
            list(episode_files) + list(movie_files)
        )

    async def is_torrent_imported(self, torrent: Torrent) -> bool:
        """True iff every file linked to ``torrent`` reached the imported state."""
        return (await self.compute_import_progress(torrent)).all_imported

    async def bulk_check_torrents_imported(
        self, torrent_ids: list[TorrentId]
    ) -> dict[TorrentId, bool]:
        """Resolve imported-state for many torrents in 2 DB queries.

        Avoids the N-queries-per-file pattern used by media file list endpoints.
        Read-only — no torrent client RPC, no row writes.
        """
        if not torrent_ids:
            return {}
        unique_ids = list({tid for tid in torrent_ids if tid is not None})
        if not unique_ids:
            return {}
        episode_files = await self.torrent_repository.get_episode_files_for_torrents(
            unique_ids
        )
        movie_files = await self.torrent_repository.get_movie_files_for_torrents(
            unique_ids
        )
        by_torrent: dict[TorrentId, list] = {tid: [] for tid in unique_ids}
        for f in episode_files:
            if f.torrent_id in by_torrent:
                by_torrent[f.torrent_id].append(f)
        for f in movie_files:
            if f.torrent_id in by_torrent:
                by_torrent[f.torrent_id].append(f)
        return {
            tid: self.compute_import_progress_from_files(files).all_imported
            for tid, files in by_torrent.items()
        }

    @staticmethod
    def _resolve_source_dirs(torrents: list[Torrent]) -> dict[TorrentId, str]:
        """Resolve source directories; run this blocking work in a worker thread."""
        from miramedia.torrents.paths import get_torrent_filepath

        out: dict[TorrentId, str] = {}
        for torrent in torrents:
            try:
                out[torrent.id] = str(get_torrent_filepath(torrent))
            except Exception:  # noqa: BLE001
                out[torrent.id] = ""
        return out

    def _compose_import_status_entry(
        self,
        torrent: Torrent,
        *,
        source_dir: str,
        episode_files: list[EpisodeFile],
        movie_files: list[MovieFile],
        ep_lookup: dict[uuid.UUID, tuple[int, int]],
        show_ctx: dict | None,
        movie_ctx: dict | None,
    ) -> ImportStatusEntry:
        """Build one import-status row from pre-fetched relations."""
        progress = self.compute_import_progress_from_files(
            list(episode_files) + list(movie_files)
        )
        details: list[ImportFileDetail] = []
        media_context: TorrentMediaContext | None = None

        if episode_files and show_ctx is not None:
            seasons = sorted(
                {
                    ep_lookup[ef.episode_id][0]
                    for ef in episode_files
                    if ef.episode_id in ep_lookup
                }
            )
            episodes = sorted(
                {
                    ep_lookup[ef.episode_id][1]
                    for ef in episode_files
                    if ef.episode_id in ep_lookup
                }
            )
            media_context = TorrentMediaContext(
                media_type="show",
                media_id=show_ctx["show_id"],
                media_name=show_ctx["show_name"],
                media_year=show_ctx["show_year"],
                metadata_provider=show_ctx["metadata_provider"],
                seasons=seasons or None,
                episodes=episodes or None,
            )
            for ef in episode_files:
                if ef.episode_id in ep_lookup:
                    sn, en = ep_lookup[ef.episode_id]
                    label = f"S{sn:02d}E{en:02d}"
                else:
                    label = "Episode"
                details.append(
                    ImportFileDetail(
                        media_label=label,
                        variant=ef.variant,
                        quality=ef.quality,
                        import_status=ef.import_status,
                        import_error=ef.import_error,
                        last_attempt_at=ef.last_attempt_at,
                        imported_at=ef.imported_at,
                        attempt_count=ef.attempt_count,
                    )
                )

        if movie_files:
            if movie_ctx is not None:
                media_context = TorrentMediaContext(
                    media_type="movie",
                    media_id=movie_ctx["movie_id"],
                    media_name=movie_ctx["movie_name"],
                    media_year=movie_ctx["movie_year"],
                    metadata_provider=movie_ctx["metadata_provider"],
                )
            movie_name = movie_ctx["movie_name"] if movie_ctx else "Movie"
            details.extend(
                ImportFileDetail(
                    media_label=movie_name,
                    variant=mf.variant,
                    quality=mf.quality,
                    import_status=mf.import_status,
                    import_error=mf.import_error,
                    last_attempt_at=mf.last_attempt_at,
                    imported_at=mf.imported_at,
                    attempt_count=mf.attempt_count,
                )
                for mf in movie_files
            )

        return ImportStatusEntry(
            torrent_id=torrent.id,
            torrent_title=torrent.title,
            torrent_status=torrent.status,
            source_dir=source_dir,
            media=media_context,
            progress=progress,
            files=details,
        )

    async def _prefetch_import_status_data(
        self, torrents: list[Torrent]
    ) -> tuple[
        dict[TorrentId, list[EpisodeFile]],
        dict[TorrentId, list[MovieFile]],
        dict[TorrentId, dict[uuid.UUID, tuple[int, int]]],
        dict[TorrentId, dict],
        dict[TorrentId, dict],
    ]:
        if not torrents:
            return {}, {}, {}, {}, {}
        torrent_ids = [t.id for t in torrents]
        ep_by_tid: dict[TorrentId, list[EpisodeFile]] = {tid: [] for tid in torrent_ids}
        mv_by_tid: dict[TorrentId, list[MovieFile]] = {tid: [] for tid in torrent_ids}
        for ef in await self.torrent_repository.get_episode_files_for_torrents(
            torrent_ids
        ):
            if ef.torrent_id in ep_by_tid:
                ep_by_tid[ef.torrent_id].append(ef)
        for mf in await self.torrent_repository.get_movie_files_for_torrents(
            torrent_ids
        ):
            if mf.torrent_id in mv_by_tid:
                mv_by_tid[mf.torrent_id].append(mf)
        ep_lookup = await self.torrent_repository.get_episode_label_lookup_for_torrents(
            torrent_ids
        )
        show_ctx = await self.torrent_repository.get_show_contexts_for_torrents(
            torrent_ids
        )
        movie_ctx = await self.torrent_repository.get_movie_contexts_for_torrents(
            torrent_ids
        )
        return ep_by_tid, mv_by_tid, ep_lookup, show_ctx, movie_ctx

    async def _build_import_status_entry(self, torrent: Torrent) -> ImportStatusEntry:
        """Build the per-torrent view used by the imports page."""
        (
            ep_by_tid,
            mv_by_tid,
            ep_lookup,
            show_ctx,
            movie_ctx,
        ) = await self._prefetch_import_status_data([torrent])

        await database.release_session_before_external_io(self.torrent_repository.db)
        source_dirs = await asyncio.to_thread(self._resolve_source_dirs, [torrent])
        return self._compose_import_status_entry(
            torrent,
            source_dir=source_dirs.get(torrent.id, ""),
            episode_files=ep_by_tid.get(torrent.id, []),
            movie_files=mv_by_tid.get(torrent.id, []),
            ep_lookup=ep_lookup.get(torrent.id, {}),
            show_ctx=show_ctx.get(torrent.id),
            movie_ctx=movie_ctx.get(torrent.id),
        )

    async def record_import_history(self, torrent: Torrent) -> None:
        """Snapshot a torrent's import result into ``torrent_history``.

        Called by the show/movie import flow right before any
        ``cleanup_after_import`` removal, so the durable log captures the
        outcome + per-file detail + media context even when the live torrent
        row is about to be deleted. Best-effort — never raises into import.
        """
        from miramedia.torrents.schemas import TorrentHistoryOutcome

        try:
            entry = await self._build_import_status_entry(torrent)
            p = entry.progress
            if p.total > 0 and p.imported == p.total:
                outcome = TorrentHistoryOutcome.imported
            elif p.failed > 0:
                outcome = TorrentHistoryOutcome.failed
            else:
                outcome = TorrentHistoryOutcome.downloaded
            imported_at = max(
                (f.imported_at for f in entry.files if f.imported_at is not None),
                default=None,
            )
            media = entry.media
            await self.torrent_repository.record_torrent_imported(
                torrent,
                outcome=outcome.value,
                files=[f.model_dump(mode="json") for f in entry.files],
                files_total=p.total,
                files_imported=p.imported,
                import_error=p.last_error,
                imported_at=imported_at,
                media_type=media.media_type if media else None,
                media_id=media.media_id if media else None,
                media_name=media.media_name if media else None,
                media_year=media.media_year if media else None,
            )
        except Exception:
            log.warning(
                "Failed to record import history for torrent %s",
                getattr(torrent, "hash", "?"),
                exc_info=True,
            )

    @staticmethod
    def is_import_ready(torrent: Torrent) -> bool:
        """A torrent belongs on the imports page only once its download finished.

        Episode/movie files are linked to a torrent at download *start*, so the
        mere presence of linked files is not enough — an in-progress download
        would otherwise show on the imports page. The import sweep itself only
        imports ``finished`` torrents; mirror that gate here so the imports
        queue and the actual import work agree on what is ready.
        """
        return torrent.status == TorrentStatus.finished

    async def build_all_import_status_entries(self) -> list[ImportStatusEntry]:
        """All torrent import rows — batched queries, for the unified imports API.

        Only torrents whose download has finished are surfaced; the live client
        status is refreshed for link-bearing torrents because the persisted DB
        ``status`` lags the download client.
        """
        torrents = await self.torrent_repository.get_all_torrents()
        (
            ep_by_tid,
            mv_by_tid,
            ep_lookup,
            show_ctx,
            movie_ctx,
        ) = await self._prefetch_import_status_data(torrents)
        # Candidates = torrents with at least one linked file. Refresh their
        # live download status so the finished-gate below is accurate.
        candidates = [t for t in torrents if ep_by_tid.get(t.id) or mv_by_tid.get(t.id)]
        candidates = await self._fetch_live_torrent_statuses(candidates)
        ready = [t for t in candidates if self.is_import_ready(t)]
        if ready:
            # Filesystem walks may be slow on network mounts.
            await database.release_session_before_external_io(
                self.torrent_repository.db
            )
        source_dirs = (
            await asyncio.to_thread(self._resolve_source_dirs, ready) if ready else {}
        )
        return [
            self._compose_import_status_entry(
                torrent,
                source_dir=source_dirs.get(torrent.id, ""),
                episode_files=ep_by_tid.get(torrent.id, []),
                movie_files=mv_by_tid.get(torrent.id, []),
                ep_lookup=ep_lookup.get(torrent.id, {}),
                show_ctx=show_ctx.get(torrent.id),
                movie_ctx=movie_ctx.get(torrent.id),
            )
            for torrent in ready
        ]

    async def import_gave_up(self, torrent: Torrent) -> bool:
        """Return True when no file of the download gets another automatic import."""
        files = [
            *await self.torrent_repository.get_episode_files_of_torrent(
                torrent_id=torrent.id
            ),
            *await self.torrent_repository.get_movie_files_of_torrent(
                torrent_id=torrent.id
            ),
        ]
        open_files = [f for f in files if f.import_status != ImportOutcome.imported]
        return bool(open_files) and not any(
            can_auto_retry_import(f.import_status, f.attempt_count) for f in open_files
        )

    async def replace_failed_download(self, torrent: Torrent) -> None:
        """Block the release and remove its download, so that a search finds another."""
        if torrent.deny_key:
            await self.torrent_repository.add_blocked_hash(
                torrent.deny_key, title=torrent.title, reason="import_failed"
            )
        await database.release_session_before_external_io(self.torrent_repository.db)
        await self.remove_download(torrent)

    async def is_due_for_retry(self, torrent: Torrent) -> bool:
        """Return True if enough time has passed to re-attempt the import.

        Uses an exponential backoff keyed off the highest per-file attempt
        count: 1m, 2m, 4m, ... capped at 120m. Files that haven't been
        attempted yet (``attempt_count == 0``) are always due.
        """
        episode_files = await self.torrent_repository.get_episode_files_of_torrent(
            torrent_id=torrent.id
        )
        movie_files = await self.torrent_repository.get_movie_files_of_torrent(
            torrent_id=torrent.id
        )
        files = [
            f
            for f in [*episode_files, *movie_files]
            if can_auto_retry_import(f.import_status, f.attempt_count)
        ]
        if not files:
            return False

        max_attempts = 0
        latest_attempt: datetime | None = None
        any_unattempted = False
        for f in files:
            attempts = getattr(f, "attempt_count", 0) or 0
            last = getattr(f, "last_attempt_at", None)
            if attempts == 0 or last is None:
                any_unattempted = True
                continue
            if attempts > max_attempts:
                max_attempts = attempts
            if latest_attempt is None or last > latest_attempt:
                latest_attempt = last

        if any_unattempted:
            return True
        if latest_attempt is None:
            return True
        backoff_minutes = min(2 ** max(max_attempts - 1, 0), 120)
        # ``last_attempt_at`` is a TIMESTAMPTZ column, so asyncpg returns it
        # tz-aware. Compare against a tz-aware ``now`` — subtracting a naive
        # ``datetime.utcnow()`` from the aware value raises ``TypeError: can't
        # subtract offset-naive and offset-aware datetimes`` and aborts the
        # whole import sweep once any torrent has at least one attempted-but-
        # unimported file (the steady state after a first failed import).
        now = datetime.now(UTC)
        if latest_attempt.tzinfo is None:
            latest_attempt = latest_attempt.replace(tzinfo=UTC)
        return now - latest_attempt >= timedelta(minutes=backoff_minutes)

    async def list_source_files(self, torrent: Torrent) -> "list[TorrentSourceFile]":
        """Enumerate on-disk source files for a torrent with parser hints.

        ORM lookups run on the event loop; the recursive walk, guessit parse,
        and per-file stat run in a worker thread via ``asyncio.to_thread``.
        """
        from miramedia.torrents.paths import get_torrent_filepath

        root = get_torrent_filepath(torrent)

        show = await self.torrent_repository.get_show_of_torrent(torrent.id)
        movie = await self.torrent_repository.get_movie_of_torrent(torrent.id)

        # Build a quick lookup for existing episode targets so we can suggest
        # ``suggested_episode_id`` for show torrents.
        ep_by_se: dict[tuple[int, int], uuid.UUID] = {}
        if show is not None:
            for season in show.seasons:
                for ep in season.episodes:
                    ep_by_se[(season.number, ep.number)] = ep.id

        movie_id = movie.id if movie is not None else None
        return await asyncio.to_thread(
            _scan_source_files,
            root,
            ep_by_se,
            movie_id,
            has_show=show is not None,
        )

    async def reset_import_status(self, torrent: Torrent) -> int:
        """Reset each linked file that is not imported to ``ImportOutcome.pending``.

        Used by the retry-import endpoint so the next scheduler sweep (or
        manual call) tries the torrent fresh. Returns count of rows reset.
        """
        from sqlalchemy import update

        from miramedia.movies.models import MovieFile
        from miramedia.shows.models import EpisodeFile

        fresh = {
            "import_status": ImportOutcome.pending,
            "import_error": None,
            "attempt_count": 0,
        }
        db = self.torrent_repository.db
        ep_count = (
            await db.execute(
                update(EpisodeFile)
                .where(
                    EpisodeFile.torrent_id == torrent.id,
                    EpisodeFile.import_status != ImportOutcome.imported,
                )
                .values(**fresh)
            )
        ).rowcount
        mv_count = (
            await db.execute(
                update(MovieFile)
                .where(
                    MovieFile.torrent_id == torrent.id,
                    MovieFile.import_status != ImportOutcome.imported,
                )
                .values(**fresh)
            )
        ).rowcount
        await db.commit()
        # Signal the imports dashboard to refresh the per-torrent file
        # status grid + bucket counts.
        get_event_bus().publish(
            Event(type="import.updated", data={"torrent_id": str(torrent.id)})
        )
        from miramedia.imports.queue_hooks import schedule_torrent_queue_sync

        schedule_torrent_queue_sync(torrent.id)
        return (ep_count or 0) + (mv_count or 0)

    async def _fetch_live_torrent_statuses(
        self, torrents: list[Torrent]
    ) -> list[Torrent]:
        """Live libtorrent/qBittorrent status for a bounded torrent list."""
        if not torrents:
            return []

        # Per-torrent client RPC below is slow external I/O — never hold the
        # DB session across it (idle-in-transaction reap; see CLAUDE.md).
        await database.release_session_before_external_io(self.torrent_repository.db)
        # ``torrents`` are pydantic schema instances (TorrentSchema), not
        # session-attached ORM rows, so get_torrent_status(persist=False)
        # mutates plain objects with no risk of an unrelated commit flushing
        # the transient live fields. No session detach needed.
        torrent_client = self.download_manager._torrent_client
        torrent_rows = [t for t in torrents if not t.usenet]
        usenet_rows = [t for t in torrents if t.usenet]

        if torrent_rows and isinstance(torrent_client, NativeDownloadClient):
            try:
                bulk = await asyncio.to_thread(
                    torrent_client.get_torrent_statuses_bulk, torrent_rows
                )
            except Exception:  # noqa: BLE001
                return await self._fan_out_live_torrent_statuses(torrents)
            updated = [
                await self._apply_live_status(
                    t,
                    bulk.get(t.hash, (TorrentStatus.unknown, 0.0, 0, 0, 0)),
                    persist=False,
                )
                for t in torrent_rows
            ]
            if not usenet_rows:
                return updated
            usenet_updated = await self._fan_out_live_torrent_statuses(usenet_rows)
            by_id = {t.id: t for t in updated + usenet_updated}
            return [by_id[t.id] for t in torrents]

        return await self._fan_out_live_torrent_statuses(torrents)

    async def _fan_out_live_torrent_statuses(
        self, torrents: list[Torrent]
    ) -> list[Torrent]:
        sem = asyncio.Semaphore(_TORRENT_RPC_CONCURRENCY)

        async def _fetch(t: Torrent) -> Torrent:
            async with sem:
                try:
                    # The caller released the session. These calls share it, so
                    # none of them may touch it.
                    live = await asyncio.to_thread(
                        self.download_manager.get_torrent_status, t
                    )
                    return await self._apply_live_status(t, live, persist=False)
                except Exception:  # noqa: BLE001
                    return t

        return list(await asyncio.gather(*(_fetch(t) for t in torrents)))

    def _build_rich_torrents(
        self,
        torrents: list[Torrent],
        *,
        show_ctx: dict,
        movie_ctx: dict,
        progress_rows: dict,
        single_season_episodes_only: bool = False,
    ) -> list[RichTorrent]:
        result: list[RichTorrent] = []
        for t in torrents:
            media = None
            variant = ""
            if t.id in show_ctx:
                ctx = show_ctx[t.id]
                variant = ctx["variant"]
                seasons = sorted(ctx["seasons"]) if ctx["seasons"] else None
                episodes = sorted(ctx["episodes"]) if ctx["episodes"] else None
                if single_season_episodes_only and (
                    seasons is None or len(seasons) != 1
                ):
                    episodes = None
                media = TorrentMediaContext(
                    media_type="show",
                    media_id=ctx["show_id"],
                    media_name=ctx["show_name"],
                    media_year=ctx["show_year"],
                    metadata_provider=ctx["metadata_provider"],
                    seasons=seasons,
                    episodes=episodes,
                )
            elif t.id in movie_ctx:
                ctx = movie_ctx[t.id]
                variant = ctx["variant"]
                media = TorrentMediaContext(
                    media_type="movie",
                    media_id=ctx["movie_id"],
                    media_name=ctx["movie_name"],
                    media_year=ctx["movie_year"],
                    metadata_provider=ctx["metadata_provider"],
                )
            result.append(
                RichTorrent(
                    id=t.id,
                    status=t.status,
                    progress=t.progress,
                    num_peers=t.num_peers,
                    num_seeds=t.num_seeds,
                    download_speed=t.download_speed,
                    title=t.title,
                    quality=t.quality,
                    hash=t.hash,
                    usenet=t.usenet,
                    variant=variant,
                    media=media,
                    import_progress=self._build_progress_from_rows(
                        progress_rows.get(t.id, [])
                    ),
                )
            )
        return result

    async def _rich_torrents_for_ids(
        self,
        torrents: list[Torrent],
        *,
        live_status: bool,
        single_season_episodes_only: bool = False,
    ) -> list[RichTorrent]:
        if not torrents:
            return []
        if live_status:
            torrents = await self._fetch_live_torrent_statuses(torrents)
        torrent_ids = [t.id for t in torrents]
        show_ctx = await self.torrent_repository.get_show_contexts_for_torrents(
            torrent_ids
        )
        movie_ctx = await self.torrent_repository.get_movie_contexts_for_torrents(
            torrent_ids
        )
        progress_rows = (
            await self.torrent_repository.get_import_status_aggregates_for_torrents(
                torrent_ids
            )
        )
        return self._build_rich_torrents(
            torrents,
            show_ctx=show_ctx,
            movie_ctx=movie_ctx,
            progress_rows=progress_rows,
            single_season_episodes_only=single_season_episodes_only,
        )

    async def get_paginated_torrents_with_context(
        self,
        *,
        offset: int,
        limit: int,
        cursor: str | None = None,
        live_status: bool = True,
        query: TorrentListQuery | None = None,
    ) -> tuple[list[RichTorrent], int, str | None]:
        """SQL page + optional live RPC only for rows on that page."""
        (
            db_torrents,
            total,
            next_cursor,
        ) = await self.torrent_repository.get_torrents_paginated(
            offset=offset, limit=limit, cursor=cursor, query=query
        )
        if not db_torrents:
            return [], total, None
        page = await self._rich_torrents_for_ids(db_torrents, live_status=live_status)
        return page, total, next_cursor

    @staticmethod
    def _build_progress_from_rows(rows: list[tuple]) -> ImportProgress:
        if not rows:
            return ImportProgress()
        progress = ImportProgress(total=len(rows))
        for status_val, err, attempt in rows:
            if status_val == ImportOutcome.imported:
                progress.imported += 1
            elif status_val == ImportOutcome.ambiguous:
                progress.ambiguous += 1
            elif status_val in (ImportOutcome.failed_no_match, ImportOutcome.failed_io):
                progress.failed += 1
                if not progress.last_error:
                    progress.last_error = err
            else:
                progress.pending += 1
            if attempt and (
                progress.last_attempt_at is None or attempt > progress.last_attempt_at
            ):
                progress.last_attempt_at = attempt
        return progress

    async def _rollback_links_from_attempt(
        self,
        media_type: MediaType,
        link_ids: list[uuid.UUID],
        show_repository: "ShowRepository | None",
        movie_repository: "MovieRepository | None",
    ) -> None:
        if not link_ids:
            return
        if media_type == MediaType.show and show_repository is not None:
            for file_id in link_ids:
                try:
                    await show_repository.delete_episode_file(file_id=file_id)
                except Exception:
                    log.warning(
                        "Failed to roll back episode_file %s after link failure",
                        file_id,
                        exc_info=True,
                    )
        elif media_type == MediaType.movie and movie_repository is not None:
            for file_id in link_ids:
                try:
                    await movie_repository.delete_movie_file(file_id=file_id)
                except Exception:
                    log.warning(
                        "Failed to roll back movie_file %s after link failure",
                        file_id,
                        exc_info=True,
                    )

    async def _cleanup_after_link_failure(
        self,
        *,
        acquisition: TorrentAcquisition,
        media_type: MediaType,
        links_inserted: list[uuid.UUID],
        show_repository: "ShowRepository | None",
        movie_repository: "MovieRepository | None",
    ) -> bool:
        """Return False when removing a new client job did not finish."""
        torrent = acquisition.torrent
        await self._rollback_links_from_attempt(
            media_type,
            links_inserted,
            show_repository,
            movie_repository,
        )

        # Remote deletion is only safe when this attempt created both the
        # client resource and the DB row, and no other links remain on the
        # torrent. A concurrent loser may still see created_in_client=True while
        # save_torrent_outcome reports inserted=False.
        if not acquisition.owns_db_row:
            return True

        try:
            removed = await self._remove_orphan(torrent, acquisition=acquisition)
        except Exception:
            log.warning(
                "Failed to remove orphaned torrent %s after link failure",
                torrent.hash,
                exc_info=True,
            )
            return False
        return removed is not False

    async def download_and_link(
        self,
        indexer_result: IndexerQueryResult,
        media_type: MediaType,
        media_id: uuid.UUID,
        variant: str = "",
        quality_override: Quality | None = None,
        show_repository: "ShowRepository | None" = None,
        movie_repository: "MovieRepository | None" = None,
        episode_target: "tuple[int, int] | None" = None,
        title_override_by: uuid.UUID | None = None,
        principal_id: uuid.UUID | None = None,
        review_id: uuid.UUID | None = None,
        library: str | None = None,
        apply_reviewed_library: Callable[[], Awaitable[None]] | None = None,
        recovered: tuple[AcquisitionAttempt, Torrent] | None = None,
    ) -> Torrent:
        """
        Consolidated download + media linking.  Handles both TV and movie
        downloads through a single code path.

        Repositories are passed as method args (not constructor) to avoid
        circular DI between TorrentService and TV/Movie services.

        *episode_target* is an explicit ``(season_number, episode_number)`` link
        target used when the release title can't be parsed into season/episode —
        chiefly Season 0 specials, which release groups name by title rather than
        ``S00E00``. When set, linking targets exactly that episode instead of
        deriving the target from ``indexer_result.season/episode``.
        """
        # Verify the destination is still wanted BEFORE the download starts.
        # A torrent may have been queued by an auto-download sweep moments
        # before the user marks the show / season / episode / movie as
        # skipped; without this guard the download completes and gets
        # linked anyway, contradicting the skip choice.
        destination_wanted, seasons_by_number = await self._is_destination_wanted(
            indexer_result=indexer_result,
            media_type=media_type,
            media_id=media_id,
            show_repository=show_repository,
            movie_repository=movie_repository,
            episode_target=episode_target,
        )
        if not destination_wanted:
            log.info(
                "Skipping download for %s (%s) — destination is marked skipped",
                indexer_result.title,
                media_type.value,
            )
            msg = f"Destination for {indexer_result.title} is skipped"
            raise MediaSkippedError(msg)

        if recovered is None:
            acquisition = await self.download(
                indexer_result=indexer_result,
                title_override_by=title_override_by,
                principal_id=principal_id,
                review_id=review_id,
                library=library,
                apply_reviewed_library=apply_reviewed_library,
                media_type=media_type,
                media_id=media_id,
                variant=variant,
                quality_override=quality_override,
                episode_target=episode_target,
            )
        else:
            item, job = recovered
            acquisition = await self._accept_download(
                item,
                TorrentClientAddResult(torrent=job, created_in_client=False),
            )
        torrent = acquisition.torrent
        links_inserted: list[uuid.UUID] = []

        try:
            if acquisition.owns_client_resource:
                await self.pause_download(torrent=torrent)
            if media_type == MediaType.show:
                if show_repository is None:
                    msg = "show_repository is required for show downloads"
                    raise ValueError(msg)  # noqa: TRY301 — local control flow, triggers cleanup in except below
                linked_rows = await self._link_show(
                    torrent=torrent,
                    indexer_result=indexer_result,
                    show_id=media_id,
                    variant=variant,
                    quality_override=quality_override,
                    show_repository=show_repository,
                    seasons_by_number=seasons_by_number,
                    episode_target=episode_target,
                    links_inserted=links_inserted,
                    recovering=recovered is not None,
                )
                if linked_rows == 0:
                    # Every targeted episode is skipped (already-present
                    # quality+variant raises ConflictError from _link_show).
                    # Tear the torrent back down so we don't leave it spinning
                    # in the client with nothing to import (the import poller
                    # also can't reach it — is_due_for_retry skips torrents
                    # with zero linked files).
                    log.info(
                        "No episodes linked for torrent %s (all targeted "
                        "episodes skipped); running ownership-safe cleanup.",
                        torrent.title,
                    )
                    msg = f"No wanted episodes for {indexer_result.title}"
                    raise MediaSkippedError(  # noqa: TRY301 — local control flow, triggers cleanup in except below
                        msg
                    )
            elif media_type == MediaType.movie:
                if movie_repository is None:
                    msg = "movie_repository is required for movie downloads"
                    raise ValueError(msg)  # noqa: TRY301 — local control flow, triggers cleanup in except below
                await self._link_movie(
                    torrent=torrent,
                    indexer_result=indexer_result,
                    movie_id=media_id,
                    variant=variant,
                    quality_override=quality_override,
                    movie_repository=movie_repository,
                    links_inserted=links_inserted,
                    recovering=recovered is not None,
                )
        except Exception as exc:
            # ``download()`` already committed the torrent row, so any failure
            # between there and a successful link leaves an UNLINKED torrent
            # (the "ghost" on the torrents page). The common case is an
            # IntegrityError: an auto/continuous/manual re-download for a
            # media+quality that's already linked to a different torrent hits
            # the movie_file/episode_file PK. Tear the just-created torrent
            # fully back down — client copy AND DB row — not just the client.
            if isinstance(exc, IntegrityError):
                log.exception(
                    "Media file already exists for torrent %s; removing the duplicate torrent",
                    torrent.title,
                )
            elif isinstance(exc, ConflictError):
                log.info(
                    "Duplicate quality+variant for torrent %s; removing the unused download",
                    torrent.title,
                )
            else:
                log.exception(
                    "Linking failed for torrent %s; removing the orphaned torrent",
                    torrent.title,
                )
            cleaned = await self._cleanup_after_link_failure(
                acquisition=acquisition,
                media_type=media_type,
                links_inserted=links_inserted,
                show_repository=show_repository,
                movie_repository=movie_repository,
            )
            if acquisition.attempt is not None:
                if recovered is not None or not cleaned:
                    await self._unknown_delivery(acquisition.attempt)
                    raise AcquisitionOutcomeUnknownError from None
                await self.torrent_repository.acquisitions.advance(
                    acquisition.attempt, "rejected"
                )
            if isinstance(exc, IntegrityError):
                raise ConflictError(EXISTING_QUALITY_VARIANT_MSG) from exc
            raise
        else:
            log.info(
                "Successfully linked torrent %s to %s %s",
                torrent.title,
                media_type.value,
                media_id,
            )
            if acquisition.attempt is not None:
                try:
                    await self.torrent_repository.acquisitions.advance(
                        acquisition.attempt,
                        "confirmed",
                        torrent_id=torrent.id,
                    )
                except Exception:  # noqa: BLE001 — a lost reply cannot prove rejection
                    raise AcquisitionOutcomeUnknownError from None
            # Record the grab in the durable history log (refreshed with the
            # outcome + file snapshot at import time). Best-effort.
            try:
                await self.torrent_repository.record_torrent_downloaded(
                    torrent, media_type=media_type.value, media_id=media_id
                )
            except Exception:
                log.warning(
                    "Failed to record torrent history for %s",
                    torrent.hash,
                    exc_info=True,
                )
            # Re-read DB status to respect user-pause that may have happened
            # between download() and now
            if recovered is None and acquisition.owns_client_resource:
                try:
                    db_torrent = await self.torrent_repository.get_torrent_by_id(
                        torrent.id
                    )
                    if db_torrent.status != TorrentStatus.paused:
                        await self.resume_download(torrent=torrent)
                except Exception as exc:  # noqa: BLE001 — the link is already confirmed
                    log.warning(
                        "Check the linked client job %s (%s)",
                        torrent.id,
                        type(exc).__name__,
                    )
            # Fire-and-forget metadata verifier. Torrent payloads we could
            # inspect upfront were already gated in download(); this catches
            # magnets (whose file dict needs swarm metadata) and any case
            # where the pre-add fetch failed. No-ops fast when the backend
            # already has the file list.
            if not indexer_result.usenet:
                self._spawn_post_add_verifier(torrent)

        return torrent

    async def _is_destination_wanted(
        self,
        indexer_result: IndexerQueryResult,
        media_type: MediaType,
        media_id: uuid.UUID,
        show_repository: "ShowRepository | None" = None,
        movie_repository: "MovieRepository | None" = None,
        episode_target: "tuple[int, int] | None" = None,
    ) -> "tuple[bool, dict | None]":
        """Return (wanted, seasons_by_number) for the show/movie destination.

        *wanted* is False when the show / movie / target seasons + episodes are
        all currently skipped. The auto-download path may queue a torrent
        moments before the user marks the destination skipped; this guard
        catches that race before the download burns disk + import time.

        *seasons_by_number* is the ``{season.number: season}`` dict built from
        the already-fetched show (eager-loaded by ``get_show_by_id``). Callers
        can pass it straight to ``_link_show`` to skip redundant DB round-trips.
        It is ``None`` for the movie path or when the show could not be loaded.
        """
        if media_type == MediaType.movie:
            movie = (
                await movie_repository.get_movie_by_id(movie_id=media_id)
                if movie_repository
                else None
            )
            if movie is None:
                msg = "Movie not found."
                raise NotFoundError(msg)
            return not movie.skipped, None

        show = (
            await show_repository.get_show_by_id(show_id=media_id)
            if show_repository
            else None
        )
        if show is None:
            msg = "Show not found."
            raise NotFoundError(msg)
        if getattr(show, "skipped", False):
            return False, None

        # Build a season lookup from the eager-loaded show — avoids per-season
        # DB round-trips in both loops below and in the hot _link_show path.
        seasons_by_number: dict = {season.number: season for season in show.seasons}

        # Explicit target (e.g. a Season 0 special grabbed by title): wanted is
        # decided solely by that episode's / season's skip state, not the
        # release's parsed season/episode.
        if episode_target is not None:
            target_season_number, target_episode_number = episode_target
            season = seasons_by_number.get(target_season_number)
            if season is None:
                return True, seasons_by_number
            if getattr(season, "skipped", False):
                return False, seasons_by_number
            ep = next(
                (
                    e
                    for e in season.episodes
                    if e.number == EpisodeNumber(target_episode_number)
                ),
                None,
            )
            if ep is None:
                return True, seasons_by_number
            return (not getattr(ep, "skipped", False)), seasons_by_number

        target_seasons = list(indexer_result.season or [])
        if not target_seasons:
            return True, seasons_by_number

        # If every targeted season is skipped → no download. If at least one
        # season is wanted, proceed (per-episode skip is enforced below).
        # A missing season (not in map) is treated as wanted (permissive).
        any_season_wanted = False
        for season_number in target_seasons:
            season = seasons_by_number.get(season_number)
            if season is None:
                any_season_wanted = True
                continue
            if not getattr(season, "skipped", False):
                any_season_wanted = True
        if not any_season_wanted:
            return False, seasons_by_number

        # For episode-specific torrents, drop when every targeted episode in
        # every targeted season is skipped (e.g. user pruned the multi-pack
        # while it was already in flight).
        target_episodes = list(indexer_result.episode or [])
        if not target_episodes:
            return True, seasons_by_number
        any_episode_wanted = False
        for season_number in target_seasons:
            season = seasons_by_number.get(season_number)
            if season is None:
                any_episode_wanted = True
                continue
            ep_map = {ep.number: ep for ep in season.episodes}
            for ep_number in target_episodes:
                ep = ep_map.get(EpisodeNumber(ep_number))
                if ep is None:
                    continue
                if not getattr(ep, "skipped", False):
                    any_episode_wanted = True
        return any_episode_wanted, seasons_by_number

    async def _link_show(
        self,
        torrent: Torrent,
        indexer_result: IndexerQueryResult,
        show_id: uuid.UUID,
        variant: str,
        show_repository: "ShowRepository",
        quality_override: Quality | None = None,
        seasons_by_number: "dict | None" = None,
        episode_target: "tuple[int, int] | None" = None,
        links_inserted: list[uuid.UUID] | None = None,
        recovering: bool = False,
    ) -> int:
        """Create EpisodeFile records linking torrent to show episodes.

        Returns the number of newly created EpisodeFile rows (existing rows
        are skipped). A return value of 0 means every targeted episode is
        skipped. If every targeted episode already has this quality+variant,
        raises ``ConflictError`` instead.

        *seasons_by_number* is an optional pre-built ``{season.number: season}``
        dict (from the show already loaded by ``_is_destination_wanted``).  When
        provided, per-season DB round-trips are skipped; a missing entry raises
        the same ``NotFoundError`` that ``get_season_by_number`` would.  When
        ``None``, falls back to the repository query.
        """
        from miramedia.exceptions import NotFoundError

        skipped_existing = False
        recovered_links = 0
        quality = (
            quality_override if quality_override is not None else indexer_result.quality
        )
        pending: list[EpisodeFile] = []

        # Explicit-target link (Season 0 specials and any other release whose
        # title can't be parsed into S/E). Link exactly the targeted episode,
        # bypassing the indexer_result.season parse that would otherwise be
        # empty and create zero rows.
        if episode_target is not None:
            target_season_number, target_episode_number = episode_target
            if seasons_by_number is not None:
                season = seasons_by_number.get(target_season_number)
                if season is None:
                    msg = (
                        f"Season number {target_season_number} for show_id "
                        f"{show_id} not found."
                    )
                    raise NotFoundError(msg)
            else:
                season = await show_repository.get_season_by_number(
                    season_number=target_season_number, show_id=show_id
                )
            if getattr(season, "skipped", False):
                return 0
            ep = next(
                (
                    e
                    for e in season.episodes
                    if e.number == EpisodeNumber(target_episode_number)
                ),
                None,
            )
            if ep is None or getattr(ep, "skipped", False):
                return 0
            existing = {
                (f.episode_id, f.quality, f.variant): f.torrent_id
                for f in await show_repository.get_episode_files_by_season_id(
                    season_id=season.id
                )
            }
            if (ep.id, quality, variant) in existing:
                if recovering and existing[(ep.id, quality, variant)] == torrent.id:
                    return 1
                raise ConflictError(EXISTING_QUALITY_VARIANT_MSG)
            await show_repository.add_episode_file(
                episode_file=EpisodeFile(
                    episode_id=ep.id,
                    quality=quality,
                    torrent_id=torrent.id,
                    source_info_hash=torrent.deny_key,
                    variant=variant,
                )
            )
            return 1

        for season_number in indexer_result.season:
            if seasons_by_number is not None:
                season = seasons_by_number.get(season_number)
                if season is None:
                    msg = f"Season number {season_number} for show_id {show_id} not found."
                    raise NotFoundError(msg)
            else:
                season = await show_repository.get_season_by_number(
                    season_number=season_number, show_id=show_id
                )
            season_skipped = getattr(season, "skipped", False)
            episodes_by_number = {
                episode.number: episode for episode in season.episodes
            }

            def _is_skipped(
                ep: Episode, _season_skipped: bool = season_skipped
            ) -> bool:
                return _season_skipped or getattr(ep, "skipped", False)

            if indexer_result.episode:
                episode_ids = []
                missing_episodes = []
                skipped_episodes = []
                for ep_number in indexer_result.episode:
                    ep = episodes_by_number.get(EpisodeNumber(ep_number))
                    if ep is None:
                        missing_episodes.append(ep_number)
                        continue
                    if _is_skipped(ep):
                        skipped_episodes.append(ep_number)
                        continue
                    episode_ids.append(ep.id)
                if missing_episodes:
                    log.warning(
                        "Some episodes from indexer result were not found in season %s "
                        "for show %s and will be skipped: %s",
                        season.id,
                        show_id,
                        ", ".join(str(ep) for ep in missing_episodes),
                    )
                if skipped_episodes:
                    log.info(
                        "Skipping linking for episodes marked skipped in season %s "
                        "of show %s: %s",
                        season.id,
                        show_id,
                        ", ".join(str(ep) for ep in skipped_episodes),
                    )
            else:
                episode_ids = [
                    episode.id
                    for episode in season.episodes
                    if not _is_skipped(episode)
                ]
                skipped_in_pack = [
                    episode.number
                    for episode in season.episodes
                    if _is_skipped(episode)
                ]
                if skipped_in_pack:
                    log.info(
                        "Season pack for season %s of show %s: omitting %d skipped "
                        "episode(s) from import: %s",
                        season.id,
                        show_id,
                        len(skipped_in_pack),
                        ", ".join(str(ep) for ep in skipped_in_pack),
                    )

            existing_files = {
                (f.episode_id, f.quality, f.variant): f.torrent_id
                for f in await show_repository.get_episode_files_by_season_id(
                    season_id=season.id
                )
            }

            for episode_id in episode_ids:
                if (episode_id, quality, variant) in existing_files:
                    if (
                        recovering
                        and existing_files[(episode_id, quality, variant)] == torrent.id
                    ):
                        recovered_links += 1
                    skipped_existing = True
                    log.debug(
                        "Episode file already exists for episode %s, skipping",
                        episode_id,
                    )
                    continue
                pending.append(
                    EpisodeFile(
                        episode_id=episode_id,
                        quality=quality,
                        torrent_id=torrent.id,
                        source_info_hash=torrent.deny_key,
                        variant=variant,
                    )
                )

        if pending:
            await show_repository.add_episode_files(pending)
            if links_inserted is not None:
                links_inserted.extend(episode_file.id for episode_file in pending)
            return len(pending) + recovered_links
        if skipped_existing and not recovered_links:
            raise ConflictError(EXISTING_QUALITY_VARIANT_MSG)
        return recovered_links

    async def _link_movie(
        self,
        torrent: Torrent,
        indexer_result: IndexerQueryResult,
        movie_id: uuid.UUID,
        variant: str,
        movie_repository: "MovieRepository",
        quality_override: Quality | None = None,
        links_inserted: list[uuid.UUID] | None = None,
        recovering: bool = False,
    ) -> None:
        """Create MovieFile record linking torrent to movie."""
        from miramedia.movies.schemas import MovieFile as MovieFileSchema

        quality = (
            quality_override if quality_override is not None else indexer_result.quality
        )
        existing = {
            (f.quality, f.variant): f.torrent_id
            for f in await movie_repository.get_movie_files_by_movie_id(
                movie_id=movie_id
            )
        }
        if (quality, variant) in existing:
            if recovering and existing[(quality, variant)] == torrent.id:
                return
            raise ConflictError(EXISTING_QUALITY_VARIANT_MSG)

        movie_file = MovieFileSchema(
            movie_id=movie_id,
            quality=quality,
            torrent_id=torrent.id,
            source_info_hash=torrent.deny_key,
            variant=variant,
        )
        await movie_repository.add_movie_file(movie_file=movie_file)
        if links_inserted is not None:
            links_inserted.append(movie_file.id)

    # ---- Integrity mismatch (SHA1 audit) ---------------------------------

    async def list_integrity_mismatches(
        self,
        *,
        offset: int,
        limit: int,
        show_service: "ShowService",
        movie_service: "MovieService",
    ) -> PaginatedIntegrityMismatches:
        """List imported files whose integrity audit recorded a SHA1 mismatch.

        Global order is shows first (by file id), then movies (by file id).
        Page keys and total come from one SQL snapshot; path resolution runs
        only after the request session is released.
        """
        page_limit = min(limit, INTEGRITY_MISMATCH_MAX_LIMIT)
        show_repo = show_service.show_repository
        movie_repo = movie_service.movie_repository

        page = await self.torrent_repository.paginate_sha1_mismatch_keys(
            offset=offset,
            limit=page_limit,
        )
        show_ids = [key.file_id for key in page.keys if key.media_type == "show"]
        movie_ids = [key.file_id for key in page.keys if key.media_type == "movie"]

        show_rows_map = await show_repo.get_sha1_mismatch_episode_files_by_ids(show_ids)
        movie_rows_map = await movie_repo.get_sha1_mismatch_movie_files_by_ids(
            movie_ids
        )
        show_rows = [show_rows_map[fid] for fid in show_ids if fid in show_rows_map]
        movie_rows = [movie_rows_map[fid] for fid in movie_ids if fid in movie_rows_map]

        episode_context = await show_repo.batch_episodes_with_context(
            [row.episode_id for row in show_rows]
        )
        shows = await show_repo.get_shows_by_ids(
            list({ctx.show_id for ctx in episode_context.values()})
        )
        movie_names = await movie_repo.get_movie_names_by_ids(
            [row.movie_id for row in movie_rows]
        )
        movies = await movie_repo.get_movies_by_ids(
            [row.movie_id for row in movie_rows]
        )

        from miramedia.database import release_sessions_before_external_io

        await release_sessions_before_external_io(
            self.torrent_repository.db,
            show_repo.db,
            movie_repo.db,
        )

        layout = IntegrityPathLayout.from_config()
        show_paths = await batch_resolve_episode_paths_async(
            show_rows, episode_context, shows, layout
        )
        movie_paths = await batch_resolve_movie_paths_async(movie_rows, movies, layout)

        out: list[IntegrityMismatch] = []
        for key in page.keys:
            if key.media_type == "show":
                row = show_rows_map.get(key.file_id)
                if row is None:
                    continue
                media_title = ""
                episode_label: str | None = None
                try:
                    ctx = episode_context[row.episode_id]
                    media_title = ctx.show_name
                    episode_label = f"S{ctx.season_number:02d}E{ctx.episode_number:02d}"
                except Exception:
                    log.exception(
                        "Failed to resolve show title for mismatched episode_file %s",
                        row.id,
                    )
                path = show_paths.get(row.id)
                out.append(
                    IntegrityMismatch(
                        file_id=row.id,
                        media_type="show",
                        media_title=media_title,
                        episode=episode_label,
                        path=str(path) if path is not None else None,
                        quality=Quality(row.quality),
                        variant_tag=row.variant or "",
                        import_error=row.import_error or "",
                        detected_at=row.last_attempt_at,
                    )
                )
            else:
                row = movie_rows_map.get(key.file_id)
                if row is None:
                    continue
                media_title = ""
                try:
                    media_title = movie_names[row.movie_id]
                except Exception:
                    log.exception(
                        "Failed to resolve movie title for mismatched movie_file %s",
                        row.id,
                    )
                path = movie_paths.get(row.id)
                out.append(
                    IntegrityMismatch(
                        file_id=row.id,
                        media_type="movie",
                        media_title=media_title,
                        episode=None,
                        path=str(path) if path is not None else None,
                        quality=Quality(row.quality),
                        variant_tag=row.variant or "",
                        import_error=row.import_error or "",
                        detected_at=row.last_attempt_at,
                    )
                )

        page_span = len(page.keys)
        next_offset = (
            offset + page_span
            if page_span > 0 and offset + page_span < page.total
            else None
        )
        return PaginatedIntegrityMismatches(
            items=out,
            total=page.total,
            offset=offset,
            limit=page_limit,
            next_offset=next_offset,
        )

    async def rebaseline_file(
        self,
        *,
        media_type: MediaType,
        file_id: uuid.UUID,
        show_service: "ShowService",
        movie_service: "MovieService",
    ) -> IntegrityActionResult:
        """Accept the on-disk file: clear error + sha1 so the next audit re-baselines."""
        await self._clear_integrity_state(
            media_type=media_type,
            file_id=file_id,
            reset_sha1=True,
            show_service=show_service,
            movie_service=movie_service,
        )
        return IntegrityActionResult(ok=True)

    async def dismiss_mismatch(
        self,
        *,
        media_type: MediaType,
        file_id: uuid.UUID,
        show_service: "ShowService",
        movie_service: "MovieService",
    ) -> IntegrityActionResult:
        """Clear the mismatch error only; keep sha1 so the next audit re-verifies."""
        await self._clear_integrity_state(
            media_type=media_type,
            file_id=file_id,
            reset_sha1=False,
            show_service=show_service,
            movie_service=movie_service,
        )
        return IntegrityActionResult(ok=True)

    async def _clear_integrity_state(
        self,
        *,
        media_type: MediaType,
        file_id: uuid.UUID,
        reset_sha1: bool,
        show_service: "ShowService",
        movie_service: "MovieService",
    ) -> None:
        if media_type == MediaType.show:
            row = await show_service.show_repository.get_episode_file_by_id(file_id)
            if row is None:
                msg = f"File {file_id} not found"
                raise NotFoundError(msg)
            import_error = row.import_error or ""
            if (
                row.import_status != ImportOutcome.imported
                or not import_error.startswith("sha1 mismatch")
            ):
                msg = "Integrity mismatch is no longer present for this file"
                raise ConflictError(msg)
            cleared = await show_service.show_repository.clear_file_integrity_state(
                file_id,
                expected_sha1=row.sha1,
                expected_import_error=import_error,
                reset_sha1=reset_sha1,
            )
        elif media_type == MediaType.movie:
            row = await movie_service.movie_repository.get_movie_file_by_id(file_id)
            if row is None:
                msg = f"File {file_id} not found"
                raise NotFoundError(msg)
            import_error = row.import_error or ""
            if (
                row.import_status != ImportOutcome.imported
                or not import_error.startswith("sha1 mismatch")
            ):
                msg = "Integrity mismatch is no longer present for this file"
                raise ConflictError(msg)
            cleared = await movie_service.movie_repository.clear_file_integrity_state(
                file_id,
                expected_sha1=row.sha1,
                expected_import_error=import_error,
                reset_sha1=reset_sha1,
            )
        else:
            msg = f"File {file_id} not found"
            raise NotFoundError(msg)

        if not cleared:
            msg = "Integrity mismatch is no longer present for this file"
            raise ConflictError(msg)
