from __future__ import annotations

import asyncio
import errno
import logging
import os
import shutil
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia import database
from miramedia.config import MiraMediaConfig
from miramedia.encode import repository
from miramedia.encode.backends.abstract_encode_backend import (
    AbstractEncodeBackend,
    EncodeHandle,
    EncodeWork,
)
from miramedia.encode.commit import (
    UncertainPublicationCommitError,
    commit_encoded_file,
    finalize_published_file,
)
from miramedia.encode.config import EncodeConfig
from miramedia.encode.manager import EncodeManager
from miramedia.encode.models import EncodeJob
from miramedia.encode.policy import file_matches_policy, in_schedule_window
from miramedia.encode.schemas import EncodeFailure, EncodeRunningJob, EncodeStatus
from miramedia.imports.files import files_matching_stem
from miramedia.media_inventory import find_inventory_path
from miramedia.media_mutation_lock import media_mutation_lock
from miramedia.movies.models import Movie, MovieFile
from miramedia.naming import (
    default_movie_folder_name,
    default_season_folder_name,
    default_show_folder_name,
    episode_file_stem_candidates,
    movie_file_stem_candidates,
    movie_folder_name,
    old_movie_folder_name,
    old_show_folder_name,
    season_folder_name,
    show_folder_name,
)
from miramedia.owned_tasks import wait_owned
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.torrents.mediainfo import MediaFileInfo, analyze_async
from miramedia.torrents.quality_naming import NameParts

log = logging.getLogger(__name__)
Kind = Literal["movie", "episode"]

LOCK_RETRY_PAUSE_SECONDS = 30.0


class EncodeCancelledError(Exception):
    """An operator requested cancellation of this encode."""


@dataclass(frozen=True)
class _EncodeWorkOwnership:
    path: Path
    st_dev: int
    st_ino: int


def _encode_work_open_flags() -> int:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    return flags


def _encode_work_read_flags() -> int:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    return flags


def _fstat_matches_ownership(fd: int, ownership: _EncodeWorkOwnership) -> bool:
    stat = os.fstat(fd)
    return (stat.st_dev, stat.st_ino) == (ownership.st_dev, ownership.st_ino)


def _reserve_encode_work_sync(working: Path) -> _EncodeWorkOwnership:
    try:
        fd = os.open(working, _encode_work_open_flags(), 0o644)
    except FileExistsError as exc:
        msg = "Encode working file already exists"
        raise FileExistsError(msg) from exc
    except OSError as exc:
        if exc.errno in {errno.EEXIST, errno.EISDIR}:
            msg = "Encode working file already exists"
            raise FileExistsError(msg) from exc
        raise
    try:
        stat = os.fstat(fd)
        return _EncodeWorkOwnership(working, stat.st_dev, stat.st_ino)
    finally:
        os.close(fd)


async def _reserve_encode_work(working: Path) -> _EncodeWorkOwnership:
    return await asyncio.to_thread(_reserve_encode_work_sync, working)


def _unlink_encode_work_if_owned(ownership: _EncodeWorkOwnership) -> None:
    path = os.fspath(ownership.path)
    try:
        fd = os.open(path, _encode_work_read_flags())
    except OSError:
        return
    try:
        stat = os.fstat(fd)
        if (stat.st_dev, stat.st_ino) != (ownership.st_dev, ownership.st_ino):
            log.error(
                "Encode work file identity changed at %s; leaving it on disk",
                ownership.path,
            )
            return
        before_nlink = stat.st_nlink
        try:
            os.unlink(path)  # noqa: PTH108
        except OSError:
            log.exception("Could not remove owned encode work file %s", ownership.path)
            return
        after = os.fstat(fd)
        if after.st_nlink >= before_nlink:
            log.error(
                "Encode work unlink at %s removed a different name than the receipt",
                ownership.path,
            )
    finally:
        os.close(fd)


def _require_encode_work_ownership(ownership: _EncodeWorkOwnership) -> None:
    path = os.fspath(ownership.path)
    try:
        fd = os.open(path, _encode_work_read_flags())
    except OSError as exc:
        msg = "Encode work file is not available for publication"
        raise RuntimeError(msg) from exc
    try:
        if not _fstat_matches_ownership(fd, ownership):
            msg = "Encode work file identity changed before publication"
            raise RuntimeError(msg)
    finally:
        os.close(fd)


async def _cleanup_encode_work(ownership: _EncodeWorkOwnership | None) -> None:
    if ownership is None:
        return
    await asyncio.to_thread(_unlink_encode_work_if_owned, ownership)


async def _recover_owned_task[T](task: asyncio.Task[T] | None) -> T | None:
    if task is None:
        return None
    if task.done():
        if task.cancelled():
            return None
        error = task.exception()
        if error is not None:
            return None
        return task.result()
    try:
        return await wait_owned(task)
    except asyncio.CancelledError:
        if task.done() and not task.cancelled():
            error = task.exception()
            if error is None:
                return task.result()
        return None


def _is_real_probe(info: MediaFileInfo) -> bool:
    """Facts from a file name cannot show HDR or prove that a file is readable."""
    return info.source == "mediainfo"


def policy_snapshot(cfg: EncodeConfig) -> dict:
    return {
        **cfg.model_dump(exclude={"native"}),
        "crf": cfg.native.crf,
        "preset": cfg.native.preset,
    }


# These settings control when a job runs, not what the encode makes.
_TIMING_KEYS = frozenset(
    {"max_concurrent", "window_start", "window_end", "scan_interval_hours"}
)


def _same_encode_rules(first: dict, second: dict) -> bool:
    def rules(snapshot: dict) -> dict:
        return {k: v for k, v in snapshot.items() if k not in _TIMING_KEYS}

    return rules(first) == rules(second)


def _library_root(library_name: str, *, movie: bool) -> Path:
    cfg = MiraMediaConfig().misc
    libraries = cfg.movie_libraries if movie else cfg.show_libraries
    for library in libraries:
        if library.name == library_name:
            return Path(library.path)
    return Path(cfg.movie_directory if movie else cfg.show_directory)


class EncodeService:
    def __init__(
        self, db: AsyncSession | None, backend: AbstractEncodeBackend | None = None
    ) -> None:
        self.db = db
        self.backend = backend
        self.config = MiraMediaConfig().encode

    def _require_db(self) -> AsyncSession:
        if self.db is None:
            msg = "This operation requires a database session"
            raise RuntimeError(msg)
        return self.db

    async def commit(self) -> None:
        await self._require_db().commit()

    async def enqueue(
        self, kind: Kind, file_id: UUID, snapshot: dict | None = None
    ) -> EncodeJob | None:
        db = self._require_db()
        return await repository.enqueue(
            db, kind, file_id, snapshot or policy_snapshot(self.config)
        )

    async def get_job(self, job_id: UUID) -> EncodeJob | None:
        return await self._require_db().get(EncodeJob, job_id)

    async def list_jobs(
        self,
        *,
        status: str | None,
        offset: int,
        limit: int,
        statuses: tuple[str, ...] | None = None,
    ) -> tuple[list[EncodeJob], int]:
        db = self._require_db()
        return await repository.list_jobs(
            db,
            status=status,
            offset=offset,
            limit=limit,
            statuses=statuses,
        )

    async def job_titles(self, jobs: list[EncodeJob]) -> dict[tuple[str, UUID], str]:
        return await repository.job_titles(self._require_db(), jobs)

    async def set_paused(self, value: bool) -> None:
        await repository.pause(self._require_db(), value)

    async def cancel(self, job_id: UUID) -> bool:
        return await repository.request_cancel(self._require_db(), job_id)

    async def retry(self, job_id: UUID) -> bool:
        return await repository.retry(self._require_db(), job_id)

    async def has_active_file(
        self, kind: str, file_id: UUID, *, exclude_job_id: UUID
    ) -> bool:
        return await repository.has_active_file_job(
            self._require_db(),
            kind=kind,
            file_id=file_id,
            exclude_job_id=exclude_job_id,
        )

    async def scan_library(self, *, chunk_size: int = 100) -> int:
        if not self.config.enabled:
            return 0
        queued = 0
        async for kind, file_id in iter_imported_file_ids(chunk_size=chunk_size):
            source = await self._resolve_source(kind, file_id)
            if source is None:
                continue
            try:
                info = await analyze_async(source)
            except Exception:
                log.exception("Encode scan probe failed for %s", source)
                continue
            if not _is_real_probe(info):
                log.warning("Encode scan skipped %s: ffprobe gave no facts", source)
                continue
            matches, reason = file_matches_policy(info, self.config)
            if matches or reason == "hdr":
                continue
            try:
                stat = await asyncio.to_thread(source.stat)
            except OSError:
                log.warning("Encode scan could not read %s", source, exc_info=True)
                continue
            snapshot = policy_snapshot(self.config)
            async with _background_sessionmaker()() as db:
                last = await repository.last_finished_attempt(db, kind, file_id)
                if (
                    last is not None
                    and last.source_size_bytes == stat.st_size
                    and last.source_mtime_ns == stat.st_mtime_ns
                    and _same_encode_rules(last.policy_snapshot, snapshot)
                ):
                    # The same work gives the same result; only a person repeats it.
                    continue
                job = await repository.enqueue(db, kind, file_id, snapshot)
                if job:
                    queued += 1
        if queued:
            publish_encode_update(None)
        return queued

    async def _source_context(
        self, kind: Kind, file_id: UUID
    ) -> tuple[Path | None, Path, list[str], int | None, float | None]:
        db = self._require_db()
        inventory = await find_inventory_path(db, file_id=file_id, kind="video")
        if kind == "movie":
            row = await db.get(MovieFile, file_id)
            if row is None:
                msg = "Movie file no longer exists"
                raise ValueError(msg)
            movie = await db.get(Movie, row.movie_id)
            if movie is None:
                msg = "Movie no longer exists"
                raise ValueError(msg)
            parent = _library_root(movie.library, movie=True)
            roots = [
                parent / name
                for name in (
                    movie_folder_name(movie),
                    default_movie_folder_name(movie),
                    old_movie_folder_name(movie),
                )
            ]
            await database.release_session_before_external_io(db)
            root = await asyncio.to_thread(_first_existing_directory, roots)
            stems = movie_file_stem_candidates(
                movie, row.quality, NameParts.from_row(row)
            )
            return inventory, root, stems, None, None
        row = await db.get(EpisodeFile, file_id)
        if row is None:
            msg = "Episode file no longer exists"
            raise ValueError(msg)
        episode = await db.get(Episode, row.episode_id)
        season = await db.get(Season, episode.season_id) if episode else None
        show = await db.get(Show, season.show_id) if season else None
        if episode is None or season is None or show is None:
            msg = "Episode, season, or show no longer exists"
            raise ValueError(msg)
        parent = _library_root(show.library, movie=False)
        show_roots = [
            parent / name
            for name in (
                show_folder_name(show),
                default_show_folder_name(show),
                old_show_folder_name(show),
            )
        ]
        await database.release_session_before_external_io(db)
        show_root = await asyncio.to_thread(_first_existing_directory, show_roots)
        seasons = [
            season_folder_name(season.number),
            default_season_folder_name(season.number),
        ]
        season_roots = [show_root / name for name in dict.fromkeys(seasons)]
        root = await asyncio.to_thread(_first_existing_directory, season_roots)
        stems = episode_file_stem_candidates(
            show,
            season_number=season.number,
            episode_number=episode.number,
            quality=row.quality,
            parts=NameParts.from_row(row),
        )
        return inventory, root, stems, None, None

    async def _resolve_source(self, kind: Kind, file_id: UUID) -> Path | None:
        try:
            async with _background_sessionmaker()() as db:
                inventory, root, stems, _height, _duration = await EncodeService(
                    db
                )._source_context(kind, file_id)
                await db.commit()
        except ValueError as exc:
            if "no longer exists" not in str(exc):
                raise
            return None
        return await asyncio.to_thread(_resolve_source_path, inventory, root, stems)

    async def status(self) -> EncodeStatus:
        db = self._require_db()
        cfg = MiraMediaConfig().encode
        state = await repository.ensure_queue_state(db)
        await db.commit()
        rows = list(
            (
                await db.scalars(
                    select(EncodeJob)
                    .where(EncodeJob.status == "running")
                    .order_by(EncodeJob.started_at)
                )
            ).all()
        )
        pending = int(
            await db.scalar(
                select(func.count())
                .select_from(EncodeJob)
                .where(EncodeJob.status == "pending")
            )
            or 0
        )
        failures = list(
            (
                await db.scalars(
                    select(EncodeJob)
                    .where(EncodeJob.status == "failed")
                    .order_by(EncodeJob.finished_at.desc())
                    .limit(5)
                )
            ).all()
        )
        reclaimed = int(
            await db.scalar(
                select(
                    func.coalesce(
                        func.sum(
                            EncodeJob.source_size_bytes - EncodeJob.output_size_bytes
                        ),
                        0,
                    )
                ).where(
                    EncodeJob.status == "completed",
                    EncodeJob.output_size_bytes < EncodeJob.source_size_bytes,
                )
            )
            or 0
        )
        active = EncodeManager().active()
        now = datetime.now(UTC)
        return EncodeStatus(
            enabled=cfg.enabled,
            paused=state.paused,
            in_window=in_schedule_window(
                now, cfg.window_start, cfg.window_end, MiraMediaConfig().misc.timezone
            ),
            ffmpeg_available=bool(active and await active.is_available()),
            backend=active.name if active else None,
            running=len(rows),
            pending=pending,
            max_concurrent=cfg.max_concurrent,
            running_jobs=[
                EncodeRunningJob(
                    id=r.id,
                    kind=r.kind,
                    file_id=r.file_id,
                    progress_pct=r.progress_pct,
                    speed=r.speed,
                )
                for r in rows
            ],
            failed_last=[
                EncodeFailure(id=r.id, error=r.error, finished_at=r.finished_at)
                for r in failures
            ],
            bytes_reclaimed=reclaimed,
        )

    async def run_job(
        self, job_id: UUID, backend: AbstractEncodeBackend | None = None
    ) -> None:
        started = False
        try:
            job = await repository_job_snapshot(job_id)
            if job is None:
                return
            kind, file_id, _snapshot = job
            media_id = await _logical_media_id(kind, file_id)
            if media_id is None:
                started = True
                await self._run_job_locked(job_id, backend)
                return
            async with media_mutation_lock(kind, media_id, wait=True):
                started = True
                await self._run_job_locked(job_id, backend)
        except Exception:
            if started:
                raise
            # PostgreSQL ends a long lock wait with an error (lock_timeout).
            log.warning(
                "Encode job %s could not lock its title; it goes back to the queue",
                job_id,
                exc_info=True,
            )
            await _requeue_after_pause(job_id)

    async def _run_job_locked(
        self, job_id: UUID, backend: AbstractEncodeBackend | None = None
    ) -> None:
        backend = backend or self.backend or EncodeManager().active()
        working: Path | None = None
        work_ownership: _EncodeWorkOwnership | None = None
        reserve_task: asyncio.Task[_EncodeWorkOwnership] | None = None
        start_task: asyncio.Task[EncodeHandle] | None = None
        handle: EncodeHandle | None = None
        wait_task: asyncio.Task | None = None
        # Strong reference so cancellation cannot drop finalization mid-write.
        finalize_task: asyncio.Task[None] | None = None
        publication_outcome: Literal["uncertain", "confirmed"] | None = None
        try:
            if backend is None or not await backend.is_available():
                msg = "Native ffmpeg is not available on PATH"
                raise RuntimeError(msg)  # noqa: TRY301
            job = await repository_job_snapshot(job_id)
            if job is None:
                return
            kind, file_id, snapshot = job
            async with _background_sessionmaker()() as db:
                src = await EncodeService(db, backend)._source_context(kind, file_id)
                inventory, root, stems, _, _ = src
                await db.commit()
            source = await self._resolve_source_for_job(
                kind, file_id, inventory, root, stems
            )
            if source is None or not await asyncio.to_thread(source.is_file):
                msg = "Imported library source no longer exists"
                raise FileNotFoundError(msg)  # noqa: TRY301
            source = await asyncio.to_thread(source.resolve)
            root_resolved = await asyncio.to_thread(root.resolve)
            if not source.is_relative_to(root_resolved):
                msg = "Resolved source is outside the configured media library"
                raise ValueError(msg)  # noqa: TRY301
            source_stat = await asyncio.to_thread(source.stat)
            expected_source_fingerprint = (
                source_stat.st_dev,
                source_stat.st_ino,
                source_stat.st_size,
                source_stat.st_mtime_ns,
                source_stat.st_ctime_ns,
            )
            min_free = source_stat.st_size + max(
                source_stat.st_size * 0.2, 256 * 1024 * 1024
            )
            if (
                await asyncio.to_thread(shutil.disk_usage, source.parent)
            ).free < min_free:
                msg = "Not enough free disk space for a safe encode"
                raise RuntimeError(msg)  # noqa: TRY301
            source_info = await analyze_async(source)
            if not _is_real_probe(source_info):
                msg = "Could not read the source with ffprobe"
                raise RuntimeError(msg)  # noqa: TRY301
            claimed_config = EncodeConfig.model_validate(
                {
                    key: value
                    for key, value in snapshot.items()
                    if key not in {"crf", "preset"}
                }
            )
            matches_now, reason_now = file_matches_policy(source_info, claimed_config)
            if reason_now == "hdr" or matches_now:
                msg = "Source no longer matches the claimed encode policy"
                raise RuntimeError(msg)  # noqa: TRY301
            container = snapshot.get("target_container", "mp4")
            if container == "keep":
                if source.suffix.lower() not in {".mkv", ".mp4"}:
                    msg = "Cannot keep unsupported source container"
                    raise ValueError(msg)  # noqa: TRY301
                working_ext = source.suffix
            else:
                working_ext = ".mkv" if container == "mkv" else ".mp4"
            working = source.with_name(
                f"{source.stem}.miramedia-encode-{job_id.hex[:8]}{working_ext}"
            )
            reserve_task = asyncio.create_task(_reserve_encode_work(working))
            work_ownership = await wait_owned(reserve_task)
            async with _background_sessionmaker()() as db:
                await repository.set_progress(
                    db,
                    job_id,
                    percent=0,
                    fps=None,
                    speed=None,
                    working=str(working),
                    source_size=source_stat.st_size,
                    source_mtime_ns=source_stat.st_mtime_ns,
                    source_path=str(source),
                )
                await db.commit()
            start_task = asyncio.create_task(
                backend.start(
                    EncodeWork(
                        job_id,
                        source,
                        working,
                        snapshot,
                        source_info.height,
                        int(source_info.duration_s * 1000)
                        if source_info.duration_s is not None
                        else None,
                    )
                )
            )
            handle = await wait_owned(start_task)
            wait_task = asyncio.create_task(backend.wait(handle))
            last_write = 0.0
            while not wait_task.done():
                progress = await backend.poll(handle)
                now = asyncio.get_running_loop().time()
                async with _background_sessionmaker()() as db:
                    cancel = await repository.job_cancel_requested(db, job_id)
                    if cancel:
                        await db.rollback()
                        await backend.cancel(handle)
                        raise EncodeCancelledError  # noqa: TRY301
                    if now - last_write >= 2:
                        await repository.set_progress(
                            db,
                            job_id,
                            percent=progress.percent,
                            fps=progress.fps,
                            speed=progress.speed,
                            working=str(working),
                        )
                        await db.commit()
                        last_write = now
                if not wait_task.done():
                    await asyncio.sleep(0.5)
            artifact = await wait_task
            output = await analyze_async(artifact.path)
            if not _is_real_probe(output):
                msg = "Could not verify the encoded output with ffprobe"
                raise RuntimeError(msg)  # noqa: TRY301
            if output.height is None:
                msg = "Encoded output has no video stream"
                raise RuntimeError(msg)  # noqa: TRY301
            if (
                source_info.duration_s is not None
                and output.duration_s is not None
                and abs(output.duration_s - source_info.duration_s)
                > max(1.0, 0.02 * source_info.duration_s)
            ):
                msg = "Encoded output duration does not match source"
                raise RuntimeError(msg)  # noqa: TRY301
            output_matches, output_reason = file_matches_policy(output, claimed_config)
            if not output_matches and output_reason != "hdr":
                msg = (
                    f"Encoded output does not match the encode policy ({output_reason})"
                )
                raise RuntimeError(msg)  # noqa: TRY301
            if (
                snapshot.get("replace_only_if_smaller")
                and artifact.size_bytes >= source_stat.st_size
            ):
                msg = "Encoded output is not smaller than source"
                raise RuntimeError(msg)  # noqa: TRY301
            async with _background_sessionmaker()() as db:
                cancel = await repository.job_cancel_requested(db, job_id)
            if cancel:
                raise EncodeCancelledError  # noqa: TRY301
            current_stat = await asyncio.to_thread(source.stat)
            if (
                current_stat.st_ino,
                current_stat.st_mtime_ns,
                current_stat.st_size,
            ) != (
                source_stat.st_ino,
                source_stat.st_mtime_ns,
                source_stat.st_size,
            ):
                msg = "Source changed during encode"
                raise RuntimeError(msg)  # noqa: TRY301
            if work_ownership is None:
                msg = "Encode work ownership was not established"
                raise RuntimeError(msg)  # noqa: TRY301
            await asyncio.to_thread(_require_encode_work_ownership, work_ownership)
            dest: Path | None = None
            async with _background_sessionmaker()() as db:
                try:
                    dest = await commit_encoded_file(
                        db=db,
                        kind=kind,
                        file_id=file_id,
                        source=source,
                        working=working,
                        output_info=output,
                        expected_source_fingerprint=expected_source_fingerprint,
                        expected_source_stat=(
                            source_stat.st_ino,
                            source_stat.st_mtime_ns,
                            source_stat.st_size,
                        ),
                        job_id=job_id,
                    )
                    publication_outcome = "confirmed"
                except UncertainPublicationCommitError:
                    publication_outcome = "uncertain"
            if publication_outcome == "uncertain":
                log.warning(
                    "Encode job %s requires startup recovery after publication commit",
                    job_id,
                )
                return
            if dest is None:
                return
            finalize_task = asyncio.create_task(
                asyncio.to_thread(
                    finalize_published_file,
                    source=source,
                    job_id=job_id,
                    expected_dest=dest,
                )
            )
            try:
                await wait_owned(finalize_task)
            except asyncio.CancelledError:
                _log_finalize_failure(finalize_task, job_id)
                raise
            except (OSError, ValueError):
                log.exception("Could not safely finalize encode publish for %s", job_id)
            publish_encode_update(job_id)
        except EncodeCancelledError:
            work_ownership = work_ownership or await _recover_owned_task(reserve_task)
            handle = handle or await _recover_owned_task(start_task)
            if handle is not None and backend is not None:
                await _stop_backend(backend, handle, wait_task)
            await _cleanup_encode_work(work_ownership)
            async with _background_sessionmaker()() as db:
                await repository.finish(
                    db, job_id, status="cancelled", error="Cancelled by user"
                )
                await db.commit()
            publish_encode_update(job_id)
        except asyncio.CancelledError:
            work_ownership = work_ownership or await _recover_owned_task(reserve_task)
            if finalize_task is not None and not finalize_task.done():
                try:
                    await wait_owned(finalize_task)
                except asyncio.CancelledError:
                    _log_finalize_failure(finalize_task, job_id)
                except (OSError, ValueError):
                    log.exception(
                        "Could not safely finalize encode publish for %s", job_id
                    )
            handle = handle or await _recover_owned_task(start_task)
            if handle is not None and backend is not None:
                await _stop_backend(backend, handle, wait_task)
            await _cleanup_encode_work(work_ownership)
            raise
        except Exception as exc:
            work_ownership = work_ownership or await _recover_owned_task(reserve_task)
            if finalize_task is not None and not finalize_task.done():
                try:
                    await wait_owned(finalize_task)
                except asyncio.CancelledError:
                    _log_finalize_failure(finalize_task, job_id)
                except (OSError, ValueError):
                    log.exception(
                        "Could not safely finalize encode publish for %s", job_id
                    )
            handle = handle or await _recover_owned_task(start_task)
            if handle is not None and backend is not None:
                await _stop_backend(backend, handle, wait_task)
            if publication_outcome in {"uncertain", "confirmed"}:
                log.warning(
                    "Encode job %s requires startup recovery after publication commit",
                    job_id,
                )
                return
            await _cleanup_encode_work(work_ownership)
            log.exception("Encode job %s failed", job_id)
            async with _background_sessionmaker()() as db:
                await repository.finish(
                    db, job_id, status="failed", error=str(exc)[:2000]
                )
                await db.commit()
            publish_encode_update(job_id)

    async def _resolve_source_for_job(
        self,
        kind: Kind,  # noqa: ARG002
        file_id: UUID,  # noqa: ARG002
        inventory: Path | None,
        root: Path,
        stems: list[str],
    ) -> Path | None:
        return await asyncio.to_thread(_resolve_source_path, inventory, root, stems)


async def _requeue_after_pause(job_id: UUID) -> None:
    """Return a job that did not start to the queue, also after a database outage."""
    while True:
        # The worker claims a pending job at once, so the pause comes first.
        await asyncio.sleep(LOCK_RETRY_PAUSE_SECONDS)
        try:
            async with _background_sessionmaker()() as db:
                await repository.requeue_reclaimed(db, [job_id])
                await db.commit()
        except Exception:
            log.exception("Could not requeue encode job %s", job_id)
        else:
            publish_encode_update(job_id)
            return


def _log_finalize_failure(task: asyncio.Task[None], job_id: UUID) -> None:
    if not task.done() or task.cancelled():
        return
    error = task.exception()
    if isinstance(error, OSError | ValueError):
        log.error(
            "Could not safely finalize encode publish for %s",
            job_id,
            exc_info=error,
        )


async def _logical_media_id(kind: Kind, file_id: UUID) -> UUID | None:
    async with _background_sessionmaker()() as db:
        if kind == "movie":
            row = await db.get(MovieFile, file_id)
            return row.movie_id if row else None
        row = await db.get(EpisodeFile, file_id)
        return row.episode_id if row else None


async def repository_job_snapshot(job_id: UUID) -> tuple[Kind, UUID, dict] | None:
    async with _background_sessionmaker()() as db:
        job = await db.get(EncodeJob, job_id)
        if job is None:
            return None
        return cast(Kind, job.kind), job.file_id, dict(job.policy_snapshot)


async def _stop_backend(
    backend: AbstractEncodeBackend,
    handle: EncodeHandle,
    wait_task: asyncio.Task | None,
) -> None:
    try:
        await backend.cancel(handle)
    except Exception:
        log.exception("Failed to stop encode backend %s", backend.name)
    tasks = [
        getattr(handle, "reader_task", None),
        getattr(handle, "stderr_task", None),
        wait_task,
    ]
    for task in tasks:
        if task is not None and not task.done():
            task.cancel()
    await asyncio.gather(
        *(task for task in tasks if task is not None), return_exceptions=True
    )


def _background_sessionmaker() -> async_sessionmaker[AsyncSession]:
    maker = database.SessionLocalBackground
    if maker is None:
        msg = "Background session factory is not initialized"
        raise RuntimeError(msg)
    return maker


_ImportedModel = type[MovieFile] | type[EpisodeFile]
_IMPORTED_FILE_MODELS: tuple[tuple[Kind, _ImportedModel], ...] = (
    ("movie", MovieFile),
    ("episode", EpisodeFile),
)


async def iter_imported_file_ids(
    *,
    chunk_size: int = 100,
    kind: Kind | None = None,
    identifier_budget: int | None = None,
) -> AsyncIterator[tuple[Kind, UUID]]:
    """Yield imported movie ids, then imported episode ids.

    The scan leaves ``identifier_budget`` unset and walks every imported id.
    A preview passes ``limit_files + 1``. Each query uses
    ``LIMIT min(chunk_size, remaining)``, so the fetch itself is capped.
    The session for a page closes before the first id in that page is yielded.
    """
    if identifier_budget is not None and identifier_budget < 1:
        msg = "identifier_budget must be at least 1"
        raise ValueError(msg)
    models = _IMPORTED_FILE_MODELS
    if kind is not None:
        models = tuple(item for item in models if item[0] == kind)
    remaining = identifier_budget
    for file_kind, model in models:
        last_id: UUID | None = None
        while True:
            if remaining is not None and remaining <= 0:
                return
            limit = chunk_size if remaining is None else min(chunk_size, remaining)
            query = select(model.id).where(model.import_status == "imported")
            if last_id is not None:
                query = query.where(model.id > last_id)
            async with _background_sessionmaker()() as db:
                chunk = list(
                    (await db.scalars(query.order_by(model.id).limit(limit))).all()
                )
            if not chunk:
                break
            last_id = chunk[-1]
            for file_id in chunk:
                if remaining is not None:
                    remaining -= 1
                yield file_kind, file_id


def _first_existing_directory(paths: list[Path]) -> Path:
    return next((candidate for candidate in paths if candidate.is_dir()), paths[0])


def _resolve_source_path(
    inventory: Path | None, root: Path, stems: list[str]
) -> Path | None:
    resolved_root = root.resolve()
    if inventory is not None:
        resolved = inventory.resolve()
        if resolved.is_file() and resolved.is_relative_to(resolved_root):
            return resolved
    extensions = {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".webm", ".ts", ".m2ts"}
    for stem in stems:
        video = next(
            (
                path
                for path in files_matching_stem(root, stem)
                if path.suffix.lower() in extensions
            ),
            None,
        )
        if video is not None and video.resolve().is_relative_to(resolved_root):
            return video.resolve()
    return None


def publish_encode_update(job_id: UUID | None) -> None:
    from miramedia.events.bus import Event, get_event_bus

    data = {"job_id": str(job_id)} if job_id else {"queue_id": "current"}
    get_event_bus().publish(Event(type="encode.updated", data=data))
