from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.encode.models import EncodeJob, EncodeQueueState
from miramedia.movies.models import Movie, MovieFile
from miramedia.shows.models import Episode, EpisodeFile, Season, Show


async def ensure_queue_state(db: AsyncSession) -> EncodeQueueState:
    await db.execute(
        insert(EncodeQueueState)
        .values(id="current", paused=False)
        .on_conflict_do_nothing(index_elements=[EncodeQueueState.id])
    )
    state = await db.get(EncodeQueueState, "current", populate_existing=True)
    if state is None:
        msg = "Encode queue state insert did not persist"
        raise RuntimeError(msg)
    return state


async def enqueue(
    db: AsyncSession, kind: str, file_id: UUID, snapshot: dict
) -> EncodeJob | None:
    active = await db.scalar(
        select(EncodeJob.id).where(
            EncodeJob.kind == kind,
            EncodeJob.file_id == file_id,
            EncodeJob.status.in_(("pending", "running")),
        )
    )
    if active is not None:
        return None
    job = EncodeJob(kind=kind, file_id=file_id, policy_snapshot=snapshot)
    db.add(job)
    try:
        await db.flush()
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return None
    return job


async def last_finished_attempt(
    db: AsyncSession, kind: str, file_id: UUID
) -> EncodeJob | None:
    return await db.scalar(
        select(EncodeJob)
        .where(
            EncodeJob.kind == kind,
            EncodeJob.file_id == file_id,
            EncodeJob.status.in_(("completed", "failed", "cancelled")),
            EncodeJob.source_mtime_ns.is_not(None),
        )
        .order_by(EncodeJob.finished_at.desc().nulls_last())
        .limit(1)
    )


async def claim_next(db: AsyncSession, snapshot: dict) -> EncodeJob | None:
    candidate = await db.scalar(
        select(EncodeJob)
        .where(EncodeJob.status == "pending")
        .order_by(EncodeJob.created_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if candidate is None:
        return None
    candidate.status = "running"
    candidate.policy_snapshot = snapshot
    candidate.claim_token = uuid4()
    candidate.started_at = datetime.now(UTC)
    candidate.heartbeat_at = datetime.now(UTC)
    candidate.attempt_count += 1
    candidate.error = None
    await db.flush()
    return candidate


async def set_progress(
    db: AsyncSession,
    job_id: UUID,
    *,
    percent: float,
    fps: float | None,
    speed: str | None,
    eta_seconds: int | None = None,
    working: str | None = None,
    source_size: int | None = None,
    source_mtime_ns: int | None = None,
    source_path: str | None = None,
) -> None:
    await db.execute(
        update(EncodeJob)
        .where(EncodeJob.id == job_id, EncodeJob.status == "running")
        .values(
            progress_pct=percent,
            fps=fps,
            speed=speed,
            eta_seconds=eta_seconds,
            working_path=working,
            source_path=source_path
            if source_path is not None
            else EncodeJob.source_path,
            source_size_bytes=(
                source_size if source_size is not None else EncodeJob.source_size_bytes
            ),
            source_mtime_ns=(
                source_mtime_ns
                if source_mtime_ns is not None
                else EncodeJob.source_mtime_ns
            ),
            heartbeat_at=datetime.now(UTC),
        )
    )


async def finish(
    db: AsyncSession,
    job_id: UUID,
    *,
    status: str,
    error: str | None = None,
    output_size: int | None = None,
) -> None:
    await db.execute(
        update(EncodeJob)
        .where(EncodeJob.id == job_id)
        .values(
            status=status,
            error=error,
            output_size_bytes=output_size,
            progress_pct=100 if status == "completed" else EncodeJob.progress_pct,
            eta_seconds=None,
            finished_at=datetime.now(UTC),
            heartbeat_at=datetime.now(UTC),
            claim_token=None,
            working_path=None,
        )
    )


async def job_cancel_requested(db: AsyncSession, job_id: UUID) -> bool:
    value = await db.scalar(
        select(EncodeJob.cancel_requested).where(EncodeJob.id == job_id)
    )
    return bool(value)


async def request_cancel(db: AsyncSession, job_id: UUID) -> bool:
    result = await db.execute(
        update(EncodeJob)
        .where(EncodeJob.id == job_id, EncodeJob.status.in_(("pending", "running")))
        .values(
            cancel_requested=True,
            status=case(
                (EncodeJob.status == "pending", "cancelled"), else_=EncodeJob.status
            ),
            finished_at=case(
                (EncodeJob.status == "pending", func.now()), else_=EncodeJob.finished_at
            ),
        )
        .returning(EncodeJob.id)
    )
    return result.scalar_one_or_none() is not None


async def retry(db: AsyncSession, job_id: UUID) -> bool:
    try:
        result = await db.execute(
            update(EncodeJob)
            .where(
                EncodeJob.id == job_id, EncodeJob.status.in_(("failed", "cancelled"))
            )
            .values(
                status="pending",
                progress_pct=0,
                error=None,
                cancel_requested=False,
                finished_at=None,
                started_at=None,
                working_path=None,
                claim_token=None,
            )
            .returning(EncodeJob.id)
        )
        if result.scalar_one_or_none() is not None:
            await db.flush()
            return True
    except IntegrityError:
        await db.rollback()
    return False


async def has_active_file_job(
    db: AsyncSession, *, kind: str, file_id: UUID, exclude_job_id: UUID
) -> bool:
    return bool(
        await db.scalar(
            select(EncodeJob.id).where(
                EncodeJob.kind == kind,
                EncodeJob.file_id == file_id,
                EncodeJob.id != exclude_job_id,
                EncodeJob.status.in_(("pending", "running")),
            )
        )
    )


async def list_jobs(
    db: AsyncSession,
    *,
    status: str | None,
    offset: int,
    limit: int,
    statuses: tuple[str, ...] | None = None,
) -> tuple[list[EncodeJob], int]:
    query = select(EncodeJob)
    count_query = select(func.count()).select_from(EncodeJob)
    if statuses is not None:
        query = query.where(EncodeJob.status.in_(statuses))
        count_query = count_query.where(EncodeJob.status.in_(statuses))
    elif status:
        query = query.where(EncodeJob.status == status)
        count_query = count_query.where(EncodeJob.status == status)
    total = int(await db.scalar(count_query) or 0)
    rows = list(
        (
            await db.scalars(
                query.order_by(EncodeJob.created_at.desc(), EncodeJob.id.desc())
                .offset(offset)
                .limit(limit)
            )
        ).all()
    )
    return rows, total


def movie_title(name: str, year: int | None) -> str:
    return f"{name} ({year})" if year else name


def episode_title(show: str, season: int, episode: int) -> str:
    return f"{show} S{season:02d}E{episode:02d}"


async def job_titles(
    db: AsyncSession, jobs: list[EncodeJob]
) -> dict[tuple[str, UUID], str]:
    """Display titles for the jobs' library files, keyed by (kind, file_id)."""
    movie_ids = [job.file_id for job in jobs if job.kind == "movie"]
    episode_ids = [job.file_id for job in jobs if job.kind == "episode"]
    titles: dict[tuple[str, UUID], str] = {}
    if movie_ids:
        rows = await db.execute(
            select(MovieFile.id, Movie.name, Movie.year)
            .join(Movie, Movie.id == MovieFile.movie_id)
            .where(MovieFile.id.in_(movie_ids))
        )
        for file_id, name, year in rows:
            titles["movie", file_id] = movie_title(name, year)
    if episode_ids:
        rows = await db.execute(
            select(EpisodeFile.id, Show.name, Season.number, Episode.number)
            .join(Episode, Episode.id == EpisodeFile.episode_id)
            .join(Season, Season.id == Episode.season_id)
            .join(Show, Show.id == Season.show_id)
            .where(EpisodeFile.id.in_(episode_ids))
        )
        for file_id, show, season, episode in rows:
            titles["episode", file_id] = episode_title(show, season, episode)
    return titles


async def pause(db: AsyncSession, value: bool) -> None:
    state = await ensure_queue_state(db)
    state.paused = value


async def reclaim_running_local(
    db: AsyncSession,
) -> list[tuple[UUID, str, UUID, str | None, str | None]]:
    rows = list(
        (
            await db.scalars(
                select(EncodeJob).where(
                    EncodeJob.status == "running",
                    EncodeJob.executor == "native",
                    EncodeJob.external_ref.is_(None),
                )
            )
        ).all()
    )
    return [(r.id, r.kind, r.file_id, r.source_path, r.working_path) for r in rows]


async def requeue_reclaimed(db: AsyncSession, job_ids: list[UUID]) -> None:
    if not job_ids:
        return
    rows = list(
        (
            await db.scalars(
                select(EncodeJob).where(
                    EncodeJob.id.in_(job_ids),
                    EncodeJob.status == "running",
                    EncodeJob.executor == "native",
                    EncodeJob.external_ref.is_(None),
                )
            )
        ).all()
    )
    for row in rows:
        row.status = "cancelled" if row.cancel_requested else "pending"
        row.finished_at = datetime.now(UTC) if row.cancel_requested else None
        row.claim_token = None
        row.working_path = None
        row.progress_pct = 0
        row.eta_seconds = None


UNRECOVERED_ERROR = (
    "MiraMedia stopped during this encode and could not confirm the file paths. "
    "Check the file, then queue it again."
)


async def fail_unrecovered(db: AsyncSession, job_ids: list[UUID]) -> None:
    """End jobs that recovery cannot trust, so the user can queue the title again."""
    if not job_ids:
        return
    await db.execute(
        update(EncodeJob)
        .where(EncodeJob.id.in_(job_ids), EncodeJob.status == "running")
        .values(
            status="failed",
            error=UNRECOVERED_ERROR,
            finished_at=datetime.now(UTC),
            claim_token=None,
        )
    )


async def recoverable_failed_job(
    db: AsyncSession, job_id: UUID
) -> tuple[str, UUID, str] | None:
    """Return kind, file, and source of a failed job that no later job replaced."""
    job = await db.get(EncodeJob, job_id)
    if job is None or job.status != "failed" or not job.source_path:
        return None
    later = await db.scalar(
        select(EncodeJob.id)
        .where(
            EncodeJob.file_id == job.file_id,
            EncodeJob.created_at > job.created_at,
            EncodeJob.started_at.is_not(None),
        )
        .limit(1)
    )
    return None if later else (job.kind, job.file_id, job.source_path)
