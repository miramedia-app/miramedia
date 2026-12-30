"""Self-contained scheduler maintenance tasks (logs, cache, job records)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from pathlib import Path

from miramedia.config import MiraMediaConfig

log = logging.getLogger(__name__)

POSTER_VARIANT_WIDTHS = (200, 300, 400, 600, 800)
_POSTER_VARIANT_MAX_BYTES = 512 * 1024 * 1024
HISTORY_RETENTION = timedelta(days=180)


async def reclaim_stale_queued_imports() -> None:
    """Recover scan rows wedged in "queued" because their worker died.

    Two tiers: unstarted rows (dispatched but never began copying) after
    ``STALE_QUEUED_IMPORT_GRACE``; started rows (process died mid-copy) after
    ``STALLED_WORKER_GRACE``. Startup also runs both passes."""
    from miramedia.database import SessionLocalBackground
    from miramedia.imports.repository import (
        STALE_QUEUED_IMPORT_GRACE,
        STALLED_WORKER_GRACE,
        ImportsRepository,
    )

    async with SessionLocalBackground() as db:
        repo = ImportsRepository(db)
        reclaimed = await repo.reclaim_stale_queued_imports(
            older_than=STALE_QUEUED_IMPORT_GRACE
        )
        stalled = await repo.reclaim_stalled_worker_imports(
            older_than=STALLED_WORKER_GRACE
        )
    if reclaimed:
        log.warning("Reclaimed %d stale queued import(s)", reclaimed)
    if stalled:
        log.warning("Reclaimed %d stalled import worker row(s)", stalled)


async def cleanup_old_logs() -> None:
    from miramedia.database import SessionLocalBackground
    from miramedia.logs.repository import LogRepository

    retention_days = MiraMediaConfig().misc.log_retention_days
    if retention_days <= 0:
        return
    log.info("Cleaning up activity logs older than %s days", retention_days)
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)

    async with SessionLocalBackground() as db:
        deleted = await LogRepository(db).delete_older_than(cutoff)
        await db.commit()
    log.info("Deleted %d old activity log entries", deleted)


def poster_source_for_variant(image_dir: Path, variant_path: Path) -> Path | None:
    stem = variant_path.stem
    suffix = variant_path.suffix
    for width in POSTER_VARIANT_WIDTHS:
        width_suffix = f"-{width}"
        if stem.endswith(width_suffix):
            source_stem = stem[: -len(width_suffix)]
            return image_dir / f"{source_stem}{suffix}"
    return None


def variant_access_time(path: Path) -> float:
    stat = path.stat()
    return stat.st_atime if stat.st_atime > 0 else stat.st_mtime


def evict_poster_variants(
    image_dir: Path,
    variant_dir: Path,
    *,
    max_total_bytes: int = _POSTER_VARIANT_MAX_BYTES,
) -> list[Path]:
    """Delete orphaned poster variants and enforce a total size cap."""
    if not variant_dir.is_dir():
        return []

    deleted: list[Path] = []
    remaining: list[tuple[Path, int]] = []

    for variant_path in variant_dir.iterdir():
        if not variant_path.is_file():
            continue
        source = poster_source_for_variant(image_dir, variant_path)
        if source is None or not source.is_file():
            try:
                variant_path.unlink()
                deleted.append(variant_path)
            except OSError:
                log.debug(
                    "failed to delete orphaned poster variant %s",
                    variant_path,
                    exc_info=True,
                )
            continue
        remaining.append((variant_path, variant_path.stat().st_size))

    total = sum(size for _, size in remaining)
    if total <= max_total_bytes:
        return deleted

    remaining.sort(key=lambda item: variant_access_time(item[0]))
    for variant_path, size in remaining:
        if total <= max_total_bytes:
            break
        try:
            variant_path.unlink()
            deleted.append(variant_path)
            total -= size
        except OSError:
            log.debug(
                "failed to delete poster variant %s during eviction",
                variant_path,
                exc_info=True,
            )

    return deleted


async def cleanup_poster_variants() -> None:
    image_dir = MiraMediaConfig().misc.image_directory
    variant_dir = image_dir / ".variants"
    log.info("Cleaning up poster variant cache in %s", variant_dir)
    deleted = await asyncio.to_thread(evict_poster_variants, image_dir, variant_dir)
    log.info("Deleted %d poster variant file(s)", len(deleted))


async def cleanup_hls_cache() -> None:
    from miramedia.streams.transcode import sweep_hls_cache

    cfg = MiraMediaConfig().streams
    max_bytes = int(cfg.hls_cache_max_gb * 1024 * 1024 * 1024)
    max_age_s = cfg.hls_cache_max_age_days * 86400
    if max_bytes <= 0 or max_age_s <= 0:
        return
    log.info(
        "Sweeping HLS cache (max %.1f GB, max age %d days)",
        cfg.hls_cache_max_gb,
        cfg.hls_cache_max_age_days,
    )
    summary = await asyncio.to_thread(sweep_hls_cache, max_bytes, max_age_s)
    log.info(
        "HLS cache sweep deleted %d dir(s), freed %d bytes (%d bytes remaining)",
        summary["deleted_dirs"],
        summary["freed_bytes"],
        summary["remaining_bytes"],
    )


EMPTY_TORRENT_DIR_MIN_AGE = timedelta(hours=24)


def _prune_empty_torrent_dirs_sync(protected: Collection[Path] = ()) -> int:
    from miramedia.torrents.paths import prune_empty_dirs_under_roots

    return prune_empty_dirs_under_roots(
        min_age_seconds=EMPTY_TORRENT_DIR_MIN_AGE.total_seconds(),
        protected=protected,
    )


async def prune_empty_torrent_dirs() -> None:
    """Reap fileless leftover directories under the torrent roots.

    A deleted download, or libtorrent's asynchronous ``move_storage``, leaves
    the old save directory behind. Those empty leftovers accumulate and — worse
    — a re-download of the same title can resolve onto one of them and fail the
    import with "source files missing".
    """
    from miramedia.background_services import bg_torrent_service
    from miramedia.torrents.paths import exact_save_dirs_for_title

    try:
        async with bg_torrent_service() as svc:
            await svc.remove_unlinked_torrents()
            torrents = await svc.torrent_repository.get_all_torrents()
    except Exception:
        # Without the torrent list we cannot tell a leftover from a live
        # torrent's dir. Skipping a day is harmless; guessing is not.
        log.exception("Empty-dir sweep skipped: could not load torrents")
        return
    protected = {p for t in torrents for p in exact_save_dirs_for_title(t.title)}
    removed = await asyncio.to_thread(_prune_empty_torrent_dirs_sync, protected)
    if removed:
        log.info("Pruned %d empty torrent director(ies)", removed)


async def purge_orphan_media_inventory() -> None:
    """Delete known file paths of episodes and movies that were deleted."""
    from miramedia.database import SessionLocalBackground
    from miramedia.media_inventory import delete_orphan_inventory

    async with SessionLocalBackground() as db:
        deleted = await delete_orphan_inventory(db)
        await db.commit()
    if deleted:
        log.info("Deleted %d media inventory row(s) without a file row", deleted)


async def purge_history() -> None:
    """Delete old encode jobs and Seerr actions that no code reads again.

    Completed encode jobs stay, because the saved space is their sum. Download
    history stays, because the Imports page shows it. Prune deletes its old runs.
    """
    from sqlalchemy import delete, exists
    from sqlalchemy.orm import aliased

    from miramedia.database import SessionLocalBackground
    from miramedia.encode.models import EncodeJob
    from miramedia.requests.models import MediaRequest, SeerrRequestAction
    from miramedia.viewing_sync.models import ViewingSyncRun

    cutoff = datetime.now(UTC) - HISTORY_RETENTION
    newer = aliased(EncodeJob)
    async with SessionLocalBackground() as db:
        await db.execute(
            delete(EncodeJob).where(
                EncodeJob.finished_at < cutoff,
                EncodeJob.status.in_(("failed", "cancelled")),
                # The last job of a file stops a new try.
                exists().where(
                    newer.file_id == EncodeJob.file_id,
                    newer.created_at > EncodeJob.created_at,
                ),
            )
        )
        await db.execute(
            delete(ViewingSyncRun).where(ViewingSyncRun.started_at < cutoff)
        )
        await db.execute(
            delete(SeerrRequestAction).where(
                SeerrRequestAction.acked_at < cutoff,
                ~exists().where(MediaRequest.id == SeerrRequestAction.local_request_id),
            )
        )
        await db.commit()


async def empty_recycle_bins() -> None:
    """Delete the recycled titles whose time ended, also when prune is off."""
    from miramedia.prune import recycle
    from miramedia.prune.service import library_roots

    deleted = await asyncio.to_thread(recycle.delete_expired, library_roots())
    if deleted:
        log.info("Deleted %d title(s) from the recycle bin", deleted)


async def purge_old_indexer_query_results() -> None:
    """Retain exact source records until delivery and any review are resolved."""
    from sqlalchemy import delete, exists

    from miramedia.database import SessionLocalBackground
    from miramedia.indexers.models import IndexerQueryResult
    from miramedia.torrents.recovery import ACTIVE_STATES
    from miramedia.torrents.recovery_models import AcquisitionAttempt

    retention_days = MiraMediaConfig().misc.indexer_query_result_retention_days
    if retention_days <= 0:
        return
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    log.info("Purging indexer_query_result rows older than %d days", retention_days)
    async with SessionLocalBackground() as db:
        result = await db.execute(
            delete(IndexerQueryResult).where(
                IndexerQueryResult.created_at < cutoff,
                ~exists().where(
                    AcquisitionAttempt.result_id == IndexerQueryResult.id,
                    AcquisitionAttempt.state.in_(ACTIVE_STATES),
                ),
            )
        )
        await db.commit()
        deleted = result.rowcount or 0
    log.info("Purged %d indexer query result rows", deleted)


async def cleanup_old_notifications() -> None:
    """Delete read in-app notifications older than ``notifications.native.retention_days``."""
    from miramedia.database import SessionLocalBackground
    from miramedia.notifications.repository import NotificationRepository

    cfg = MiraMediaConfig().notifications.native
    if not cfg.enabled:
        return
    retention_days = cfg.retention_days
    if retention_days <= 0:
        return
    log.info("Cleaning up read notifications older than %s days", retention_days)
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)

    async with SessionLocalBackground() as db:
        deleted = await NotificationRepository(db).delete_read_older_than(cutoff)
        await db.commit()
    log.info("Deleted %d old read notifications", deleted)


async def cleanup_expired_manual_parse_tokens() -> None:
    from miramedia.database import SessionLocalBackground
    from miramedia.torrents.repository import TorrentRepository

    async with SessionLocalBackground() as db:
        deleted = await TorrentRepository(db).delete_expired_manual_parse_tokens(
            ttl_minutes=30
        )
        await db.commit()
    if deleted:
        log.info("Deleted %d expired manual parse tokens", deleted)


async def save_native_resume_data() -> None:
    """Periodically snapshot libtorrent resume data to disk.

    The native client only persists resume data at graceful shutdown. An
    ungraceful kill (OOM, ``docker kill``, host crash) would otherwise lose
    all in-flight torrents — on restart they're never re-added to the session
    and every pause/resume/remove logs "Torrent not found". Checkpointing on a
    cron lets the next start recover torrents added since the last clean stop.
    """
    cfg = MiraMediaConfig().torrents.native
    if not cfg.enabled:
        return
    from miramedia.torrents.backends.native import NativeDownloadClient

    # Only the process that runs the client can save its data.
    client = NativeDownloadClient.running()
    if client is None:
        return
    # save_resume_data() is a blocking libtorrent call (it pumps the alert
    # queue with sleeps) — run it off the event loop.
    await asyncio.to_thread(client.save_resume_data)


async def purge_old_task_runs() -> None:
    """Delete finished background-task rows older than the retention period."""
    from miramedia.task_runtime import purge_finished_task_runs

    deleted = await purge_finished_task_runs()
    if deleted:
        log.info("Purged %d finished task runs", deleted)


async def maintain_acquisitions() -> None:
    """Reuse the scheduler leader's ten-minute maintenance run. Each page is bounded."""
    from miramedia.database import background_session
    from miramedia.indexers import catalog, catalog_reprocess, health
    from miramedia.torrents.recovery import reconcile_pending

    async with background_session() as db:
        await reconcile_pending(db)
    async with background_session() as db:
        await health.cleanup_health(db)
        await catalog.cleanup_catalog(db)
    if catalog.enabled():
        async with background_session() as db:
            await catalog_reprocess.reprocess_batch(db)
