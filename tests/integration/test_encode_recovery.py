"""An encode job that recovery cannot trust ends as failed, and can recover later."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from miramedia.encode import repository
from miramedia.encode.models import EncodeJob

pytestmark = pytest.mark.integration


def _job(status: str, file_id: UUID, created_at: datetime, **values) -> EncodeJob:
    return EncodeJob(
        id=uuid4(),
        kind="movie",
        file_id=file_id,
        status=status,
        created_at=created_at,
        **values,
    )


def test_untrusted_running_job_fails_so_the_title_can_queue_again(
    db, run_async
) -> None:
    async def _run() -> None:
        now = datetime.now(UTC)
        stuck = _job("running", uuid4(), now)
        done = _job("completed", uuid4(), now)
        db.add_all([stuck, done])
        await db.commit()

        await repository.fail_unrecovered(db, [stuck.id, done.id])
        await db.commit()
        await db.refresh(stuck)
        await db.refresh(done)

        assert stuck.status == "failed"
        assert stuck.error == repository.UNRECOVERED_ERROR
        assert stuck.finished_at is not None
        assert done.status == "completed"

    run_async(_run())


def test_failed_job_is_recoverable_until_a_later_job_starts(db, run_async) -> None:
    async def _run() -> None:
        now = datetime.now(UTC)
        file_id = uuid4()
        failed = _job("failed", file_id, now, source_path="/movies/a.mkv")
        db.add(failed)
        await db.commit()
        assert await repository.recoverable_failed_job(db, failed.id) == (
            "movie",
            file_id,
            "/movies/a.mkv",
        )

        db.add(
            _job(
                "completed",
                file_id,
                now + timedelta(minutes=1),
                started_at=now + timedelta(minutes=2),
            )
        )
        await db.commit()
        assert await repository.recoverable_failed_job(db, failed.id) is None

    run_async(_run())


def test_last_finished_attempt_needs_a_recorded_source(db, run_async) -> None:
    async def _run() -> None:
        now = datetime.now(UTC)
        file_id = uuid4()
        old = _job("failed", file_id, now, finished_at=now, source_mtime_ns=1)
        new = _job(
            "cancelled",
            file_id,
            now,
            finished_at=now + timedelta(minutes=1),
            source_mtime_ns=1_790_000_000_123_456_789,
        )
        no_source = _job("failed", file_id, now, finished_at=now + timedelta(minutes=2))
        active = _job("running", file_id, now, source_mtime_ns=3)
        db.add_all([old, new, no_source, active])
        await db.commit()

        last = await repository.last_finished_attempt(db, "movie", file_id)
        assert last is not None
        assert last.id == new.id
        assert last.source_mtime_ns == 1_790_000_000_123_456_789
        assert await repository.last_finished_attempt(db, "episode", file_id) is None

    run_async(_run())
