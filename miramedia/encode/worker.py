from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia import database
from miramedia.config import MiraMediaConfig
from miramedia.disk_answer import require_disk_answer
from miramedia.encode import repository
from miramedia.encode.commit import (
    finalize_published_file,
    raise_recovery_error,
    recover_interrupted_publish,
)
from miramedia.encode.manager import EncodeManager
from miramedia.encode.models import EncodeJob
from miramedia.encode.policy import in_schedule_window
from miramedia.encode.service import EncodeService, Kind, policy_snapshot
from miramedia.exceptions import DiskNotAnsweringError
from miramedia.media_inventory import MediaFileInventory
from miramedia.media_mutation_lock import media_mutation_lock
from miramedia.movies.models import MovieFile
from miramedia.owned_tasks import wait_owned
from miramedia.shows.models import EpisodeFile

log = logging.getLogger(__name__)


async def _claim_one() -> tuple[UUID, str, UUID, dict] | None:
    cfg = MiraMediaConfig().encode
    async with _background_sessionmaker()() as db:
        job = await repository.claim_next(db, policy_snapshot(cfg))
        if job is None:
            return None
        data = (job.id, job.kind, job.file_id, job.policy_snapshot)
        await db.commit()
        return data


async def run_encode_worker_loop(stop: asyncio.Event) -> None:
    """Run native encodes outside the task runtime's bounded lanes."""
    async with _background_sessionmaker()() as db:
        leftovers = await repository.reclaim_running_local(db)
        await db.rollback()
    cleaned = await _recover_leftovers(leftovers)
    async with _background_sessionmaker()() as db:
        await repository.requeue_reclaimed(db, cleaned)
        await repository.fail_unrecovered(
            db, [job[0] for job in leftovers if job[0] not in cleaned]
        )
        await db.commit()
    await _finish_committed_publish_manifests()
    tasks: set[asyncio.Task] = set()
    try:
        while not stop.is_set():
            cfg = MiraMediaConfig().encode
            manager = EncodeManager()
            backend = manager.active()
            if backend is None:
                await _sleep(stop, 5)
                continue
            async with _background_sessionmaker()() as db:
                state = await repository.ensure_queue_state(db)
                paused = state.paused
                await db.commit()
            if paused:
                await _sleep(stop, 1)
                continue
            if not in_schedule_window(
                datetime.now(UTC),
                cfg.window_start,
                cfg.window_end,
            ):
                await _sleep(stop, 15)
                continue
            if not await backend.is_available():
                # A job would fail, and a scan does not repeat a failed job.
                await _sleep(stop, 15)
                continue
            tasks = {task for task in tasks if not task.done()}
            while len(tasks) < cfg.max_concurrent:
                # The test above takes time. The backend must fit the settings that
                # the claim stores in the job.
                backend = manager.active() or backend
                claimed = await _claim_one()
                if claimed is None:
                    break
                job_id, _kind, _file_id, _snapshot = claimed
                from miramedia.encode.service import publish_encode_update

                publish_encode_update(job_id)
                async with _background_sessionmaker()() as db:
                    service = EncodeService(db, backend)
                # The short session is closed before this task can start ffmpeg.
                task = asyncio.create_task(service.run_job(job_id, backend))
                tasks.add(task)
            await _sleep(stop, 1)
    finally:
        if tasks:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


def _background_sessionmaker() -> async_sessionmaker[AsyncSession]:
    maker = database.SessionLocalBackground
    if maker is None:
        msg = "Background session factory is not initialized"
        raise RuntimeError(msg)
    return maker


def _is_safe_working_path(job_id: UUID, source: Path, working: Path | None) -> bool:
    cfg = MiraMediaConfig().misc
    roots = [
        Path(cfg.movie_directory),
        Path(cfg.show_directory),
        *(Path(item.path) for item in cfg.movie_libraries),
        *(Path(item.path) for item in cfg.show_libraries),
    ]
    if source.is_symlink() or (working is not None and working.is_symlink()):
        return False
    source_path = source.resolve(strict=False)
    if not any(source_path.is_relative_to(root.resolve()) for root in roots):
        return False
    if working is None:
        return True
    working_path = working.resolve(strict=False)
    return (
        source_path.parent == working_path.parent
        and working.name
        == f"{source.stem}.miramedia-encode-{job_id.hex[:8]}{working.suffix}"
        and working.suffix.lower()
        in {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".webm", ".ts", ".m2ts"}
    )


async def _logical_media_id(kind: str, file_id: UUID) -> UUID | None:
    async with _background_sessionmaker()() as db:
        model = MovieFile if kind == "movie" else EpisodeFile
        row = await db.get(model, file_id)
        if row is None:
            return None
        return row.movie_id if kind == "movie" else row.episode_id


async def _recover_publish(
    job_id: UUID, kind: str, file_id: UUID, source: Path, working: Path | None
) -> bool:
    """Undo an interrupted publish. False when the paths cannot be trusted."""
    media_id = await _logical_media_id(kind, file_id)
    if media_id is None:
        return False
    await require_disk_answer(source.parent)
    if not await asyncio.to_thread(_is_safe_working_path, job_id, source, working):
        return False
    async with media_mutation_lock(kind, media_id, wait=True) as acquired:
        if not acquired or await _logical_media_id(kind, file_id) != media_id:
            return False
        current_source = await EncodeService(None)._resolve_source(
            cast(Kind, kind), file_id
        )
        if current_source is None:
            return False
        source_paths = await asyncio.gather(
            asyncio.to_thread(current_source.resolve),
            asyncio.to_thread(source.resolve),
        )
        if source_paths[0] != source_paths[1]:
            return False
        recover_task = asyncio.create_task(
            asyncio.to_thread(recover_interrupted_publish, source=source, job_id=job_id)
        )
        await wait_owned(recover_task, label=f"The recovery of {source}")
        if working is not None:
            unlink_task = asyncio.create_task(
                asyncio.to_thread(working.unlink, missing_ok=True)
            )
            await wait_owned(unlink_task, label=f"The deletion of {working}")
    return True


async def _recover_leftovers(
    leftovers: list[tuple[UUID, str, UUID, str | None, str | None]],
) -> list[UUID]:
    """Return the jobs that can run again. The caller fails the other jobs."""
    cleaned: list[UUID] = []
    for job_id, kind, file_id, source_value, working_value in leftovers:
        if not source_value:
            if working_value is None:
                log.info(
                    "Requeueing encode job %s claimed before source resolution", job_id
                )
                cleaned.append(job_id)
            continue
        try:
            if await _recover_publish(
                job_id,
                kind,
                file_id,
                Path(source_value),
                Path(working_value) if working_value else None,
            ):
                cleaned.append(job_id)
        except Exception:
            log.exception("Could not safely recover encode job %s", job_id)
    return cleaned


async def _recover_failed_publish(job_id: UUID) -> None:
    """Try the recovery of a failed job again while its manifest is on the disk."""
    async with _background_sessionmaker()() as db:
        job = await repository.recoverable_failed_job(db, job_id)
        if job is None:
            return
        kind, file_id, source_value = job
    if not await _recover_publish(job_id, kind, file_id, Path(source_value), None):
        log.warning("Encode job %s still has an unrecovered publish", job_id)


async def _completed_publish_info(job_id: UUID) -> tuple[str, str, UUID, Path] | None:
    async with _background_sessionmaker()() as db:
        job = await db.get(EncodeJob, job_id)
        if job is None or job.status != "completed" or not job.source_path:
            return None
        dest = await db.scalar(
            select(MediaFileInventory.path).where(
                MediaFileInventory.file_id == job.file_id,
                MediaFileInventory.kind == "video",
                MediaFileInventory.language == "",
            )
        )
        if not dest:
            return None
        return job.source_path, job.kind, job.file_id, Path(dest)


_ENCODE_MANIFEST_GLOB = ".miramedia-encode-*.json"
_ENCODE_MANIFEST_BATCH_SIZE = 32


def _close_encode_manifest_iterator(iterator: object) -> None:
    close = getattr(iterator, "close", None)
    if close is not None:
        close()


def _collect_encode_manifest_batch(
    root: Path,
    iterator: Iterator[Path] | None,
) -> tuple[list[Path], Iterator[Path] | None]:
    """Return up to one batch of manifest paths from ``root.rglob``.

    Iterator advancement runs in the worker thread. Batch size bounds buffered
    matches, not time spent scanning empty subtrees.
    """
    if iterator is None:
        iterator = root.rglob(_ENCODE_MANIFEST_GLOB)
    batch: list[Path] = []
    while len(batch) < _ENCODE_MANIFEST_BATCH_SIZE:
        try:
            batch.append(next(iterator))
        except StopIteration:
            _close_encode_manifest_iterator(iterator)
            return batch, None
    return batch, iterator


async def _release_pending_encode_manifest_iterator(
    batch_task: asyncio.Task[tuple[list[Path], Iterator[Path] | None]],
) -> None:
    if batch_task.cancelled():
        return
    if batch_task.exception() is not None:
        return
    _, iterator = batch_task.result()
    if iterator is None:
        return
    close_task = asyncio.create_task(
        asyncio.to_thread(_close_encode_manifest_iterator, iterator)
    )
    await wait_owned(close_task)


async def _finish_committed_publish_manifests() -> None:
    cfg = MiraMediaConfig().misc
    root_paths = (
        cfg.movie_directory,
        cfg.show_directory,
        *(item.path for item in cfg.movie_libraries),
        *(item.path for item in cfg.show_libraries),
    )
    roots: set[Path] = set()
    for path in map(Path, dict.fromkeys(root_paths)):
        try:
            await require_disk_answer(path)
        except DiskNotAnsweringError:
            log.exception("Skipping the encode recovery in %s", path)
            continue
        roots.add(await asyncio.to_thread(path.resolve))
    for root in roots:
        iterator: Iterator[Path] | None = None
        while True:
            batch_task = asyncio.create_task(
                asyncio.to_thread(_collect_encode_manifest_batch, root, iterator)
            )
            try:
                batch, iterator = await wait_owned(batch_task)
            except asyncio.CancelledError:
                await _release_pending_encode_manifest_iterator(batch_task)
                raise
            if not batch and iterator is None:
                break
            for manifest in batch:
                try:
                    if await asyncio.to_thread(manifest.is_symlink):
                        raise_recovery_error("Encode manifest is a symlink")
                    job_id = UUID(
                        manifest.name.removeprefix(".miramedia-encode-").removesuffix(
                            ".json"
                        )
                    )
                    info = await _completed_publish_info(job_id)
                    if info is None:
                        await _recover_failed_publish(job_id)
                        continue
                    source_value, kind, file_id, dest = info
                    source = Path(source_value)
                    (
                        manifest_parent,
                        source_parent,
                        resolved_source,
                    ) = await asyncio.gather(
                        asyncio.to_thread(manifest.parent.resolve),
                        asyncio.to_thread(source.parent.resolve),
                        asyncio.to_thread(source.resolve),
                    )
                    if (
                        manifest_parent != source_parent
                        or not await asyncio.to_thread(
                            _is_safe_working_path, job_id, source, None
                        )
                        or not any(
                            resolved_source.is_relative_to(item) for item in roots
                        )
                    ):
                        raise_recovery_error(
                            "Encode manifest source is outside configured library"
                        )
                    media_id = await _logical_media_id(kind, file_id)
                    if media_id is None:
                        raise_recovery_error(
                            "Encode manifest media row no longer exists"
                        )
                    async with media_mutation_lock(
                        kind, media_id, wait=True
                    ) as acquired:
                        if not acquired:
                            continue
                        current_media_id = await _logical_media_id(kind, file_id)
                        if current_media_id != media_id:
                            continue
                        current = await _completed_publish_info(job_id)
                        if (
                            current is None
                            or current[0] != source_value
                            or current[3] != dest
                        ):
                            raise_recovery_error(
                                "Committed encode changed during manifest recovery"
                            )
                        finalize_task = asyncio.create_task(
                            asyncio.to_thread(
                                finalize_published_file,
                                source=source,
                                job_id=job_id,
                                expected_dest=dest,
                            )
                        )
                        await wait_owned(
                            finalize_task, label=f"The replacement of {source}"
                        )
                except Exception:
                    # One bad or busy manifest must not stop the encode worker.
                    log.exception(
                        "Could not safely reconcile encode manifest %s", manifest
                    )
            if iterator is None:
                break
