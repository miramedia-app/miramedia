"""Release screening gates for torrents, mixed into TorrentService."""

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from miramedia.events.bus import Event, get_event_bus
from miramedia.exceptions import (
    ExecutableTitleError,
    NotFoundError,
    NoVideoFilesError,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.manager import DownloadManager
from miramedia.torrents.metrics import inc_screening_rejection
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.schemas import MediaType, Torrent, TorrentStatus

if TYPE_CHECKING:
    from miramedia.torrents.inspection import TorrentFile

log = logging.getLogger(__name__)


class TorrentScreeningMixin:
    # Provided by TorrentService.__init__.
    torrent_repository: TorrentRepository
    download_manager: DownloadManager

    async def filter_deny_listed(
        self, results: list[IndexerQueryResult]
    ) -> list[IndexerQueryResult]:
        """Drop unsafe candidate results before they reach the scorer.

        Two screens run here:

        * release names that advertise an executable payload — local, and
          applied to every result regardless of URL scheme;
        * magnet info-hashes and Usenet release keys on the deny-list — both
          are a cheap local step. ``.torrent`` URL results are left untouched
          by this second screen (the pre-add inspection in :meth:`download`
          rejects them if blocked, at the cost of one HTTP fetch per attempt).

        Filtering poisoned candidates here, rather than only at
        :meth:`download`, lets the scorer fall through to the next legitimate
        release in the same run instead of leaving the episode unfetched.
        """
        if not results:
            return results
        from miramedia.indexers.release_identity import deny_key
        from miramedia.torrents.parsing import is_malware_release_title

        screened: list[IndexerQueryResult] = []
        for r in results:
            if is_malware_release_title(r.title):
                log.warning(
                    "Release-name filter: dropping %r — name advertises an "
                    "executable payload",
                    r.title,
                )
                continue
            screened.append(r)
        if len(screened) != len(results):
            log.info(
                "Release-name filter: dropped %d/%d result(s)",
                len(results) - len(screened),
                len(results),
            )
        results = screened
        if not results:
            return results

        hashes = {
            idx: key for idx, result in enumerate(results) if (key := deny_key(result))
        }

        if not hashes:
            return results

        unique_hashes = set(hashes.values())
        blocked = await self.torrent_repository.get_blocked_hashes(list(unique_hashes))

        if not blocked:
            log.info(
                "Deny-list filter: checked %d release key(s) against deny-list, none blocked. Keys: %s",
                len(unique_hashes),
                sorted(unique_hashes),
            )
            return results

        kept: list[IndexerQueryResult] = []
        dropped = 0
        for idx, r in enumerate(results):
            h = hashes.get(idx)
            if h in blocked:
                log.info("Deny-list filter: dropping %r (hash=%s)", r.title, h)
                dropped += 1
                continue
            kept.append(r)
        if dropped:
            log.info(
                "Deny-list filter: dropped %d/%d result(s)",
                dropped,
                len(results),
            )
        return kept

    @staticmethod
    def _format_file_preview(files: "list[TorrentFile]", limit: int = 5) -> str:
        """Human-readable ``name (size)`` preview of the first *limit* files."""
        return (
            ", ".join(
                f"{f.path.name} ({f.size / 1024 / 1024:.1f}MB)" for f in files[:limit]
            )
            or "<empty>"
        )

    @classmethod
    def _warn_suspicious_side_files(
        cls, gate: str, title: str, files: "list[TorrentFile]"
    ) -> None:
        from miramedia.torrents.inspection import suspicious_payload_files

        suspicious = suspicious_payload_files(files)
        if suspicious:
            log.warning(
                "%s: %s has a real video but also %d executable/script file(s): %s",
                gate,
                title,
                len(suspicious),
                cls._format_file_preview(suspicious),
            )

    async def _preflight_reject(
        self,
        indexer_result: IndexerQueryResult,
        *,
        title_override_by: UUID | None = None,
        media_type: MediaType | None = None,
        media_id: UUID | None = None,
    ) -> str | None:
        """Run the deny-list + file inspection gates pre-add.

        ``title_override_by`` is the superuser who confirmed an executable name. The
        other gates still apply.

        Returns the info-hash if we managed to compute one — the caller uses
        it to decide whether post-add verification is still needed (only the
        magnet branch leaves the file list unknown).
        """
        from miramedia.database import release_session_before_external_io
        from miramedia.torrents.inspection import (
            TorrentInspection,
            has_meaningful_video,
            inspect_torrent,
        )
        from miramedia.torrents.parsing import (
            is_malware_release_title,
            usenet_release_key,
        )

        # Cheapest gate first: a release name that advertises an executable
        # payload never earns an HTTP fetch or a swarm join.
        flagged = is_malware_release_title(indexer_result.title)
        if flagged and title_override_by is not None:
            log.warning(
                "Title gate override: user_id=%s title=%r",
                title_override_by,
                indexer_result.title,
            )
        elif flagged:
            log.warning(
                "Refusing torrent %r — release name advertises an executable payload",
                indexer_result.title,
            )
            msg = (
                f"Torrent {indexer_result.title!r} release name advertises "
                "an executable payload"
            )
            inc_screening_rejection("preflight_title")
            raise ExecutableTitleError(msg)

        if indexer_result.usenet:
            # An NZB lists posts and not the files inside them.
            inspection = TorrentInspection(
                info_hash=usenet_release_key(indexer_result.title, indexer_result.size),
                files=None,
            )
        else:
            # inspect_torrent may HTTP-fetch a .torrent payload + parse it.
            # Release the session through that fetch.
            await release_session_before_external_io(self.torrent_repository.db)
            inspection = await asyncio.to_thread(inspect_torrent, indexer_result)

        if inspection.info_hash and await self.torrent_repository.is_hash_blocked(
            inspection.info_hash
        ):
            log.warning(
                "Refusing release %r — %s is on the deny-list",
                indexer_result.title,
                inspection.info_hash,
            )
            msg = f"Torrent {indexer_result.title!r} is on the deny-list"
            inc_screening_rejection("preflight_denylist")
            raise NoVideoFilesError(msg)

        if (
            inspection.info_hash
            and indexer_result.source_site_id
            and media_type
            and media_id
        ):
            from miramedia.torrents.evidence_store import record_observation

            await record_observation(
                inspection.info_hash,
                inspection.files,
                stage="preflight",
                source=(indexer_result.source_site_id, media_type.value, media_id),
            )
        if inspection.files is not None and not has_meaningful_video(inspection.files):
            preview = self._format_file_preview(inspection.files)
            log.warning(
                "Refusing torrent %r — no meaningful video in payload (%d files: %s)",
                indexer_result.title,
                len(inspection.files),
                preview,
            )
            if inspection.info_hash:
                await self.torrent_repository.add_blocked_hash(
                    inspection.info_hash,
                    title=indexer_result.title,
                    reason="no_meaningful_video",
                )
                log.info(
                    "Added %s (%s) to deny-list",
                    inspection.info_hash,
                    indexer_result.title,
                )
            msg = f"Torrent {indexer_result.title!r} contains no meaningful video files"
            inc_screening_rejection("preflight_no_video")
            raise NoVideoFilesError(msg)

        if inspection.files is not None:
            self._warn_suspicious_side_files(
                "Pre-add inspect", indexer_result.title, inspection.files
            )
        return inspection.info_hash

    def _spawn_post_add_verifier(self, torrent: Torrent) -> None:
        """Fire-and-forget background task; suppresses task warnings."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("No running event loop — skipping post-add verifier")
            return
        task = loop.create_task(self._verify_torrent_has_video_files(torrent))
        task.add_done_callback(self._log_verifier_failure)

    @staticmethod
    def _log_verifier_failure(task: "asyncio.Task[None]") -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log.error("Post-add metadata verifier crashed", exc_info=exc)

    async def _verify_torrent_has_video_files(
        self,
        torrent: Torrent,
        *,
        timeout_seconds: float = 900.0,
        poll_interval_seconds: float = 5.0,
    ) -> None:
        """Poll the download client until metadata arrives, then enforce video.

        This is the *early* decoy gate: catching a bad payload here aborts the
        transfer before the bandwidth is spent. For a magnet the file list only
        exists once swarm metadata resolves, which routinely takes longer than
        a minute — hence the 15-minute window. (The original 60s budget expired
        before metadata arrived on every observed magnet, so this gate never
        once reached a verdict in practice.)

        At the timeout the torrent is paused and the user gets a message. A
        user can resume it, and :meth:`reject_decoy_downloads` then runs the
        same content check at completion.

        When the file list does arrive and contains no meaningful video
        (i.e. only sample/decoy clips alongside other payloads), the torrent
        is removed (data deleted), linked episode/movie file rows are
        dropped, and the info-hash is added to the deny-list so the same
        release can't be re-queued.
        """
        from miramedia.torrents.evidence_store import record_observation
        from miramedia.torrents.inspection import has_meaningful_video

        log.info(
            "Post-add verifier: watching %s (hash=%s) for metadata",
            torrent.title,
            torrent.hash,
        )
        deadline = asyncio.get_event_loop().time() + timeout_seconds
        while True:
            try:
                files = await asyncio.to_thread(
                    self.download_manager.get_torrent_files, torrent
                )
            except Exception:
                log.exception(
                    "Post-add verifier: file lookup failed for %s",
                    torrent.title,
                )
                files = None

            if files is not None:
                await record_observation(
                    torrent.hash, files, stage="metadata", torrent_id=torrent.id
                )
                preview = self._format_file_preview(files)
                if has_meaningful_video(files):
                    self._warn_suspicious_side_files(
                        "Post-add verifier", torrent.title, files
                    )
                    await self._skip_unneeded_files(torrent, files)
                    log.info(
                        "Post-add verifier: %s OK (%d files: %s)",
                        torrent.title,
                        len(files),
                        preview,
                    )
                    return
                log.warning(
                    "Post-add verifier: removing %s — no meaningful video (%d files: %s)",
                    torrent.title,
                    len(files),
                    preview,
                )
                inc_screening_rejection("post_add_verifier")
                await self._block_and_remove(torrent, reason="no_meaningful_video")
                return

            if asyncio.get_event_loop().time() >= deadline:
                log.warning(
                    "Post-add verifier: no file list for %s after %ss — pausing",
                    torrent.title,
                    int(timeout_seconds),
                )
                await self._pause_unchecked(torrent, timeout_seconds=timeout_seconds)
                return
            await asyncio.sleep(poll_interval_seconds)

    async def _skip_unneeded_files(
        self, torrent: Torrent, files: "list[TorrentFile]"
    ) -> None:
        """Download only the useful files, when the administrator wants that."""
        from miramedia.config import MiraMediaConfig
        from miramedia.torrents.inspection import unneeded_files

        if not MiraMediaConfig().torrents.skip_unneeded_files:
            return
        unneeded = unneeded_files(files)
        if not unneeded:
            return
        try:
            await asyncio.to_thread(
                self.download_manager.skip_files, torrent, {f.path for f in unneeded}
            )
        except Exception:
            # The download is still good. It only has more files.
            log.exception("Could not skip the unneeded files of %s", torrent.title)
            return
        log.info(
            "Skipped %d unneeded file(s) of %s: %s",
            len(unneeded),
            torrent.title,
            self._format_file_preview(unneeded),
        )

    async def _pause_unchecked(
        self, torrent: Torrent, *, timeout_seconds: float
    ) -> None:
        """Pause a download that nobody could check, and tell the user.

        Like :meth:`_block_and_remove`, it runs after the request of the caller.
        """
        from miramedia.database import (
            SessionLocalBackground,
            release_session_before_external_io,
        )
        from miramedia.notifications.schemas import NotificationCategory
        from miramedia.notifications.service import notify_administrators
        from miramedia.torrents.repository import ACTIVE_TORRENT_STATUSES

        if SessionLocalBackground is None:
            log.error(
                "Background sessions unavailable — cannot pause %s", torrent.title
            )
            return
        async with SessionLocalBackground() as db:
            repository = TorrentRepository(db)
            try:
                current = await repository.get_torrent_by_id(torrent.id)
            except NotFoundError:
                return
            if current.status not in ACTIVE_TORRENT_STATUSES:
                return
            await release_session_before_external_io(db)
            await asyncio.to_thread(self.download_manager.pause_torrent, current)
            await repository.save_torrent(
                current.model_copy(update={"status": TorrentStatus.paused})
            )
        get_event_bus().publish(
            Event(type="torrent.updated", data={"id": str(torrent.id)})
        )
        await notify_administrators(
            "Download paused",
            f"{torrent.title!r} gave no file list in {int(timeout_seconds // 60)} "
            "minutes, so its files could not be checked. Resume it in Torrents to "
            "try again, or delete it.",
            category=NotificationCategory.library,
        )

    @staticmethod
    def _has_acceptable_content(torrent: Torrent, files: "list[TorrentFile]") -> bool:
        """Apply the video rule. An archive of a Usenet job is no reason to reject.

        SABnzbd can leave an archive packed, and the import unpacks it.
        """
        from miramedia.torrents.inspection import (
            has_meaningful_video,
            suspicious_payload_files,
        )
        from miramedia.torrents.parsing import is_archive_file

        if has_meaningful_video(files):
            return True
        return (
            torrent.usenet
            and any(is_archive_file(f.path) for f in files)
            and not suspicious_payload_files(files)
        )

    def _finished_files(self, torrent: Torrent) -> "list[TorrentFile] | None":
        """Return the file list of the client, or else the files on the disk.

        SABnzbd gives no file list. The disk lookup accepts only the exact folder
        of the title, because a rejection deletes the download.
        """
        from miramedia.torrents.paths import completed_dir_for_title

        try:
            files = self.download_manager.get_torrent_files(torrent)
        except Exception:
            log.exception("Completion gate: file lookup failed for %s", torrent.title)
            files = None
        if files is not None:
            return files
        folder = completed_dir_for_title(torrent.title)
        return self._files_in(folder) if folder is not None else None

    @staticmethod
    def _files_in(folder: Path) -> "list[TorrentFile] | None":
        from miramedia.imports.files import list_files_recursively
        from miramedia.torrents.inspection import TorrentFile

        root = folder.resolve()
        return [
            TorrentFile(path=path.relative_to(folder), size=path.stat().st_size)
            for path in list_files_recursively(folder)
            if path.is_file()
            and not path.is_symlink()
            and path.resolve().is_relative_to(root)
        ] or None

    def _is_disguised(self, torrent: Torrent) -> bool:
        """Return True when each real-looking video is a renamed program or archive.

        Reads only the exact folder of the title, because a rejection deletes the
        download.
        """
        from miramedia.torrents.inspection import is_disguised_file
        from miramedia.torrents.parsing import is_video_file
        from miramedia.torrents.paths import completed_dir_for_title

        folder = completed_dir_for_title(torrent.title)
        files = self._files_in(folder) if folder is not None else None
        if folder is None or not files:
            return False
        disguised = [
            f
            for f in files
            if is_video_file(f.path) and is_disguised_file(folder / f.path)
        ]
        if not disguised:
            return False
        log.warning(
            "Completion gate: %s has files that only look like a video: %s",
            torrent.title,
            self._format_file_preview(disguised),
        )
        rest = [f for f in files if f not in disguised]
        return not self._has_acceptable_content(torrent, rest)

    async def reject_decoy_downloads(self, torrents: list[Torrent]) -> list[Torrent]:
        """Return the torrents that still look like real video releases.

        Completion-time backstop for :meth:`_verify_torrent_has_video_files`.
        Once a download reports finished the client necessarily knows the full
        file list, so unlike the post-add verifier this gate cannot be defeated
        by slow magnet metadata. Rejected torrents are deny-listed, unlinked
        and deleted (data included) via :meth:`_block_and_remove`.

        Callers run this *before* persisting the finished status, so a rejected
        torrent never reaches the import sweep.
        """
        from miramedia.torrents.evidence_store import record_observation

        kept: list[Torrent] = []
        for torrent in torrents:
            disguised = False
            try:
                files = await asyncio.to_thread(self._finished_files, torrent)
                if files is not None:
                    disguised = await asyncio.to_thread(self._is_disguised, torrent)
            except OSError:
                log.exception("Completion gate: cannot read %s", torrent.title)
                files = None

            if not torrent.usenet and files is not None:
                await record_observation(
                    torrent.hash,
                    files,
                    stage="final",
                    torrent_id=torrent.id,
                    disguised=disguised,
                )
            if files is None:
                # The client has no list and the folder of the title has no
                # files. The import then finds nothing and reports that.
                log.warning(
                    "Completion gate: no file list for finished download %s — allowing",
                    torrent.title,
                )
                kept.append(torrent)
                continue

            if not disguised and self._has_acceptable_content(torrent, files):
                self._warn_suspicious_side_files(
                    "Completion gate", torrent.title, files
                )
                kept.append(torrent)
                continue

            log.warning(
                "Completion gate: removing %s — no meaningful video (%d files: %s)",
                torrent.title,
                len(files),
                self._format_file_preview(files),
            )
            inc_screening_rejection("completion_gate")
            await self._block_and_remove(torrent, reason="no_meaningful_video")

        return kept

    async def _block_and_remove(self, torrent: Torrent, *, reason: str) -> None:
        """Deny-list the hash, drop linked rows, then remove the torrent.

        The deny-list write is committed before the client removal.

        Runs from a fire-and-forget background task — uses
        :data:`SessionLocalBackground` instead of the request-scoped session
        so it keeps working after the caller's HTTP request finishes.
        """
        from miramedia.database import (
            SessionLocalBackground,
            release_session_before_external_io,
        )
        from miramedia.movies.repository import MovieRepository
        from miramedia.shows.repository import ShowRepository

        if SessionLocalBackground is None:
            log.error(
                "SessionLocalBackground unavailable — cannot deny-list %s",
                torrent.hash,
            )
            return

        async with SessionLocalBackground() as db:
            torrent_repo = TorrentRepository(db)
            show_repo = ShowRepository(db)
            movie_repo = MovieRepository(db)
            if torrent.deny_key:
                try:
                    await torrent_repo.add_blocked_hash(
                        torrent.deny_key, title=torrent.title, reason=reason
                    )
                    log.info(
                        "Added %s (%s) to deny-list (reason=%s)",
                        torrent.deny_key,
                        torrent.title,
                        reason,
                    )
                except Exception:
                    log.exception(
                        "Failed to add %s to torrent deny-list", torrent.deny_key
                    )
            try:
                await show_repo.remove_episode_files_by_torrent_id(torrent.id)
            except Exception:
                log.exception(
                    "Failed to remove linked episode_file rows for %s", torrent.id
                )
            try:
                await movie_repo.remove_movie_files_by_torrent_id(torrent.id)
            except Exception:
                log.exception(
                    "Failed to remove linked movie_file rows for %s", torrent.id
                )
            # Client removal is slow external I/O (native polls the disk for
            # up to 10 s; qBittorrent/Transmission are HTTP). Commit the
            # deny-list + unlink work first so it survives a hung removal and
            # the connection is not left idle-in-transaction.
            await release_session_before_external_io(db)
            try:
                await asyncio.to_thread(
                    self.download_manager.remove_torrent, torrent, True
                )
            except Exception:
                log.exception(
                    "Failed to remove torrent %s from client during eviction",
                    torrent.title,
                )
            try:
                await torrent_repo.delete_torrent(torrent_id=torrent.id)
            except Exception:
                log.exception(
                    "Failed to delete torrent row %s after deny-list eviction",
                    torrent.id,
                )
            try:
                await db.commit()
            except Exception:
                log.exception(
                    "Failed to commit deny-list eviction for %s", torrent.title
                )
        get_event_bus().publish(
            Event(type="torrent.deleted", data={"id": str(torrent.id)})
        )
        await self._announce_screened(torrent, reason=reason)

    async def _announce_screened(self, torrent: Torrent, *, reason: str) -> None:
        """Publish an operator-visible trace of an automatic screening removal."""
        get_event_bus().publish(
            Event(
                type="torrent.screened",
                data={
                    "id": str(torrent.id),
                    "title": torrent.title,
                    "hash": torrent.hash,
                    "reason": reason,
                },
            )
        )
        from miramedia.notifications.schemas import NotificationCategory
        from miramedia.notifications.service import notify_administrators

        await notify_administrators(
            "Download removed by screening",
            f"Removed {torrent.title!r}: no real video in payload "
            f"(reason={reason}). The release is now blocked. "
            "Review in System → Status → Blocked Releases.",
            category=NotificationCategory.library,
        )
