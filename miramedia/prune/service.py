from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia import database
from miramedia.config import MiraMediaConfig
from miramedia.database import release_session_before_external_io
from miramedia.disk_answer import require_disk_answer
from miramedia.disk_scan_cache import invalidate_disk_scan_cache
from miramedia.exceptions import ConflictError, NotFoundError
from miramedia.media_mutation_lock import media_mutation_lock, mutate_media_files
from miramedia.media_paths import library_roots_for_media_type
from miramedia.movies.models import Movie
from miramedia.owned_tasks import wait_owned
from miramedia.prune import recycle
from miramedia.prune.backends.abstract import AbstractPruneBackend
from miramedia.prune.eligibility import PruneCandidate, PrunePlan, plan_prune
from miramedia.prune.manager import iter_backends
from miramedia.prune.models import PruneRun
from miramedia.prune.repository import PruneRepository
from miramedia.prune.schemas import PruneResult
from miramedia.scheduler_tasks.locks import run_unless_locked
from miramedia.shows.models import Episode
from miramedia.storage.schemas import StorageVolume
from miramedia.storage.volumes import probe_volume
from miramedia.torrents.schemas import MediaType

log = logging.getLogger(__name__)


def _log_owned_backend_failure(
    task: asyncio.Task[object], candidate: PruneCandidate
) -> None:
    if not task.done() or task.cancelled():
        return
    error = task.exception()
    if error is not None:
        log.error(
            "Prune backend failed for %s %s after cancellation was requested",
            candidate.kind,
            candidate.media_id,
            exc_info=error,
        )


_FREE_SPACE_TOLERANCE_BYTES = 256 * 1024**2
_RUN_RETENTION = timedelta(days=180)
_CANCELLED_MARKER = "cancelled"
_CRASHED_MARKER = "MiraMedia stopped before the run was complete"


@dataclass
class _RunOutcome:
    plan: PrunePlan = field(default_factory=lambda: PrunePlan((), ()))
    # Result and message of each title that the run reached.
    results: dict[UUID, tuple[PruneResult, str | None]] = field(default_factory=dict)
    deleted: int = 0
    freed: int = 0
    errors: list[str] = field(default_factory=list)


def _succeeded(task: asyncio.Task[None]) -> bool:
    return task.done() and not task.cancelled() and task.exception() is None


async def _apply_title(
    backends: list[AbstractPruneBackend],
    candidate: PruneCandidate,
    outcome: _RunOutcome,
) -> None:
    tasks: list[asyncio.Task[None]] = []
    try:
        for backend in backends:
            apply_task = asyncio.create_task(backend.apply(candidate))
            tasks.append(apply_task)
            try:
                await wait_owned(apply_task, label=f"The deletion of {candidate.title}")
            except asyncio.CancelledError:
                _log_owned_backend_failure(apply_task, candidate)
                raise
    finally:
        # Also on cancellation: a title whose backends all settled successfully
        # is a known deletion and must reach the run history.
        if len(tasks) == len(backends) and all(map(_succeeded, tasks)):
            outcome.deleted += 1
            outcome.freed += candidate.reclaimable_bytes
            outcome.results[candidate.media_id] = ("deleted", None)


async def _record_run(run_id: UUID, outcome: _RunOutcome) -> None:
    plan = outcome.plan
    async with _sessionmaker()() as db:
        db_row = await db.get(PruneRun, run_id)
        if db_row:
            db_row.eligible_count = len(plan.eligible)
            db_row.selected_count = len(plan.selected)
            db_row.deleted_count = outcome.deleted
            db_row.freed_bytes = outcome.freed
            db_row.items = [
                {
                    "kind": c.kind,
                    "media_id": str(c.media_id),
                    "title": c.title,
                    "size_bytes": c.size_bytes,
                    "reason": plan.reasons.get(c.media_id, "eligible"),
                    "result": result,
                    "message": message,
                }
                for c in plan.selected
                for result, message in [
                    outcome.results.get(
                        c.media_id,
                        ("selected" if db_row.dry_run else "not_started", None),
                    )
                ]
            ]
            db_row.error = "; ".join(outcome.errors) or None
            db_row.finished_at = datetime.now(UTC)
            await db.commit()


async def _record_owned(run_id: UUID, outcome: _RunOutcome) -> None:
    record_task = asyncio.create_task(_record_run(run_id, outcome))
    try:
        await wait_owned(record_task)
    except asyncio.CancelledError:
        if not record_task.cancelled() and record_task.exception() is not None:
            log.exception(
                "Could not record prune run %s",
                run_id,
                exc_info=record_task.exception(),
            )
        raise


async def _finish_run(
    run_id: UUID, outcome: _RunOutcome, cancelled: asyncio.CancelledError | None
) -> None:
    """Persist the run outcome, then propagate any cancellation of the run."""
    try:
        # A cancel that first arrives during this write adds no marker: all run
        # work has settled, so the recorded outcome stays truthful.
        await _record_owned(run_id, outcome)
    except Exception as exc:
        if cancelled is not None:
            log.exception("Could not record cancelled prune run %s", run_id)
            raise cancelled from exc
        log.exception("Could not record prune run %s", run_id)
        outcome.errors.append(f"history write failed: {type(exc).__name__}")
        try:
            await _record_owned(run_id, outcome)
        except Exception:
            log.exception("Could not record prune run %s with failure marker", run_id)
            raise exc from exc.__cause__
    if cancelled is not None:
        raise cancelled


def _sessionmaker() -> async_sessionmaker[AsyncSession]:
    factory = database.SessionLocalBackground
    if factory is None:
        msg = "Background database session is not initialized"
        raise RuntimeError(msg)
    return factory


def _reports_same_space(left: StorageVolume, right: StorageVolume) -> bool:
    """Subvolumes of one disk differ in st_dev but report one total and free space.

    A write between two probes changes the free space a little.
    """
    if left.total_bytes is None or left.total_bytes != right.total_bytes:
        return False
    if left.free_bytes is None or right.free_bytes is None:
        return False
    return abs(left.free_bytes - right.free_bytes) <= _FREE_SPACE_TOLERANCE_BYTES


def library_roots() -> list[Path]:
    roots = [
        *library_roots_for_media_type(MediaType.movie),
        *library_roots_for_media_type(MediaType.show),
    ]
    return list(dict.fromkeys(roots))


class PruneService:
    def __init__(self, config: MiraMediaConfig | None = None) -> None:
        self.config = config or MiraMediaConfig()

    async def preview(self) -> tuple[PrunePlan, list[PruneCandidate], dict[str, int]]:
        cfg = self.config.prune
        async with _sessionmaker()() as db:
            candidates = await PruneRepository(db).load_candidates(
                include_movies=cfg.include_movies, include_episodes=cfg.include_episodes
            )
        for path in sorted({candidate.volume_path for candidate in candidates}):
            await require_disk_answer(Path(path))
        volumes = await asyncio.to_thread(self._probe_volumes, candidates)
        disks = await asyncio.to_thread(self._disk_by_volume, volumes)
        free = {
            path: volume.free_bytes
            for path, volume in volumes.items()
            if volume.free_bytes is not None
        }
        plan = plan_prune(candidates, cfg, datetime.now(UTC), free, disks)
        return plan, candidates, free

    @staticmethod
    def _probe_volumes(candidates: list[PruneCandidate]) -> dict[str, StorageVolume]:
        libraries = {c.volume_path: c.library for c in candidates}
        return {path: probe_volume(name, path) for path, name in libraries.items()}

    @staticmethod
    def _disk_by_volume(volumes: dict[str, StorageVolume]) -> dict[str, str]:
        """Map each library folder to the first folder on the same disk."""
        first_with: dict[int, str] = {}
        result: dict[str, str] = {}
        for path, volume in sorted(volumes.items()):
            try:
                device = Path(path).stat().st_dev
            except OSError:
                continue
            disk = first_with.get(device) or next(
                (
                    result[other]
                    for other in result
                    if _reports_same_space(volumes[other], volume)
                ),
                path,
            )
            first_with.setdefault(device, disk)
            result[path] = disk
        return result

    async def run_once(self, *, trigger: Literal["scheduled", "manual"]) -> None:
        cfg = self.config
        if not cfg.prune.enabled:
            return

        async def run() -> None:
            apply_mode = cfg.prune.apply
            async with _sessionmaker()() as db:
                # One run at a time, so a run without an end stopped in a crash.
                await db.execute(
                    update(PruneRun)
                    .where(PruneRun.finished_at.is_(None))
                    .values(finished_at=datetime.now(UTC), error=_CRASHED_MARKER)
                )
                await db.execute(
                    delete(PruneRun).where(
                        PruneRun.finished_at < datetime.now(UTC) - _RUN_RETENTION
                    )
                )
                row = PruneRun(
                    started_at=datetime.now(UTC),
                    dry_run=not apply_mode,
                    trigger=trigger,
                )
                db.add(row)
                await db.commit()
                await db.refresh(row)
                run_id = row.id
            outcome = _RunOutcome()
            cancelled: asyncio.CancelledError | None = None
            completed = False
            try:
                if apply_mode and cfg.prune.space_enabled:
                    for root in library_roots():
                        await require_disk_answer(root)
                    await asyncio.to_thread(self._free_recycled_space)
                outcome.plan, _candidates, _free = await self.preview()
                if apply_mode:
                    await self._apply_selected(outcome)
                completed = True
            except asyncio.CancelledError as exc:
                cancelled = exc
                outcome.errors.append(_CANCELLED_MARKER)
            except Exception as exc:
                log.exception("Prune run failed")
                outcome.errors.append(str(exc))
            await _finish_run(run_id, outcome, cancelled)
            if not completed:
                return
            plan = outcome.plan
            log.info(
                "Prune run completed: eligible=%d selected=%d deleted=%d freed=%d",
                len(plan.eligible),
                len(plan.selected),
                outcome.deleted,
                outcome.freed,
            )
            try:
                await self._notify(apply_mode, outcome)
            except Exception:
                log.exception("Prune notification failed")

        await run_unless_locked(
            "prune", run, skip_message="Prune already running; skipping overlap"
        )

    def _free_recycled_space(self) -> None:
        """Empty the recycle bin first when a disk is below the minimum."""
        policy = self.config.prune
        for root in library_roots():
            free = probe_volume(str(root), str(root)).free_bytes
            if free is None or free >= policy.min_free_gb * 1024**3:
                continue
            wanted = int(policy.target_free_gb * 1024**3) - free
            freed = recycle.free_space(root, wanted)
            if freed:
                log.info("Deleted %d recycled bytes in %s for free space", freed, root)

    @staticmethod
    async def list_recycled() -> list[tuple[recycle.RecycleEntry, int]]:
        def read() -> list[tuple[recycle.RecycleEntry, int]]:
            return [
                item for root in library_roots() for item in recycle.list_entries(root)
            ]

        entries = await asyncio.to_thread(read)
        return sorted(entries, key=lambda item: item[0].deleted_at, reverse=True)

    @staticmethod
    async def _find_recycled(entry_id: UUID) -> tuple[Path, recycle.RecycleEntry]:
        def find() -> tuple[Path, recycle.RecycleEntry]:
            for root in library_roots():
                for entry, _size in recycle.list_entries(root):
                    if entry.id == entry_id:
                        return root, entry
            msg = "The title is not in the recycle bin"
            raise NotFoundError(msg)

        return await asyncio.to_thread(find)

    async def delete_recycled(self, entry_id: UUID) -> None:
        root, entry = await self._find_recycled(entry_id)
        await asyncio.to_thread(recycle.delete_entry, root, entry.id)

    async def restore_recycled(self, db: AsyncSession, entry_id: UUID) -> None:
        """Put the files and their rows back and end the skipped state."""
        _root, found = await self._find_recycled(entry_id)

        async def restore() -> None:
            # A purge or another restore can have removed the entry while we waited.
            root, entry = await self._find_recycled(entry_id)
            title = await db.get(
                Movie if entry.kind == "movie" else Episode, entry.media_id
            )
            if title is None:
                msg = "The title is not in the library now. Add it, then try again."
                raise ConflictError(msg)
            file_rows = await PruneRepository(db).restore_file_rows(entry)
            await release_session_before_external_io(db)
            try:
                folder = await asyncio.to_thread(recycle.restore_files, root, entry)
            except (OSError, recycle.RecycleBinError) as exc:
                raise ConflictError(str(exc)) from exc
            log.info("Restored %s to %s", entry.title, folder)
            db.add_all(file_rows)
            await db.flush()
            if not entry.replaced:
                await PruneRepository(db).set_skipped(entry, skipped=False)

        await mutate_media_files(db, found.kind, [found.media_id], restore)
        await self.delete_recycled(entry_id)

    async def _apply_selected(self, outcome: _RunOutcome) -> None:
        cfg = self.config
        backends = iter_backends(cfg)
        for candidate in outcome.plan.selected:
            if not cfg.prune.enabled or not cfg.prune.apply:
                break
            try:
                async with media_mutation_lock(
                    candidate.kind, candidate.media_id
                ) as acquired:
                    if not acquired:
                        outcome.results[candidate.media_id] = (
                            "skipped",
                            "another operation used the title",
                        )
                        continue
                    await _apply_title(backends, candidate, outcome)
                    invalidate_disk_scan_cache()
            except Exception as exc:
                log.exception(
                    "Prune failed for %s %s", candidate.kind, candidate.media_id
                )
                reason = str(exc) or type(exc).__name__
                outcome.results[candidate.media_id] = ("failed", reason)
                outcome.errors.append(
                    f"{candidate.kind} {candidate.media_id} failed: {reason}"
                )

    async def _notify(self, apply_mode: bool, outcome: _RunOutcome) -> None:
        plan = outcome.plan
        if not self.config.prune.notify or not plan.selected:
            return
        from miramedia.background_services import bg_movie_service

        async with bg_movie_service() as movie_service:
            if movie_service.notification_service:
                from miramedia.database import release_session_before_external_io

                await release_session_before_external_io(
                    movie_service.movie_repository.db
                )
                what = "deleted" if apply_mode else "would delete"
                count = outcome.deleted if apply_mode else len(plan.selected)
                freed = (
                    outcome.freed
                    if apply_mode
                    else sum(c.reclaimable_bytes for c in plan.selected)
                )
                await movie_service.notification_service.send_notification_to_all_providers(
                    title="Library prune",
                    message=f"Prune {what} {count} title(s), freeing {freed} bytes.",
                )
