"""Characterization tests for CompositeRequestProvider write-through behavior."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import httpx2
import pytest

from miramedia.exceptions import ConflictError
from miramedia.requests.backends.composite import CompositeRequestProvider
from miramedia.requests.backends.seerr import SeerrRequest
from miramedia.requests.models import SeerrActionKind
from miramedia.requests.repository import ClaimedSeerrAction
from miramedia.requests.schemas import (
    MediaRequest,
    MediaRequestCreate,
    MediaRequestId,
    MediaType,
    RequestSource,
    RequestStatus,
)
from miramedia.requests.sync import replay_pending_seerr_actions
from tests.fakes.services import run_async


def _request(
    *,
    seerr_request_id: int | None = None,
    seerr_media_id: int | None = None,
    status: RequestStatus = RequestStatus.approved,
    media_type: MediaType = MediaType.movie,
    season_number: int | None = None,
    title: str = "Test Title",
) -> MediaRequest:
    return MediaRequest(
        id=MediaRequestId(uuid.uuid4()),
        media_type=media_type,
        title=title,
        external_id="tt1234567",
        status=status,
        seerr_request_id=seerr_request_id,
        seerr_media_id=seerr_media_id,
        season_number=season_number,
    )


@dataclass
class StubNative:
    approve_result: MediaRequest | None = None
    reject_result: MediaRequest | None = None
    mark_downloaded_result: MediaRequest | None = None
    create_result: MediaRequest | None = None
    delete_calls: list[MediaRequestId] = field(default_factory=list)
    call_log: list[str] = field(default_factory=list)

    async def create_request(
        self, data: MediaRequestCreate, requested_by_id: UUID, auto_approve: bool
    ) -> MediaRequest:
        del data, requested_by_id, auto_approve
        self.call_log.append("create_request")
        assert self.create_result is not None
        return self.create_result

    async def approve_request(
        self, request_id: MediaRequestId, decided_by_id: UUID
    ) -> MediaRequest:
        del decided_by_id
        self.call_log.append(f"approve_request:{request_id}")
        assert self.approve_result is not None
        return self.approve_result

    async def reject_request(
        self, request_id: MediaRequestId, decided_by_id: UUID
    ) -> MediaRequest:
        del decided_by_id
        self.call_log.append(f"reject_request:{request_id}")
        assert self.reject_result is not None
        return self.reject_result

    async def delete_request(self, request_id: MediaRequestId) -> None:
        self.call_log.append(f"delete_request:{request_id}")
        self.delete_calls.append(request_id)

    async def mark_downloaded(self, request_id: MediaRequestId) -> MediaRequest:
        self.call_log.append(f"mark_downloaded:{request_id}")
        assert self.mark_downloaded_result is not None
        return self.mark_downloaded_result


@dataclass
class StubSeerrClient:
    approved_ids: list[int] = field(default_factory=list)
    declined_ids: list[int] = field(default_factory=list)
    deleted_ids: list[int] = field(default_factory=list)
    marked_media_ids: list[int] = field(default_factory=list)
    created: list[tuple[str, int, list[int] | None]] = field(default_factory=list)
    create_result: SeerrRequest | None = None
    raise_on: str | None = None
    raise_exc: Exception = field(default_factory=lambda: httpx2.HTTPError("boom"))

    async def approve(self, request_id: int) -> None:
        if self.raise_on == "approve":
            raise self.raise_exc
        self.approved_ids.append(request_id)

    async def decline(self, request_id: int) -> None:
        if self.raise_on == "decline":
            raise self.raise_exc
        self.declined_ids.append(request_id)

    async def delete_request(self, request_id: int) -> None:
        if self.raise_on == "delete_request":
            raise self.raise_exc
        self.deleted_ids.append(request_id)

    async def mark_media_available(self, media_id: int) -> None:
        if self.raise_on == "mark_media_available":
            raise self.raise_exc
        self.marked_media_ids.append(media_id)

    async def create_request(
        self,
        media_type: str,
        tmdb_id: int,
        *,
        seasons: list[int] | None = None,
    ) -> SeerrRequest | None:
        if self.raise_on == "create_request":
            raise self.raise_exc
        self.created.append((media_type, tmdb_id, seasons))
        if self.create_result is not None:
            return self.create_result
        return SeerrRequest(
            request_id=9001,
            media_id=8001,
            media_type=media_type,
            request_status=1,
            media_status=1,
            tmdb_id=tmdb_id,
            imdb_id=None,
            seasons=seasons or [],
        )


@dataclass
class _StubAction:
    id: UUID
    local_request_id: MediaRequestId
    seerr_request_id: int | None
    seerr_media_id: int | None
    kind: SeerrActionKind
    sequence: int
    acked_at: datetime | None = None
    http_succeeded_at: datetime | None = None
    claim_token: UUID | None = None
    claim_expires_at: datetime | None = None
    next_attempt_at: datetime | None = None


@dataclass
class StubRepository:
    rows: dict[MediaRequestId, MediaRequest] = field(default_factory=dict)
    call_log: list[str] = field(default_factory=list)
    update_calls: list[tuple[MediaRequestId, dict[str, Any]]] = field(
        default_factory=list
    )
    link_calls: list[tuple[MediaRequestId, int, int]] = field(default_factory=list)
    actions: list[_StubAction] = field(default_factory=list)
    db: object = field(default_factory=lambda: _async_db())

    def _next_sequence(self, request_id: MediaRequestId) -> int:
        existing = [a for a in self.actions if a.local_request_id == request_id]
        return max((a.sequence for a in existing), default=0) + 1

    async def get_request(self, request_id: MediaRequestId) -> MediaRequest:
        self.call_log.append(f"get_request:{request_id}")
        return self.rows[request_id]

    async def update_request(
        self, request_id: MediaRequestId, **kwargs: Any
    ) -> MediaRequest:
        self.call_log.append(f"update_request:{request_id}")
        self.update_calls.append((request_id, dict(kwargs)))
        row = self.rows[request_id]
        updated = row.model_copy(update=kwargs)
        self.rows[request_id] = updated
        return updated

    def _initial_link_kind(self, status: RequestStatus) -> SeerrActionKind | None:
        if status in (
            RequestStatus.approved,
            RequestStatus.downloading,
            RequestStatus.downloaded,
        ):
            return SeerrActionKind.approve
        if status == RequestStatus.rejected:
            return SeerrActionKind.decline
        return None

    async def link_initial_seerr_request(
        self,
        request_id: MediaRequestId,
        *,
        seerr_request_id: int,
        seerr_media_id: int,
    ) -> MediaRequest:
        self.call_log.append(f"link_initial_seerr_request:{request_id}")
        self.link_calls.append((request_id, seerr_request_id, seerr_media_id))
        row = self.rows[request_id]
        if row.seerr_request_id is not None:
            if row.seerr_request_id != seerr_request_id:
                msg = "conflicting seerr_request_id"
                raise ConflictError(msg)
            if row.seerr_media_id is not None and row.seerr_media_id != seerr_media_id:
                msg = "conflicting seerr_media_id"
                raise ConflictError(msg)
        else:
            row = row.model_copy(
                update={
                    "seerr_request_id": seerr_request_id,
                    "seerr_media_id": seerr_media_id,
                }
            )
            self.rows[request_id] = row
        kind = self._initial_link_kind(row.status)
        if kind is not None and not any(
            a.local_request_id == request_id
            and a.seerr_request_id == seerr_request_id
            and a.kind == kind
            for a in self.actions
        ):
            self.actions.append(
                _StubAction(
                    id=uuid.uuid4(),
                    local_request_id=request_id,
                    seerr_request_id=seerr_request_id,
                    seerr_media_id=seerr_media_id,
                    kind=kind,
                    sequence=self._next_sequence(request_id),
                )
            )
        return self.rows[request_id]

    async def approve_with_seerr_action(
        self, request_id: MediaRequestId, decided_by_id: UUID, *, seerr_request_id: int
    ) -> MediaRequest:
        self.call_log.append(f"approve_with_seerr_action:{request_id}")
        updated = self.rows[request_id].model_copy(
            update={
                "status": RequestStatus.approved,
                "decided_by_id": decided_by_id,
            }
        )
        self.rows[request_id] = updated
        self.actions.append(
            _StubAction(
                id=uuid.uuid4(),
                local_request_id=request_id,
                seerr_request_id=seerr_request_id,
                seerr_media_id=updated.seerr_media_id,
                kind=SeerrActionKind.approve,
                sequence=self._next_sequence(request_id),
            )
        )
        return updated

    async def reject_with_seerr_action(
        self, request_id: MediaRequestId, decided_by_id: UUID, *, seerr_request_id: int
    ) -> MediaRequest:
        self.call_log.append(f"reject_with_seerr_action:{request_id}")
        updated = self.rows[request_id].model_copy(
            update={
                "status": RequestStatus.rejected,
                "decided_by_id": decided_by_id,
            }
        )
        self.rows[request_id] = updated
        self.actions.append(
            _StubAction(
                id=uuid.uuid4(),
                local_request_id=request_id,
                seerr_request_id=seerr_request_id,
                seerr_media_id=updated.seerr_media_id,
                kind=SeerrActionKind.decline,
                sequence=self._next_sequence(request_id),
            )
        )
        return updated

    async def mark_downloaded_with_seerr_action(
        self,
        request_id: MediaRequestId,
        *,
        seerr_request_id: int | None,
        seerr_media_id: int,
    ) -> MediaRequest:
        self.call_log.append(f"mark_downloaded_with_seerr_action:{request_id}")
        updated = self.rows[request_id].model_copy(
            update={"status": RequestStatus.downloaded}
        )
        self.rows[request_id] = updated
        self.actions.append(
            _StubAction(
                id=uuid.uuid4(),
                local_request_id=request_id,
                seerr_request_id=seerr_request_id,
                seerr_media_id=seerr_media_id,
                kind=SeerrActionKind.mark_available,
                sequence=self._next_sequence(request_id),
            )
        )
        return updated

    async def delete_with_seerr_action(
        self,
        request_id: MediaRequestId,
        *,
        seerr_request_id: int,
        seerr_media_id: int | None,
    ) -> None:
        self.call_log.append(f"delete_with_seerr_action:{request_id}")
        self.actions.append(
            _StubAction(
                id=uuid.uuid4(),
                local_request_id=request_id,
                seerr_request_id=seerr_request_id,
                seerr_media_id=seerr_media_id,
                kind=SeerrActionKind.delete,
                sequence=self._next_sequence(request_id),
            )
        )
        self.rows.pop(request_id, None)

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
            claimed.append(
                ClaimedSeerrAction(
                    id=candidate.id,
                    local_request_id=candidate.local_request_id,
                    seerr_request_id=candidate.seerr_request_id,
                    seerr_media_id=candidate.seerr_media_id,
                    kind=candidate.kind,
                    sequence=candidate.sequence,
                    claim_token=token,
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
        if row is None or row.claim_token != claim_token:
            return False
        row.claim_token = None
        row.claim_expires_at = None
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        if retry_after_seconds > 0:
            row.next_attempt_at = datetime.now(UTC) + timedelta(
                seconds=retry_after_seconds
            )
        return True

    async def upsert_seerr_request(self, request: MediaRequest) -> MediaRequest:
        pending_status: RequestStatus | None = None
        for action in sorted(self.actions, key=lambda a: a.sequence, reverse=True):
            if action.acked_at is not None or action.seerr_request_id is None:
                continue
            if action.kind == SeerrActionKind.approve:
                pending_status = RequestStatus.approved
                break
            if action.kind == SeerrActionKind.decline:
                pending_status = RequestStatus.rejected
                break
            if action.kind == SeerrActionKind.mark_available:
                pending_status = RequestStatus.downloaded
                break
        status = pending_status or request.status
        existing = self.rows.get(request.id)
        if existing is None:
            stored = request.model_copy(update={"status": status})
            self.rows[request.id] = stored
            return stored
        updated = existing.model_copy(
            update={
                "title": request.title,
                "status": status,
                "source": request.source,
                "seerr_request_id": request.seerr_request_id,
                "seerr_media_id": request.seerr_media_id,
            }
        )
        self.rows[request.id] = updated
        return updated


def _async_db() -> MagicMock:
    db = MagicMock()
    db.commit = AsyncMock(return_value=None)
    db.rollback = AsyncMock(return_value=None)
    db.close = AsyncMock(return_value=None)
    return db


def _provider(
    native: StubNative,
    repository: StubRepository,
    client: StubSeerrClient | None,
) -> CompositeRequestProvider:
    return CompositeRequestProvider(native, repository, client)


def _invoke_write_through(
    provider: CompositeRequestProvider,
    method: str,
    request_id: MediaRequestId,
) -> MediaRequest | None:
    if method == "mark_downloaded":
        return run_async(provider.mark_downloaded(request_id))
    decider = uuid.uuid4()
    if method == "approve_request":
        return run_async(provider.approve_request(request_id, decider))
    if method == "reject_request":
        return run_async(provider.reject_request(request_id, decider))
    msg = f"unsupported write-through method: {method}"
    raise ValueError(msg)


# ---------------------------------------------------------------------------
# Table-driven write-through: approve / reject / mark_downloaded
# ---------------------------------------------------------------------------

_WRITETHROUGH_CASES = [
    pytest.param(
        "approve_request",
        "approve",
        "approved_ids",
        "seerr_request_id",
        42,
        id="approve",
    ),
    pytest.param(
        "reject_request",
        "decline",
        "declined_ids",
        "seerr_request_id",
        42,
        id="reject",
    ),
    pytest.param(
        "mark_downloaded",
        "mark_media_available",
        "marked_media_ids",
        "seerr_media_id",
        99,
        id="mark_downloaded",
    ),
]


@pytest.mark.parametrize(
    ("method", "client_method", "client_attr", "id_field", "linked_id"),
    _WRITETHROUGH_CASES,
)
def test_write_through_seerr_healthy(
    method: str,
    client_method: str,
    client_attr: str,
    id_field: str,
    linked_id: int,
) -> None:
    del client_method
    request_id = MediaRequestId(uuid.uuid4())
    native_result = _request(**{id_field: linked_id})
    native_result = native_result.model_copy(update={"id": request_id})
    native = StubNative()
    if method == "approve_request":
        native.approve_result = native_result
    elif method == "reject_request":
        native.reject_result = native_result
    else:
        native.mark_downloaded_result = native_result

    repository = StubRepository(rows={request_id: native_result})
    client = StubSeerrClient()
    provider = _provider(native, repository, client)

    result = _invoke_write_through(provider, method, request_id)

    expected_status = {
        "approve_request": RequestStatus.approved,
        "reject_request": RequestStatus.rejected,
        "mark_downloaded": RequestStatus.downloaded,
    }[method]
    assert result.status == expected_status
    assert getattr(client, client_attr) == [linked_id]


@pytest.mark.parametrize(
    ("method", "client_method", "client_attr", "id_field", "linked_id"),
    _WRITETHROUGH_CASES,
)
def test_write_through_seerr_http_error_still_returns_native(
    method: str,
    client_method: str,
    client_attr: str,
    id_field: str,
    linked_id: int,
) -> None:
    del client_attr
    request_id = MediaRequestId(uuid.uuid4())
    native_result = _request(**{id_field: linked_id})
    native_result = native_result.model_copy(update={"id": request_id})
    native = StubNative()
    if method == "approve_request":
        native.approve_result = native_result
    elif method == "reject_request":
        native.reject_result = native_result
    else:
        native.mark_downloaded_result = native_result

    repository = StubRepository(rows={request_id: native_result})
    client = StubSeerrClient(raise_on=client_method)
    provider = _provider(native, repository, client)

    result = _invoke_write_through(provider, method, request_id)

    expected_status = {
        "approve_request": RequestStatus.approved,
        "reject_request": RequestStatus.rejected,
        "mark_downloaded": RequestStatus.downloaded,
    }[method]
    assert result.status == expected_status
    assert len(repository.actions) == 1


@pytest.mark.parametrize(
    ("method", "client_method", "client_attr", "id_field"),
    [
        ("approve_request", "approve", "approved_ids", "seerr_request_id"),
        ("reject_request", "decline", "declined_ids", "seerr_request_id"),
        (
            "mark_downloaded",
            "mark_media_available",
            "marked_media_ids",
            "seerr_media_id",
        ),
    ],
)
def test_write_through_skips_client_when_link_id_none(
    method: str,
    client_method: str,
    client_attr: str,
    id_field: str,
) -> None:
    del client_method
    request_id = MediaRequestId(uuid.uuid4())
    native_result = _request(**{id_field: None})
    native_result = native_result.model_copy(update={"id": request_id})
    native = StubNative()
    if method == "approve_request":
        native.approve_result = native_result
    elif method == "reject_request":
        native.reject_result = native_result
    else:
        native.mark_downloaded_result = native_result

    client = StubSeerrClient()
    provider = _provider(
        native, StubRepository(rows={request_id: native_result}), client
    )

    result = _invoke_write_through(provider, method, request_id)

    assert result is native_result
    assert getattr(client, client_attr) == []


@pytest.mark.parametrize(
    ("method", "client_method", "id_field", "linked_id"),
    [
        ("approve_request", "approve", "seerr_request_id", 42),
        ("reject_request", "decline", "seerr_request_id", 42),
        ("mark_downloaded", "mark_media_available", "seerr_media_id", 99),
    ],
)
def test_write_through_propagates_non_http_errors(
    method: str,
    client_method: str,
    id_field: str,
    linked_id: int,
) -> None:
    request_id = MediaRequestId(uuid.uuid4())
    native_result = _request(**{id_field: linked_id})
    native_result = native_result.model_copy(update={"id": request_id})
    native = StubNative()
    if method == "approve_request":
        native.approve_result = native_result
    elif method == "reject_request":
        native.reject_result = native_result
    else:
        native.mark_downloaded_result = native_result

    client = StubSeerrClient(
        raise_on=client_method,
        raise_exc=ValueError("not an httpx2 error"),
    )
    provider = _provider(
        native, StubRepository(rows={request_id: native_result}), client
    )

    with pytest.raises(ValueError, match="not an httpx2 error"):
        _invoke_write_through(provider, method, request_id)


# ---------------------------------------------------------------------------
# delete_request write-through
# ---------------------------------------------------------------------------


def test_delete_write_through_seerr_healthy() -> None:
    request_id = MediaRequestId(uuid.uuid4())
    repository = StubRepository(
        rows={
            request_id: _request(seerr_request_id=55).model_copy(
                update={"id": request_id}
            )
        },
    )
    native = StubNative()
    client = StubSeerrClient()
    provider = _provider(native, repository, client)

    run_async(provider.delete_request(request_id))

    assert client.deleted_ids == [55]
    assert native.delete_calls == []
    assert f"delete_with_seerr_action:{request_id}" in repository.call_log


def test_delete_write_through_seerr_http_error_does_not_raise() -> None:
    request_id = MediaRequestId(uuid.uuid4())
    repository = StubRepository(
        rows={
            request_id: _request(seerr_request_id=55).model_copy(
                update={"id": request_id}
            )
        },
    )
    native = StubNative()
    client = StubSeerrClient(raise_on="delete_request")
    provider = _provider(native, repository, client)

    run_async(provider.delete_request(request_id))

    assert native.delete_calls == []
    assert request_id not in repository.rows


def test_delete_write_through_skips_client_when_seerr_id_none() -> None:
    request_id = MediaRequestId(uuid.uuid4())
    repository = StubRepository(
        rows={
            request_id: _request(seerr_request_id=None).model_copy(
                update={"id": request_id}
            )
        },
    )
    native = StubNative()
    client = StubSeerrClient()
    provider = _provider(native, repository, client)

    run_async(provider.delete_request(request_id))

    assert client.deleted_ids == []
    assert native.delete_calls == [request_id]


def test_delete_write_through_propagates_non_http_errors() -> None:
    request_id = MediaRequestId(uuid.uuid4())
    repository = StubRepository(
        rows={
            request_id: _request(seerr_request_id=55).model_copy(
                update={"id": request_id}
            )
        },
    )
    native = StubNative()
    client = StubSeerrClient(
        raise_on="delete_request",
        raise_exc=ValueError("not an httpx2 error"),
    )
    provider = _provider(native, repository, client)

    with pytest.raises(ValueError, match="not an httpx2 error"):
        run_async(provider.delete_request(request_id))


def test_delete_captures_seerr_id_before_native_delete() -> None:
    request_id = MediaRequestId(uuid.uuid4())
    order: list[str] = []
    repository = StubRepository(
        rows={
            request_id: _request(seerr_request_id=77).model_copy(
                update={"id": request_id}
            )
        },
    )
    native = StubNative()
    client = StubSeerrClient()

    original_get = repository.get_request
    original_delete_action = repository.delete_with_seerr_action

    async def tracked_get(request_id: MediaRequestId) -> MediaRequest:
        order.append("get_request")
        return await original_get(request_id)

    async def tracked_delete_action(
        request_id: MediaRequestId, *, seerr_request_id: int, seerr_media_id: int | None
    ) -> None:
        order.append("delete_with_seerr_action")
        await original_delete_action(
            request_id,
            seerr_request_id=seerr_request_id,
            seerr_media_id=seerr_media_id,
        )

    repository.get_request = tracked_get  # type: ignore[method-assign]
    repository.delete_with_seerr_action = tracked_delete_action  # type: ignore[method-assign]
    provider = _provider(native, repository, client)

    run_async(provider.delete_request(request_id))

    assert order == ["get_request", "delete_with_seerr_action"]


# ---------------------------------------------------------------------------
# create_request / _push_new
# ---------------------------------------------------------------------------


def test_create_request_with_client_none_skips_push(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _request(title="No Seerr")
    native = StubNative(create_result=created)
    repository = StubRepository(rows={created.id: created})

    async def _push_new_should_not_run(_request: MediaRequest) -> None:
        msg = "_push_new must not run when client is None"
        raise AssertionError(msg)

    monkeypatch.setattr(CompositeRequestProvider, "_push_new", _push_new_should_not_run)

    provider = _provider(native, repository, None)
    data = MediaRequestCreate(
        media_type=MediaType.movie,
        title="No Seerr",
        external_id="tt9999999",
    )

    result = run_async(provider.create_request(data, uuid.uuid4(), auto_approve=False))

    assert result is created


def test_push_new_resolve_tmdb_http_error_returns_silently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _request(status=RequestStatus.pending)
    repository = StubRepository(rows={request.id: request})
    client = StubSeerrClient()

    async def _resolve_raises(*_args: object, **_kwargs: object) -> int:
        err = httpx2.HTTPError("tmdb lookup failed")
        raise err

    monkeypatch.setattr(
        "miramedia.requests.sync.resolve_tmdb",
        _resolve_raises,
    )

    run_async(_provider(StubNative(), repository, client)._push_new(request))

    assert client.created == []


def test_push_new_approved_request_calls_create_approve_and_updates_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _request(status=RequestStatus.approved, media_type=MediaType.movie)
    repository = StubRepository(rows={request.id: request})
    client = StubSeerrClient(
        create_result=SeerrRequest(
            request_id=111,
            media_id=222,
            media_type="movie",
            request_status=1,
            media_status=1,
            tmdb_id=555,
            imdb_id=None,
            seasons=[],
        )
    )

    async def _resolve_ok(*_args: object, **_kwargs: object) -> int:
        return 555

    monkeypatch.setattr(
        "miramedia.requests.sync.resolve_tmdb",
        _resolve_ok,
    )

    run_async(_provider(StubNative(), repository, client)._push_new(request))

    assert client.created == [("movie", 555, None)]
    assert client.approved_ids == [111]
    assert repository.link_calls == [(request.id, 111, 222)]
    assert len(repository.actions) == 1
    assert repository.actions[0].kind == SeerrActionKind.approve


def test_push_new_persists_link_when_approve_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _request(status=RequestStatus.approved, media_type=MediaType.movie)
    repository = StubRepository(rows={request.id: request})
    client = StubSeerrClient(
        raise_on="approve",
        create_result=SeerrRequest(
            request_id=111,
            media_id=222,
            media_type="movie",
            request_status=1,
            media_status=1,
            tmdb_id=555,
            imdb_id=None,
            seasons=[],
        ),
    )

    async def _resolve_ok(*_args: object, **_kwargs: object) -> int:
        return 555

    monkeypatch.setattr(
        "miramedia.requests.sync.resolve_tmdb",
        _resolve_ok,
    )

    run_async(_provider(StubNative(), repository, client)._push_new(request))

    assert len(client.created) == 1
    assert repository.link_calls == [(request.id, 111, 222)]
    assert len(repository.actions) == 1
    assert repository.rows[request.id].seerr_request_id == 111
    assert client.approved_ids == []


def test_initial_create_approve_failure_survives_pull_and_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Link and approve intent commit together; replay heals after pull shows pending."""
    monkeypatch.setattr(
        "miramedia.requests.repository.SEERR_ACTION_RETRY_BASE_SECONDS",
        0,
    )
    request = _request(status=RequestStatus.approved, media_type=MediaType.movie)
    repository = StubRepository(rows={request.id: request})
    client = StubSeerrClient(
        raise_on="approve",
        create_result=SeerrRequest(
            request_id=111,
            media_id=222,
            media_type="movie",
            request_status=1,
            media_status=1,
            tmdb_id=555,
            imdb_id=None,
            seasons=[],
        ),
    )

    async def _resolve_ok(*_args: object, **_kwargs: object) -> int:
        return 555

    monkeypatch.setattr(
        "miramedia.requests.sync.resolve_tmdb",
        _resolve_ok,
    )

    run_async(_provider(StubNative(), repository, client)._push_new(request))

    assert len(client.created) == 1
    assert repository.rows[request.id].seerr_request_id == 111
    assert repository.rows[request.id].status == RequestStatus.approved
    assert len(repository.actions) == 1
    assert repository.actions[0].acked_at is None

    pulled = request.model_copy(
        update={
            "status": RequestStatus.pending,
            "seerr_request_id": 111,
            "seerr_media_id": 222,
            "source": RequestSource.seerr,
        }
    )
    run_async(repository.upsert_seerr_request(pulled))

    assert repository.rows[request.id].status == RequestStatus.approved

    client.raise_on = None
    run_async(
        replay_pending_seerr_actions(repository, client, limit=1, seerr_request_id=111)
    )

    assert client.approved_ids == [111]
    assert repository.actions[0].acked_at is not None


def test_push_new_approves_after_persist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    request = _request(status=RequestStatus.approved, media_type=MediaType.movie)
    repository = StubRepository(rows={request.id: request})
    client = StubSeerrClient(
        create_result=SeerrRequest(
            request_id=111,
            media_id=222,
            media_type="movie",
            request_status=1,
            media_status=1,
            tmdb_id=555,
            imdb_id=None,
            seasons=[],
        )
    )

    async def _resolve_ok(*_args: object, **_kwargs: object) -> int:
        return 555

    original_link = repository.link_initial_seerr_request
    original_replay = replay_pending_seerr_actions

    async def _tracked_link(
        request_id: MediaRequestId,
        *,
        seerr_request_id: int,
        seerr_media_id: int,
    ) -> MediaRequest:
        calls.append("link_initial_seerr_request")
        return await original_link(
            request_id,
            seerr_request_id=seerr_request_id,
            seerr_media_id=seerr_media_id,
        )

    async def _tracked_replay(*args: object, **kwargs: object) -> int:
        calls.append("replay")
        return await original_replay(*args, **kwargs)  # type: ignore[arg-type]

    repository.link_initial_seerr_request = _tracked_link  # type: ignore[method-assign]
    monkeypatch.setattr(
        "miramedia.requests.sync.replay_pending_seerr_actions",
        _tracked_replay,
    )

    monkeypatch.setattr(
        "miramedia.requests.sync.resolve_tmdb",
        _resolve_ok,
    )

    run_async(_provider(StubNative(), repository, client)._push_new(request))

    assert calls.index("link_initial_seerr_request") < calls.index("replay")


def test_push_new_client_http_error_mid_push_is_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _request(status=RequestStatus.pending)
    repository = StubRepository(rows={request.id: request})
    client = StubSeerrClient(raise_on="create_request")

    async def _resolve_ok(*_args: object, **_kwargs: object) -> int:
        return 555

    monkeypatch.setattr(
        "miramedia.requests.sync.resolve_tmdb",
        _resolve_ok,
    )

    run_async(_provider(StubNative(), repository, client)._push_new(request))

    assert repository.update_calls == []


# ---------------------------------------------------------------------------
# client=None with stale Seerr link ids (Seerr disabled after link)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "id_field", "linked_id", "kind"),
    [
        ("approve_request", "seerr_request_id", 42, SeerrActionKind.approve),
        ("reject_request", "seerr_request_id", 42, SeerrActionKind.decline),
        ("mark_downloaded", "seerr_media_id", 99, SeerrActionKind.mark_available),
    ],
)
def test_change_of_linked_request_is_queued_while_seerr_is_off(
    method: str,
    id_field: str,
    linked_id: int,
    kind: SeerrActionKind,
) -> None:
    request_id = MediaRequestId(uuid.uuid4())
    row = _request(**{id_field: linked_id}).model_copy(update={"id": request_id})
    repository = StubRepository(rows={request_id: row})
    provider = _provider(StubNative(), repository, None)

    _invoke_write_through(provider, method, request_id)

    assert [action.kind for action in repository.actions] == [kind]
    assert repository.actions[0].acked_at is None

    client = StubSeerrClient()
    assert run_async(replay_pending_seerr_actions(repository, client)) == 1


def test_delete_of_linked_request_is_queued_while_seerr_is_off() -> None:
    request_id = MediaRequestId(uuid.uuid4())
    row = _request(seerr_request_id=55).model_copy(update={"id": request_id})
    repository = StubRepository(rows={request_id: row})
    provider = _provider(StubNative(), repository, None)

    run_async(provider.delete_request(request_id))
    assert [a.kind for a in repository.actions] == [SeerrActionKind.delete]

    client = StubSeerrClient()
    run_async(replay_pending_seerr_actions(repository, client))
    assert client.deleted_ids == [55]


# ---------------------------------------------------------------------------
# Session release before Seerr / external I/O
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "client_method", "id_field", "linked_id"),
    [
        ("approve_request", "approve", "seerr_request_id", 42),
        ("reject_request", "decline", "seerr_request_id", 42),
        ("mark_downloaded", "mark_media_available", "seerr_media_id", 99),
    ],
)
def test_write_through_releases_session_before_seerr_call(
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    client_method: str,
    id_field: str,
    linked_id: int,
) -> None:
    calls: list[str] = []
    request_id = MediaRequestId(uuid.uuid4())
    native_result = _request(**{id_field: linked_id}).model_copy(
        update={"id": request_id}
    )
    native = StubNative()
    if method == "approve_request":
        native.approve_result = native_result
    elif method == "reject_request":
        native.reject_result = native_result
    else:
        native.mark_downloaded_result = native_result

    client = StubSeerrClient()

    async def _release(_db: object) -> None:
        calls.append("release")

    original_client_method = getattr(client, client_method)

    async def _tracked_client_method(*args: object, **kwargs: object) -> None:
        calls.append(client_method)
        return await original_client_method(*args, **kwargs)

    monkeypatch.setattr(client, client_method, _tracked_client_method)
    monkeypatch.setattr(
        "miramedia.requests.backends.composite.release_session_before_external_io",
        _release,
    )

    provider = _provider(
        native, StubRepository(rows={request_id: native_result}), client
    )
    _invoke_write_through(provider, method, request_id)

    assert calls.index("release") < calls.index(client_method)


def test_delete_write_through_releases_session_before_seerr_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    request_id = MediaRequestId(uuid.uuid4())
    repository = StubRepository(
        rows={
            request_id: _request(seerr_request_id=55).model_copy(
                update={"id": request_id}
            )
        },
    )
    native = StubNative()
    client = StubSeerrClient()

    async def _release(_db: object) -> None:
        calls.append("release")

    original_delete = client.delete_request

    async def _tracked_delete(request_id: int) -> None:
        calls.append("delete_request")
        return await original_delete(request_id)

    monkeypatch.setattr(client, "delete_request", _tracked_delete)
    monkeypatch.setattr(
        "miramedia.requests.backends.composite.release_session_before_external_io",
        _release,
    )

    run_async(_provider(native, repository, client).delete_request(request_id))

    assert calls.index("release") < calls.index("delete_request")


def test_push_new_releases_session_before_resolve_tmdb_and_create_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    request = _request(status=RequestStatus.approved, media_type=MediaType.movie)
    repository = StubRepository(rows={request.id: request})
    client = StubSeerrClient(
        create_result=SeerrRequest(
            request_id=111,
            media_id=222,
            media_type="movie",
            request_status=1,
            media_status=1,
            tmdb_id=555,
            imdb_id=None,
            seasons=[],
        )
    )

    async def _release(_db: object) -> None:
        calls.append("release")

    async def _resolve_ok(*_args: object, **_kwargs: object) -> int:
        calls.append("resolve_tmdb")
        return 555

    original_create = client.create_request

    async def _tracked_create(
        media_type: str,
        tmdb_id: int,
        *,
        seasons: list[int] | None = None,
    ) -> SeerrRequest | None:
        calls.append("create_request")
        return await original_create(media_type, tmdb_id, seasons=seasons)

    monkeypatch.setattr(
        "miramedia.requests.backends.composite.release_session_before_external_io",
        _release,
    )
    monkeypatch.setattr(
        "miramedia.requests.sync.resolve_tmdb",
        _resolve_ok,
    )
    monkeypatch.setattr(client, "create_request", _tracked_create)

    run_async(_provider(StubNative(), repository, client)._push_new(request))

    assert calls.index("release") < calls.index("resolve_tmdb")
    assert calls[calls.index("resolve_tmdb") + 1] == "release"
    assert calls.index("release", calls.index("resolve_tmdb") + 1) < calls.index(
        "create_request"
    )
