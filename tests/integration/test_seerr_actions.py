"""PostgreSQL tests for the outbound Seerr actions and the mirror of requests."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from sqlalchemy import select, update

import miramedia.movies.models
import miramedia.shows.models  # noqa: F401 -- User needs all mapped classes
from miramedia.auth.db import User
from miramedia.exceptions import ConflictError
from miramedia.requests.backends.composite import CompositeRequestProvider
from miramedia.requests.backends.native import NativeRequestProvider
from miramedia.requests.backends.seerr import SeerrRequest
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
from miramedia.requests.sync import SeerrSyncService, replay_pending_seerr_actions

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


async def _user(db) -> uuid.UUID:
    user = User(
        id=uuid.uuid4(),
        email=f"{uuid.uuid4()}@example.com",
        hashed_password="x",
        is_active=True,
        is_superuser=False,
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    return user.id


def _ask(
    user_id: uuid.UUID, title: str = "tt0063350", **overrides
) -> MediaRequestSchema:
    return MediaRequestSchema(
        **{
            "media_type": MediaType.show,
            "title": title,
            "external_id": title,
            "metadata_provider": "native",
            "requested_by_id": user_id,
            **overrides,
        }
    )


@pytest.mark.parametrize(
    ("first", "second", "accepted"),
    [
        ({}, {}, False),
        ({}, {"season_numbers": [2]}, False),
        ({"season_numbers": [1, 2]}, {"season_numbers": [2]}, False),
        ({"season_numbers": [1, 2]}, {"season_numbers": [2, 3]}, True),
        ({"season_numbers": [1]}, {}, True),
        ({"status": RequestStatus.rejected}, {}, True),
        ({"status": RequestStatus.downloaded}, {}, True),
        ({}, {"external_id": "42", "metadata_provider": "tmdb"}, True),
        (
            {"imdb_id": "tt0063350"},
            {
                "external_id": "42",
                "metadata_provider": "tmdb",
                "imdb_id": "tt0063350",
            },
            False,
        ),
    ],
)
def test_user_cannot_ask_twice_for_one_title(
    db, run_async, first, second, accepted
) -> None:
    async def _run() -> None:
        repo = RequestRepository(db)
        user_id = await _user(db)
        other_id = await _user(db)
        await repo.create_request(_ask(user_id, **first), max_open=None)
        # The request of another user is a different request.
        await repo.create_request(_ask(other_id, **second), max_open=None)
        if accepted:
            await repo.create_request(_ask(user_id, **second), max_open=None)
        else:
            with pytest.raises(ConflictError, match="already have an open request"):
                await repo.create_request(_ask(user_id, **second), max_open=None)

    run_async(_run())


def test_two_creates_at_once_save_one_request(make_session, run_async, db) -> None:
    async def _run() -> list[object]:
        user_id = await _user(db)
        return await asyncio.gather(
            *(
                RequestRepository(make_session()).create_request(
                    _ask(user_id), max_open=None
                )
                for _ in range(4)
            ),
            return_exceptions=True,
        )

    results = run_async(_run())
    assert sum(isinstance(result, ConflictError) for result in results) == 3


def test_open_requests_of_one_user_have_a_limit(db, run_async) -> None:
    async def _run() -> None:
        repo = RequestRepository(db)
        user_id = await _user(db)
        await repo.create_request(_ask(user_id, "tt0000001"), max_open=2)
        done = _ask(user_id, "tt0000002", status=RequestStatus.downloaded)
        await repo.create_request(done, max_open=2)
        await repo.create_request(_ask(user_id, "tt0000003"), max_open=2)
        with pytest.raises(ConflictError, match="2 open requests"):
            await repo.create_request(_ask(user_id, "tt0000004"), max_open=2)

    run_async(_run())


class _CreatingClient:
    def __init__(self) -> None:
        self.created = 0

    async def create_request(self, *_args, **_kwargs) -> SeerrRequest:
        self.created += 1
        await asyncio.sleep(0.05)
        return SeerrRequest(
            request_id=100 + self.created,
            media_id=7,
            media_type="movie",
            request_status=1,
            media_status=1,
            tmdb_id=10331,
            imdb_id=None,
            seasons=[],
        )


def test_api_and_task_send_a_new_request_to_seerr_once(
    make_session, run_async, db, integration_engine, monkeypatch
) -> None:
    monkeypatch.setattr("miramedia.database.engine", integration_engine)
    client = _CreatingClient()

    async def _run() -> None:
        repo = RequestRepository(db)
        row = await repo.save_request(
            MediaRequestSchema(
                media_type=MediaType.movie,
                title="Night of the Living Dead",
                external_id="10331",
                metadata_provider="tmdb",
            )
        )
        api_repo = RequestRepository(make_session())
        provider = CompositeRequestProvider(
            NativeRequestProvider(api_repo),
            api_repo,
            client,  # type: ignore[arg-type]
        )
        await asyncio.gather(
            provider._push_new(row),
            SeerrSyncService(repo, client).push(),  # type: ignore[arg-type]
        )

    run_async(_run())
    assert client.created == 1
