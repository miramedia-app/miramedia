"""PostgreSQL tests for the outbound Seerr actions and the mirror of requests."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from sqlalchemy import select, update

from miramedia.requests.models import (
    MediaRequest,
    SeerrActionKind,
    SeerrRequestAction,
)
from miramedia.requests.repository import RequestRepository
from miramedia.requests.schemas import MediaRequest as MediaRequestSchema
from miramedia.requests.schemas import (
    MediaRequestId,
    MediaType,
    RequestSource,
    RequestStatus,
)
from miramedia.requests.sync import replay_pending_seerr_actions

pytestmark = pytest.mark.integration


def _mirror(status: RequestStatus) -> MediaRequestSchema:
    return MediaRequestSchema(
        id=MediaRequestId(uuid.uuid4()),
        media_type=MediaType.movie,
        title="Night of the Living Dead",
        external_id="tt0063350",
        status=status,
        source=RequestSource.seerr,
        seerr_request_id=42,
        seerr_media_id=99,
    )


class _FailingClient:
    async def approve(self, _request_id: int) -> None:
        msg = "offline"
        raise httpx2.ConnectError(msg)


@pytest.mark.parametrize(
    "remote", [RequestStatus.approved, RequestStatus.pending, RequestStatus.rejected]
)
def test_pull_keeps_a_downloaded_request(db, run_async, remote) -> None:
    async def _run() -> None:
        repo = RequestRepository(db)
        await repo.upsert_seerr_request(_mirror(RequestStatus.downloaded))
        row = await repo.upsert_seerr_request(_mirror(remote))
        assert row.status == RequestStatus.downloaded

    run_async(_run())


def test_pull_still_follows_seerr_before_the_download(db, run_async) -> None:
    async def _run() -> None:
        repo = RequestRepository(db)
        await repo.upsert_seerr_request(_mirror(RequestStatus.pending))
        row = await repo.upsert_seerr_request(_mirror(RequestStatus.approved))
        assert row.status == RequestStatus.approved

    run_async(_run())


def test_retry_delay_grows_with_the_attempts(db, run_async) -> None:
    async def _run() -> None:
        repo = RequestRepository(db)
        row = await repo.upsert_seerr_request(_mirror(RequestStatus.pending))
        db.add(
            SeerrRequestAction(
                id=uuid.uuid4(),
                local_request_id=row.id,
                seerr_request_id=42,
                seerr_media_id=99,
                kind=SeerrActionKind.approve,
                sequence=1,
            )
        )
        await db.commit()
        delays = []
        for _ in range(3):
            await db.execute(update(SeerrRequestAction).values(next_attempt_at=None))
            await db.commit()
            started = datetime.now(UTC)
            assert await replay_pending_seerr_actions(repo, _FailingClient()) == 0
            due = await db.scalar(select(SeerrRequestAction.next_attempt_at))
            delays.append(round((due - started).total_seconds() / 30))
        assert delays == [1, 2, 3]

    run_async(_run())


def test_purge_deletes_only_old_closed_actions(db, run_async) -> None:
    async def _run() -> None:
        now = datetime.now(UTC)
        ages = {1: now - timedelta(days=31), 2: now - timedelta(days=1), 3: None}
        for sequence, acked_at in ages.items():
            db.add(
                SeerrRequestAction(
                    id=uuid.uuid4(),
                    local_request_id=uuid.UUID(int=1),
                    kind=SeerrActionKind.approve,
                    sequence=sequence,
                    acked_at=acked_at,
                    created_at=now - timedelta(days=90),
                )
            )
        await db.commit()
        assert await RequestRepository(db).purge_closed_seerr_actions() == 1
        left = await db.scalars(
            select(SeerrRequestAction.sequence).order_by(SeerrRequestAction.sequence)
        )
        assert list(left) == [2, 3]
        assert await db.scalar(select(MediaRequest.id)) is None

    run_async(_run())
