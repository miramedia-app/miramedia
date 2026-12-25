"""Recovery tests for durable Seerr moderation actions."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import httpx2
import pytest

from miramedia.exceptions import ConflictError
from miramedia.requests.backends.composite import CompositeRequestProvider
from miramedia.requests.backends.seerr import SeerrRequest
from miramedia.requests.models import MediaRequest as OrmMediaRequest
from miramedia.requests.models import SeerrActionKind
from miramedia.requests.models import SeerrRequestAction as OrmSeerrAction
from miramedia.requests.repository import ClaimedSeerrAction, RequestRepository
from miramedia.requests.schemas import (
    MediaRequest,
    MediaRequestId,
    MediaType,
    RequestSource,
    RequestStatus,
)
from miramedia.requests.sync import SeerrSyncService, replay_pending_seerr_actions
from tests.fakes.services import run_async

pytestmark = pytest.mark.usefixtures("free_request_locks")


@dataclass
class ActionRow:
    id: UUID
    local_request_id: UUID
    seerr_request_id: int | None
    seerr_media_id: int | None
    kind: SeerrActionKind
    sequence: int
    acked_at: datetime | None = None
    http_succeeded_at: datetime | None = None
    claim_token: UUID | None = None
    claim_expires_at: datetime | None = None
    next_attempt_at: datetime | None = None
    attempt_count: int = 0


@dataclass
class ActionFakeRepository:
    rows: dict[MediaRequestId, MediaRequest] = field(default_factory=dict)
    actions: list[ActionRow] = field(default_factory=list)
    by_seerr_id: dict[int, MediaRequest] = field(default_factory=dict)
    upsert_calls: list[MediaRequest] = field(default_factory=list)
    subject_locks: dict[int, asyncio.Lock] = field(default_factory=dict)
    db: object = field(default_factory=lambda: _async_db())

    def _subject_lock(self, seerr_request_id: int) -> asyncio.Lock:
        lock = self.subject_locks.get(seerr_request_id)
        if lock is None:
            lock = asyncio.Lock()
            self.subject_locks[seerr_request_id] = lock
        return lock

    def _seq(self, local_request_id: UUID) -> int:
        existing = [a for a in self.actions if a.local_request_id == local_request_id]
        return max((a.sequence for a in existing), default=0) + 1

    async def get_request(self, request_id: MediaRequestId) -> MediaRequest:
        return self.rows[request_id]

    async def list_mirrored_seerr_ids(self) -> list[int]:
        return []

    async def approve_with_seerr_action(
        self, request_id: MediaRequestId, decided_by_id: UUID, *, seerr_request_id: int
    ) -> MediaRequest:
        row = self.rows[request_id].model_copy(
            update={
                "status": RequestStatus.approved,
                "decided_by_id": decided_by_id,
            }
        )
        self.rows[request_id] = row
        self.actions.append(
            ActionRow(
                id=uuid.uuid4(),
                local_request_id=request_id,
                seerr_request_id=seerr_request_id,
                seerr_media_id=row.seerr_media_id,
                kind=SeerrActionKind.approve,
                sequence=self._seq(request_id),
            )
        )
        return row

    async def reject_with_seerr_action(
        self, request_id: MediaRequestId, decided_by_id: UUID, *, seerr_request_id: int
    ) -> MediaRequest:
        row = self.rows[request_id].model_copy(
            update={
                "status": RequestStatus.rejected,
                "decided_by_id": decided_by_id,
            }
        )
        self.rows[request_id] = row
        self.actions.append(
            ActionRow(
                id=uuid.uuid4(),
                local_request_id=request_id,
                seerr_request_id=seerr_request_id,
                seerr_media_id=row.seerr_media_id,
                kind=SeerrActionKind.decline,
                sequence=self._seq(request_id),
            )
        )
        return row

    async def mark_downloaded_with_seerr_action(
        self,
        request_id: MediaRequestId,
        *,
        seerr_request_id: int | None,
        seerr_media_id: int,
    ) -> MediaRequest:
        row = self.rows[request_id].model_copy(
            update={"status": RequestStatus.downloaded}
        )
        self.rows[request_id] = row
        self.actions.append(
            ActionRow(
                id=uuid.uuid4(),
                local_request_id=request_id,
                seerr_request_id=seerr_request_id,
                seerr_media_id=seerr_media_id,
                kind=SeerrActionKind.mark_available,
                sequence=self._seq(request_id),
            )
        )
        return row

    async def delete_with_seerr_action(
        self,
        request_id: MediaRequestId,
        *,
        seerr_request_id: int,
        seerr_media_id: int | None,
    ) -> None:
        async with self._subject_lock(seerr_request_id):
            self.actions.append(
                ActionRow(
                    id=uuid.uuid4(),
                    local_request_id=request_id,
                    seerr_request_id=seerr_request_id,
                    seerr_media_id=seerr_media_id,
                    kind=SeerrActionKind.delete,
                    sequence=self._seq(request_id),
                )
            )
            self.rows.pop(request_id, None)
            self.by_seerr_id.pop(seerr_request_id, None)

    async def has_delete_tombstone(self, seerr_request_id: int) -> bool:
        return any(
            a.kind == SeerrActionKind.delete
            and a.seerr_request_id == seerr_request_id
            and a.acked_at is None
            for a in self.actions
        )

    async def claim_next_seerr_actions(
        self,
        *,
        now: datetime | None = None,
        lease_seconds: int = 120,
        limit: int = 1,
        seerr_request_id: int | None = None,
    ) -> list[ClaimedSeerrAction]:
        now = now or datetime.now(UTC)
        claimed: list[ClaimedSeerrAction] = []
        open_actions = [
            a
            for a in self.actions
            if a.acked_at is None
            and (a.claim_expires_at is None or a.claim_expires_at < now)
            and (a.next_attempt_at is None or a.next_attempt_at <= now)
            and (a.kind != SeerrActionKind.delete or a.http_succeeded_at is None)
        ]
        if seerr_request_id is not None:
            open_actions = [
                a for a in open_actions if a.seerr_request_id == seerr_request_id
            ]
        open_actions.sort(key=lambda a: a.sequence)
        for candidate in open_actions:
            if candidate.seerr_request_id is not None and any(
                other.seerr_request_id == candidate.seerr_request_id
                and other.acked_at is None
                and other.sequence < candidate.sequence
                for other in self.actions
            ):
                continue
            token = uuid.uuid4()
            candidate.claim_token = token
            candidate.claim_expires_at = now + timedelta(seconds=lease_seconds)
            candidate.attempt_count += 1
            claimed.append(
                ClaimedSeerrAction(
                    id=candidate.id,
                    local_request_id=candidate.local_request_id,
                    seerr_request_id=candidate.seerr_request_id,
                    seerr_media_id=candidate.seerr_media_id,
                    kind=candidate.kind,
                    sequence=candidate.sequence,
                    claim_token=token,
                    attempt_count=candidate.attempt_count,
                )
            )
            if len(claimed) >= limit:
                break
        return claimed

    async def verify_seerr_action_claim(
        self,
        action_id: UUID,
        claim_token: UUID,
        *,
        now: datetime | None = None,
    ) -> bool:
        now = now or datetime.now(UTC)
        row = next((a for a in self.actions if a.id == action_id), None)
        if row is None or row.claim_token != claim_token or row.acked_at is not None:
            return False
        return row.claim_expires_at is not None and row.claim_expires_at > now

    async def acknowledge_seerr_action(
        self,
        action_id: UUID,
        claim_token: UUID,
        *,
        http_succeeded: bool = True,
    ) -> bool:
        row = next((a for a in self.actions if a.id == action_id), None)
        if row is None or row.claim_token != claim_token or row.acked_at is not None:
            return False
        now = datetime.now(UTC)
        if http_succeeded:
            row.http_succeeded_at = now
        if row.kind == SeerrActionKind.delete:
            row.claim_token = None
            row.claim_expires_at = None
        else:
            row.acked_at = now
            row.claim_token = None
            row.claim_expires_at = None
        return True

    async def schedule_seerr_action_retry(
        self,
        action_id: UUID,
        claim_token: UUID,
        *,
        retry_after_seconds: int,
    ) -> bool:
        row = next((a for a in self.actions if a.id == action_id), None)
        if row is None or row.claim_token != claim_token or row.acked_at is not None:
            return False
        row.claim_token = None
        row.claim_expires_at = None
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        if retry_after_seconds > 0:
            row.next_attempt_at = datetime.now(UTC) + timedelta(
                seconds=retry_after_seconds
            )
        return True

    async def confirm_delete_tombstones(
        self, remote_seerr_request_ids: set[int]
    ) -> int:
        cleared = 0
        now = datetime.now(UTC)
        for row in self.actions:
            if (
                row.kind == SeerrActionKind.delete
                and row.acked_at is None
                and row.http_succeeded_at is not None
                and row.seerr_request_id is not None
                and row.seerr_request_id not in remote_seerr_request_ids
            ):
                row.acked_at = now
                cleared += 1
        return cleared

    async def upsert_seerr_request(self, request: MediaRequest) -> MediaRequest:
        if request.seerr_request_id is not None:
            async with self._subject_lock(request.seerr_request_id):
                if await self.has_delete_tombstone(request.seerr_request_id):
                    return request
                return await self._upsert_seerr_request_body(request)
        return await self._upsert_seerr_request_body(request)

    async def _upsert_seerr_request_body(self, request: MediaRequest) -> MediaRequest:
        self.upsert_calls.append(request)
        existing = (
            self.by_seerr_id.get(request.seerr_request_id)
            if request.seerr_request_id is not None
            else None
        )
        if existing is None:
            self.rows[request.id] = request
            if request.seerr_request_id is not None:
                self.by_seerr_id[request.seerr_request_id] = request
            return request
        updated = existing.model_copy(
            update={
                "title": request.title,
                "status": request.status,
                "source": request.source,
            }
        )
        self.rows[updated.id] = updated
        if updated.seerr_request_id is not None:
            self.by_seerr_id[updated.seerr_request_id] = updated
        return updated

    async def get_by_seerr_request_id(
        self, seerr_request_id: int
    ) -> MediaRequest | None:
        return self.by_seerr_id.get(seerr_request_id)

    async def list_native_unsynced(self) -> list[MediaRequest]:
        return []

    async def purge_closed_seerr_actions(self) -> int:
        return 0


def _async_db() -> MagicMock:
    db = MagicMock()
    db.commit = AsyncMock(return_value=None)
    db.rollback = AsyncMock(return_value=None)
    db.close = AsyncMock(return_value=None)
    return db


@pytest.fixture(autouse=True)
def _immediate_seerr_action_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "miramedia.requests.repository.SEERR_ACTION_RETRY_BASE_SECONDS",
        0,
    )


@dataclass
class StatefulSeerrClient:
    requests: dict[int, SeerrRequest] = field(default_factory=dict)
    fail_until_attempt: dict[str, int] = field(default_factory=dict)
    attempts: dict[str, int] = field(default_factory=dict)
    approved: list[int] = field(default_factory=list)
    declined: list[int] = field(default_factory=list)
    deleted: list[int] = field(default_factory=list)
    marked_media: list[int] = field(default_factory=list)
    call_order: list[str] = field(default_factory=list)

    async def iter_requests(self) -> list[SeerrRequest]:
        return list(self.requests.values())

    async def resolve_title_imdb(
        self, media_type: str, tmdb_id: int
    ) -> tuple[str, str | None]:
        return (f"{media_type} {tmdb_id}", "tt0000001")

    def _bump(self, key: str) -> int:
        self.attempts[key] = self.attempts.get(key, 0) + 1
        return self.attempts[key]

    async def approve(self, request_id: int) -> None:
        attempt = self._bump(f"approve:{request_id}")
        if attempt <= self.fail_until_attempt.get(f"approve:{request_id}", 0):
            msg = "simulated approve failure"
            raise httpx2.HTTPError(msg)
        req = self.requests[request_id]
        self.requests[request_id] = SeerrRequest(
            request_id=req.request_id,
            media_id=req.media_id,
            media_type=req.media_type,
            request_status=2,
            media_status=req.media_status,
            tmdb_id=req.tmdb_id,
            imdb_id=req.imdb_id,
            seasons=req.seasons,
        )
        self.approved.append(request_id)
        self.call_order.append("approve")

    async def decline(self, request_id: int) -> None:
        attempt = self._bump(f"decline:{request_id}")
        if attempt <= self.fail_until_attempt.get(f"decline:{request_id}", 0):
            msg = "simulated decline failure"
            raise httpx2.HTTPError(msg)
        req = self.requests[request_id]
        self.requests[request_id] = SeerrRequest(
            request_id=req.request_id,
            media_id=req.media_id,
            media_type=req.media_type,
            request_status=3,
            media_status=req.media_status,
            tmdb_id=req.tmdb_id,
            imdb_id=req.imdb_id,
            seasons=req.seasons,
        )
        self.declined.append(request_id)
        self.call_order.append("decline")

    async def delete_request(self, request_id: int) -> None:
        attempt = self._bump(f"delete:{request_id}")
        if attempt <= self.fail_until_attempt.get(f"delete:{request_id}", 0):
            msg = "simulated delete failure"
            raise httpx2.HTTPError(msg)
        self.deleted.append(request_id)
        self.requests.pop(request_id, None)

    async def mark_media_available(self, media_id: int) -> None:
        attempt = self._bump(f"mark:{media_id}")
        if attempt <= self.fail_until_attempt.get(f"mark:{media_id}", 0):
            msg = "simulated mark failure"
            raise httpx2.HTTPError(msg)
        self.marked_media.append(media_id)


def _seed_linked_request(
    repo: ActionFakeRepository,
    *,
    seerr_request_id: int = 42,
    seerr_media_id: int = 7,
    status: RequestStatus = RequestStatus.pending,
) -> MediaRequest:
    row = MediaRequest(
        media_type=MediaType.movie,
        title="Replay Test",
        external_id="tt1234567",
        status=status,
        seerr_request_id=seerr_request_id,
        seerr_media_id=seerr_media_id,
        source=RequestSource.native,
    )
    repo.rows[row.id] = row
    repo.by_seerr_id[seerr_request_id] = row
    return row


@dataclass
class _NoopNative:
    async def approve_request(
        self, _request_id: MediaRequestId, _decided_by_id: UUID
    ) -> MediaRequest:
        msg = "native approve should not run for linked rows"
        raise AssertionError(msg)

    async def reject_request(
        self, _request_id: MediaRequestId, _decided_by_id: UUID
    ) -> MediaRequest:
        msg = "native reject should not run for linked rows"
        raise AssertionError(msg)

    async def delete_request(self, _request_id: MediaRequestId) -> None:
        msg = "native delete should not run for linked rows"
        raise AssertionError(msg)

    async def mark_downloaded(self, _request_id: MediaRequestId) -> MediaRequest:
        msg = "native mark_downloaded should not run for linked rows"
        raise AssertionError(msg)


@pytest.mark.parametrize(
    ("method", "client_attr", "fail_key"),
    [
        ("approve_request", "approved", "approve:42"),
        ("reject_request", "declined", "decline:42"),
        ("mark_downloaded", "marked_media", "mark:7"),
    ],
)
def test_write_through_recovers_after_first_http_failure(
    method: str, client_attr: str, fail_key: str
) -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo)
    client = StatefulSeerrClient(
        requests={
            42: SeerrRequest(
                request_id=42,
                media_id=7,
                media_type="movie",
                request_status=1,
                media_status=1,
                tmdb_id=100,
                imdb_id="tt1234567",
                seasons=[],
            )
        },
        fail_until_attempt={fail_key: 1},
    )
    provider = CompositeRequestProvider(_NoopNative(), repo, client)
    decider = uuid.uuid4()

    if method == "approve_request":
        run_async(provider.approve_request(row.id, decider))
        assert client.approved == []
        assert len(repo.actions) == 1
    elif method == "reject_request":
        run_async(provider.reject_request(row.id, decider))
        assert client.declined == []
    else:
        run_async(provider.mark_downloaded(row.id))
        assert client.marked_media == []

    run_async(replay_pending_seerr_actions(repo, client))
    assert getattr(client, client_attr)


def test_delete_stays_hidden_and_pull_does_not_recreate() -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo)
    client = StatefulSeerrClient(
        requests={
            42: SeerrRequest(
                request_id=42,
                media_id=7,
                media_type="movie",
                request_status=1,
                media_status=1,
                tmdb_id=100,
                imdb_id="tt1234567",
                seasons=[],
            )
        },
        fail_until_attempt={"delete:42": 1},
    )
    provider = CompositeRequestProvider(_NoopNative(), repo, client)

    run_async(provider.delete_request(row.id))
    assert row.id not in repo.rows
    assert client.deleted == []

    run_async(SeerrSyncService(repo, client).reconcile())
    assert client.deleted == [42]
    assert row.id not in repo.rows
    assert repo.upsert_calls == []


def test_remote_only_row_still_follows_seerr_authority() -> None:
    repo = ActionFakeRepository()
    client = StatefulSeerrClient(
        requests={
            99: SeerrRequest(
                request_id=99,
                media_id=11,
                media_type="movie",
                request_status=2,
                media_status=1,
                tmdb_id=200,
                imdb_id="tt9999999",
                seasons=[],
            )
        }
    )
    run_async(SeerrSyncService(repo, client).pull())
    assert 99 in repo.by_seerr_id
    assert repo.by_seerr_id[99].status == RequestStatus.approved


def test_two_workers_only_one_claims_action() -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo)
    repo.actions.append(
        ActionRow(
            id=uuid.uuid4(),
            local_request_id=row.id,
            seerr_request_id=42,
            seerr_media_id=7,
            kind=SeerrActionKind.approve,
            sequence=1,
        )
    )
    first = run_async(repo.claim_next_seerr_actions(limit=1))
    second = run_async(repo.claim_next_seerr_actions(limit=1))
    assert len(first) == 1
    assert second == []


def test_expired_claim_allows_new_worker() -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo)
    stale_token = uuid.uuid4()
    stale = ActionRow(
        id=uuid.uuid4(),
        local_request_id=row.id,
        seerr_request_id=42,
        seerr_media_id=7,
        kind=SeerrActionKind.approve,
        sequence=1,
        claim_token=stale_token,
        claim_expires_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    repo.actions.append(stale)
    claimed = run_async(repo.claim_next_seerr_actions(limit=1))
    assert len(claimed) == 1
    assert claimed[0].claim_token != stale_token


def test_ack_requires_matching_claim_token() -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo)
    action_id = uuid.uuid4()
    token = uuid.uuid4()
    repo.actions.append(
        ActionRow(
            id=action_id,
            local_request_id=row.id,
            seerr_request_id=42,
            seerr_media_id=7,
            kind=SeerrActionKind.approve,
            sequence=1,
            claim_token=token,
        )
    )
    assert run_async(repo.acknowledge_seerr_action(action_id, uuid.uuid4())) is False
    assert run_async(repo.acknowledge_seerr_action(action_id, token)) is True


def test_approve_then_reject_replays_in_sequence() -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo)
    client = StatefulSeerrClient(
        requests={
            42: SeerrRequest(
                request_id=42,
                media_id=7,
                media_type="movie",
                request_status=1,
                media_status=1,
                tmdb_id=100,
                imdb_id="tt1234567",
                seasons=[],
            )
        }
    )
    provider = CompositeRequestProvider(_NoopNative(), repo, client)
    decider = uuid.uuid4()
    run_async(provider.approve_request(row.id, decider))
    run_async(provider.reject_request(row.id, decider))
    run_async(replay_pending_seerr_actions(repo, client, limit=10))
    assert client.approved == [42]
    assert client.declined == [42]
    assert client.call_order == ["approve", "decline"]


def test_stale_token_cannot_ack_after_claim_replaced() -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo)
    action_id = uuid.uuid4()
    stale_token = uuid.uuid4()
    repo.actions.append(
        ActionRow(
            id=action_id,
            local_request_id=row.id,
            seerr_request_id=42,
            seerr_media_id=7,
            kind=SeerrActionKind.approve,
            sequence=1,
            claim_token=stale_token,
            claim_expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )
    reclaimed = run_async(repo.claim_next_seerr_actions(limit=1))
    assert len(reclaimed) == 1
    assert run_async(repo.acknowledge_seerr_action(action_id, stale_token)) is False
    assert (
        run_async(
            repo.acknowledge_seerr_action(
                action_id, reclaimed[0].claim_token, http_succeeded=True
            )
        )
        is True
    )


def test_replay_skips_http_when_claim_no_longer_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo)
    repo.actions.append(
        ActionRow(
            id=uuid.uuid4(),
            local_request_id=row.id,
            seerr_request_id=42,
            seerr_media_id=7,
            kind=SeerrActionKind.approve,
            sequence=1,
        )
    )
    client = StatefulSeerrClient(
        requests={
            42: SeerrRequest(
                request_id=42,
                media_id=7,
                media_type="movie",
                request_status=1,
                media_status=1,
                tmdb_id=100,
                imdb_id="tt1234567",
                seasons=[],
            )
        }
    )

    async def _deny_claim(*_args: object, **_kwargs: object) -> bool:
        return False

    monkeypatch.setattr(repo, "verify_seerr_action_claim", _deny_claim)
    sent = run_async(replay_pending_seerr_actions(repo, client, limit=1))
    assert sent == 0
    assert client.approved == []


def test_replay_claims_one_action_before_each_send() -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo)
    for seq in (1, 2):
        repo.actions.append(
            ActionRow(
                id=uuid.uuid4(),
                local_request_id=row.id,
                seerr_request_id=42,
                seerr_media_id=7,
                kind=SeerrActionKind.approve,
                sequence=seq,
            )
        )
    client = StatefulSeerrClient(
        requests={
            42: SeerrRequest(
                request_id=42,
                media_id=7,
                media_type="movie",
                request_status=1,
                media_status=1,
                tmdb_id=100,
                imdb_id="tt1234567",
                seasons=[],
            )
        }
    )
    claim_sizes: list[int] = []
    original_claim = repo.claim_next_seerr_actions

    async def _tracked_claim(**kwargs: object) -> list[ClaimedSeerrAction]:
        result = await original_claim(**kwargs)
        claim_sizes.append(len(result))
        return result

    repo.claim_next_seerr_actions = _tracked_claim  # type: ignore[method-assign]
    run_async(replay_pending_seerr_actions(repo, client, limit=2))
    assert claim_sizes == [1, 1]


@dataclass
class RacyUpsertFakeRepository(ActionFakeRepository):
    """Old behavior: tombstone check without holding the outbound subject lock."""

    async def upsert_seerr_request(self, request: MediaRequest) -> MediaRequest:
        if request.seerr_request_id is None:
            return await self._upsert_seerr_request_body(request)
        if await self.has_delete_tombstone(request.seerr_request_id):
            return request
        self._upsert_yield = getattr(self, "_upsert_yield", asyncio.Event())
        self._upsert_yield.set()
        await asyncio.sleep(0.03)
        return await self._upsert_seerr_request_body(request)


async def _tombstone_race_locked() -> None:
    repo = ActionFakeRepository()
    row = _seed_linked_request(repo, seerr_request_id=88)
    gate = asyncio.Event()

    async def pull_insert() -> None:
        incoming = MediaRequest(
            media_type=MediaType.movie,
            title="Pulled",
            external_id="tt8888888",
            status=RequestStatus.pending,
            seerr_request_id=88,
            seerr_media_id=8,
            source=RequestSource.seerr,
        )
        async with repo._subject_lock(88):
            if await repo.has_delete_tombstone(88):
                return
            gate.set()
            await asyncio.sleep(0.05)
            await repo._upsert_seerr_request_body(incoming)

    async def local_delete() -> None:
        await gate.wait()
        await repo.delete_with_seerr_action(
            row.id, seerr_request_id=88, seerr_media_id=row.seerr_media_id
        )

    await asyncio.gather(pull_insert(), local_delete())
    assert await repo.has_delete_tombstone(88)
    blocked = MediaRequest(
        media_type=MediaType.movie,
        title="Blocked",
        external_id="tt8888889",
        status=RequestStatus.pending,
        seerr_request_id=88,
        seerr_media_id=8,
        source=RequestSource.seerr,
    )
    await repo.upsert_seerr_request(blocked)
    assert blocked.id not in repo.rows


async def _tombstone_race_unlocked() -> None:
    repo = RacyUpsertFakeRepository()
    row = _seed_linked_request(repo, seerr_request_id=89)
    gate = asyncio.Event()

    async def pull_insert() -> None:
        incoming = MediaRequest(
            media_type=MediaType.movie,
            title="Pulled",
            external_id="tt9999990",
            status=RequestStatus.pending,
            seerr_request_id=89,
            seerr_media_id=9,
            source=RequestSource.seerr,
        )
        await repo.upsert_seerr_request(incoming)

    async def local_delete() -> None:
        await gate.wait()
        await repo.delete_with_seerr_action(
            row.id, seerr_request_id=89, seerr_media_id=row.seerr_media_id
        )

    repo._upsert_yield = gate
    await asyncio.gather(pull_insert(), local_delete())
    assert await repo.has_delete_tombstone(89)
    assert 89 in repo.by_seerr_id


def test_tombstone_lock_blocks_late_pull_insert() -> None:
    run_async(_tombstone_race_locked())


def test_unlocked_upsert_can_reinsert_under_tombstone_race() -> None:
    run_async(_tombstone_race_unlocked())


# ---------------------------------------------------------------------------
# link_initial_seerr_request (repository)
# ---------------------------------------------------------------------------


@dataclass
class _LinkRepoState:
    request: OrmMediaRequest
    actions: list[OrmSeerrAction] = field(default_factory=list)
    commit_count: int = 0
    rollback_count: int = 0
    committed_link: tuple[int | None, int | None] = (None, None)
    pending_actions: list[OrmSeerrAction] = field(default_factory=list)
    row_lock_requested: bool = False
    populate_existing_requested: bool = False


def _orm_request(
    *,
    status: RequestStatus = RequestStatus.approved,
    seerr_request_id: int | None = None,
    seerr_media_id: int | None = None,
) -> OrmMediaRequest:
    request_id = uuid.uuid4()
    now = datetime.now(UTC)
    return OrmMediaRequest(
        id=request_id,
        media_type=MediaType.movie,
        season_numbers=[],
        title="Repo Link",
        external_id="tt1234567",
        metadata_provider="",
        source=RequestSource.native,
        status=status,
        seerr_request_id=seerr_request_id,
        seerr_media_id=seerr_media_id,
        created_at=now,
        updated_at=now,
    )


def _link_repository(state: _LinkRepoState) -> RequestRepository:
    db = MagicMock()

    async def _get(model: type, pk: object, **kwargs: object) -> object | None:
        if kwargs.get("with_for_update"):
            state.row_lock_requested = True
        if kwargs.get("populate_existing"):
            state.populate_existing_requested = True
        if model is OrmMediaRequest and pk == state.request.id:
            return state.request
        return None

    async def _refresh(obj: object) -> None:
        del obj

    async def _execute(*_args: object, **_kwargs: object) -> MagicMock:
        return MagicMock()

    async def _scalar(stmt: object) -> object | None:
        sql = str(stmt)
        if "max" in sql.lower() and "sequence" in sql.lower():
            if not state.actions:
                return 0
            return max(a.sequence for a in state.actions)
        if "seerr_request_action.id" in sql and "acked_at" in sql:
            for action in state.actions:
                if action.acked_at is None and "acked_at IS NULL" in sql:
                    return action.id
                if action.acked_at is not None and "acked_at IS NOT NULL" in sql:
                    return action.id
        return None

    def _add(obj: object) -> None:
        if isinstance(obj, OrmSeerrAction):
            state.pending_actions.append(obj)
            state.actions.append(obj)

    async def _commit() -> None:
        state.commit_count += 1
        state.committed_link = (
            state.request.seerr_request_id,
            state.request.seerr_media_id,
        )
        state.pending_actions.clear()

    async def _rollback() -> None:
        state.rollback_count += 1
        state.request.seerr_request_id, state.request.seerr_media_id = (
            state.committed_link
        )
        for action in state.pending_actions:
            if action in state.actions:
                state.actions.remove(action)
        state.pending_actions.clear()

    db.get = AsyncMock(side_effect=_get)
    db.refresh = AsyncMock(side_effect=_refresh)
    db.execute = AsyncMock(side_effect=_execute)
    db.scalar = AsyncMock(side_effect=_scalar)
    db.add = MagicMock(side_effect=_add)
    db.commit = AsyncMock(side_effect=_commit)
    db.rollback = AsyncMock(side_effect=_rollback)
    repo = RequestRepository(db)

    async def _get_request(request_id: MediaRequestId) -> MediaRequest:
        assert request_id == state.request.id
        return RequestRepository._to_schema(state.request)

    repo.get_request = _get_request  # type: ignore[method-assign]
    return repo


def test_initial_link_repository_commits_link_and_action_together() -> None:
    state = _LinkRepoState(request=_orm_request(status=RequestStatus.approved))
    repo = _link_repository(state)

    run_async(
        repo.link_initial_seerr_request(
            MediaRequestId(state.request.id),
            seerr_request_id=42,
            seerr_media_id=7,
        )
    )

    assert state.row_lock_requested is True
    assert state.populate_existing_requested is True
    assert state.commit_count == 1
    assert state.request.seerr_request_id == 42
    assert len(state.actions) == 1
    assert state.actions[0].kind == SeerrActionKind.approve


def test_initial_link_repository_pending_links_without_action() -> None:
    state = _LinkRepoState(request=_orm_request(status=RequestStatus.pending))
    repo = _link_repository(state)

    run_async(
        repo.link_initial_seerr_request(
            MediaRequestId(state.request.id),
            seerr_request_id=42,
            seerr_media_id=7,
        )
    )

    assert state.request.seerr_request_id == 42
    assert state.actions == []


def test_initial_link_repository_repeated_same_link_is_idempotent() -> None:
    state = _LinkRepoState(request=_orm_request(status=RequestStatus.approved))
    repo = _link_repository(state)
    request_id = MediaRequestId(state.request.id)

    run_async(
        repo.link_initial_seerr_request(
            request_id, seerr_request_id=42, seerr_media_id=7
        )
    )
    run_async(
        repo.link_initial_seerr_request(
            request_id, seerr_request_id=42, seerr_media_id=7
        )
    )

    assert len(state.actions) == 1


def test_initial_link_repository_rejects_conflicting_remote_identity() -> None:
    state = _LinkRepoState(
        request=_orm_request(
            status=RequestStatus.approved,
            seerr_request_id=41,
            seerr_media_id=6,
        )
    )
    repo = _link_repository(state)

    with pytest.raises(ConflictError):
        run_async(
            repo.link_initial_seerr_request(
                MediaRequestId(state.request.id),
                seerr_request_id=42,
                seerr_media_id=7,
            )
        )

    assert state.row_lock_requested is True
    assert state.populate_existing_requested is True
    assert state.commit_count == 0
    assert state.rollback_count == 1


def test_initial_link_repository_uses_persisted_status_not_snapshot() -> None:
    state = _LinkRepoState(request=_orm_request(status=RequestStatus.approved))
    repo = _link_repository(state)

    run_async(
        repo.link_initial_seerr_request(
            MediaRequestId(state.request.id),
            seerr_request_id=42,
            seerr_media_id=7,
        )
    )

    assert state.actions[0].kind == SeerrActionKind.approve


def test_initial_link_repository_failed_enqueue_leaves_no_committed_link() -> None:
    state = _LinkRepoState(request=_orm_request(status=RequestStatus.approved))
    repo = _link_repository(state)

    async def _boom(**_kwargs: object) -> OrmSeerrAction:
        msg = "enqueue failed"
        raise RuntimeError(msg)

    repo._enqueue_action = _boom  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="enqueue failed"):
        run_async(
            repo.link_initial_seerr_request(
                MediaRequestId(state.request.id),
                seerr_request_id=42,
                seerr_media_id=7,
            )
        )

    assert state.commit_count == 0
    assert state.rollback_count == 1
    assert state.request.seerr_request_id is None
