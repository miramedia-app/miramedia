"""Behavioral tests for Seerr sync and native request service transitions."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import httpx2
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from miramedia.exceptions import ConflictError
from miramedia.requests.backends.abstract_request_provider import (
    AbstractRequestProvider,
)
from miramedia.requests.backends.seerr import (
    SEERR_MEDIA_AVAILABLE,
    SEERR_MEDIA_PARTIALLY_AVAILABLE,
    SEERR_REQ_APPROVED,
    SEERR_REQ_DECLINED,
    SEERR_REQ_PENDING,
    ResolvedTitleMetadata,
    SeerrClient,
    SeerrRequest,
    is_seerr_fallback_title,
)
from miramedia.requests.models import MediaRequest as OrmMediaRequest
from miramedia.requests.models import SeerrActionKind, SeerrRequestAction
from miramedia.requests.repository import ClaimedSeerrAction, RequestRepository
from miramedia.requests.schemas import (
    MediaRequest,
    MediaRequestCreate,
    MediaRequestId,
    MediaRequestUpdate,
    MediaType,
    RequestSource,
    RequestStatus,
)
from miramedia.requests.service import RequestService
from miramedia.requests.sync import (
    SeerrSyncService,
    map_seerr_status,
    replay_pending_seerr_actions,
)
from tests.fakes.repositories import FakeRequestRepository
from tests.fakes.scheduler import make_request
from tests.fakes.services import run_async

pytestmark = pytest.mark.usefixtures("free_request_locks")


@dataclass
class _SyncActionRow:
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
    attempt_count: int = 0


class SeerrSyncFakeRepository(FakeRequestRepository):
    """Extends the shared fake with durable outbound actions for push/reconcile."""

    def __init__(self) -> None:
        super().__init__()
        self.actions: list[_SyncActionRow] = []
        self.link_calls: list[tuple[MediaRequestId, int, int]] = []

    def _action_seq(self, request_id: MediaRequestId) -> int:
        existing = [a for a in self.actions if a.local_request_id == request_id]
        return max((a.sequence for a in existing), default=0) + 1

    @staticmethod
    def _initial_link_kind(status: RequestStatus) -> SeerrActionKind | None:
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
        self.link_calls.append((request_id, seerr_request_id, seerr_media_id))
        row = self.by_id[request_id]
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
            self.by_id[request_id] = row
            if row.seerr_request_id is not None:
                self.by_seerr_id[row.seerr_request_id] = row
        kind = self._initial_link_kind(row.status)
        if kind is not None and not any(
            a.local_request_id == request_id
            and a.seerr_request_id == seerr_request_id
            and a.kind == kind
            for a in self.actions
        ):
            self.actions.append(
                _SyncActionRow(
                    id=uuid.uuid4(),
                    local_request_id=request_id,
                    seerr_request_id=seerr_request_id,
                    seerr_media_id=seerr_media_id,
                    kind=kind,
                    sequence=self._action_seq(request_id),
                )
            )
        return self.by_id[request_id]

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

    async def confirm_delete_tombstones(self, _remote_ids: set[int]) -> int:
        return 0

    async def has_delete_tombstone(self, _seerr_request_id: int) -> bool:
        return False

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
        status = pending_status or request.status
        updated = request.model_copy(update={"status": status})
        return await super().upsert_seerr_request(updated)


def _seerr_request(
    *,
    request_id: int = 1,
    media_id: int = 10,
    media_type: str = "movie",
    request_status: int = SEERR_REQ_PENDING,
    media_status: int = 1,
    tmdb_id: int | None = 100,
    imdb_id: str | None = "tt1111111",
    seasons: list[int] | None = None,
    season_availability: dict[int, int] | None = None,
) -> SeerrRequest:
    return SeerrRequest(
        request_id=request_id,
        media_id=media_id,
        media_type=media_type,
        request_status=request_status,
        media_status=media_status,
        tmdb_id=tmdb_id,
        imdb_id=imdb_id,
        seasons=seasons or [],
        season_availability=season_availability or {},
    )


@dataclass
class FakeSeerrClient:
    requests: list[SeerrRequest] = field(default_factory=list)
    title_imdb: dict[tuple[str, int], tuple[str, str | None]] = field(
        default_factory=dict
    )
    title_imdb_raises: Exception | None = None
    create_results: dict[int, SeerrRequest | None] = field(default_factory=dict)
    create_raises: dict[int, Exception] = field(default_factory=dict)
    approve_raises: Exception | None = None
    find_tmdb: dict[str, tuple[int, str] | None] = field(default_factory=dict)
    created: list[tuple[str, int, list[int] | None]] = field(default_factory=list)
    approved_ids: list[int] = field(default_factory=list)
    declined_ids: list[int] = field(default_factory=list)
    call_log: list[str] = field(default_factory=list)
    tv_season_availability: dict[int, dict[int, int] | None] = field(
        default_factory=dict
    )
    tv_season_raises: dict[int, Exception] = field(default_factory=dict)
    tv_lookup_calls: list[int] = field(default_factory=list)
    session_releases_before_tv_lookup: list[str] = field(default_factory=list)
    gone_ids: set[int] = field(default_factory=set)
    _create_seq: int = 0

    async def request_is_gone(self, request_id: int) -> bool:
        return request_id in self.gone_ids

    async def iter_requests(self) -> list[SeerrRequest]:
        return list(self.requests)

    async def resolve_title_imdb(
        self, media_type: str, tmdb_id: int
    ) -> tuple[str, str | None]:
        if self.title_imdb_raises is not None:
            raise self.title_imdb_raises
        return self.title_imdb.get(
            (media_type, tmdb_id), (f"{media_type} {tmdb_id}", None)
        )

    async def resolve_title_metadata(
        self, media_type: str, tmdb_id: int
    ) -> ResolvedTitleMetadata:
        title, imdb_id = await self.resolve_title_imdb(media_type, tmdb_id)
        return ResolvedTitleMetadata(
            title=title,
            imdb_id=imdb_id,
            is_fallback=is_seerr_fallback_title(media_type, tmdb_id, title),
        )

    async def find_tmdb_by_imdb(self, imdb_id: str) -> tuple[int, str] | None:
        return self.find_tmdb.get(imdb_id)

    async def create_request(
        self,
        media_type: str,
        tmdb_id: int,
        *,
        seasons: list[int] | None = None,
    ) -> SeerrRequest | None:
        self.call_log.append("create_request")
        self.created.append((media_type, tmdb_id, seasons))
        self._create_seq += 1
        if self._create_seq in self.create_raises:
            raise self.create_raises[self._create_seq]
        if self._create_seq in self.create_results:
            return self.create_results[self._create_seq]
        return SeerrRequest(
            request_id=9000 + self._create_seq,
            media_id=8000 + self._create_seq,
            media_type=media_type,
            request_status=SEERR_REQ_PENDING,
            media_status=1,
            tmdb_id=tmdb_id,
            imdb_id=None,
            seasons=seasons or [],
        )

    async def approve(self, request_id: int) -> None:
        self.call_log.append("approve")
        if self.approve_raises is not None:
            raise self.approve_raises
        self.approved_ids.append(request_id)

    async def decline(self, request_id: int) -> None:
        self.declined_ids.append(request_id)

    async def get_tv_season_availability(self, tmdb_id: int) -> dict[int, int] | None:
        self.tv_lookup_calls.append(tmdb_id)
        if tmdb_id in self.tv_season_raises:
            return None
        if tmdb_id in self.tv_season_availability:
            return self.tv_season_availability[tmdb_id]
        return {}


# ---------------------------------------------------------------------------
# map_seerr_status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("request_status", "media_status", "expected"),
    [
        (SEERR_REQ_PENDING, SEERR_MEDIA_AVAILABLE, RequestStatus.downloaded),
        (SEERR_REQ_APPROVED, SEERR_MEDIA_PARTIALLY_AVAILABLE, RequestStatus.downloaded),
        (SEERR_REQ_DECLINED, 1, RequestStatus.rejected),
        (SEERR_REQ_APPROVED, 1, RequestStatus.approved),
        (SEERR_REQ_PENDING, 1, RequestStatus.pending),
        (99, 1, RequestStatus.pending),  # unknown → pending default
    ],
)
def test_map_seerr_status_branches(
    request_status: int, media_status: int, expected: RequestStatus
) -> None:
    req = _seerr_request(request_status=request_status, media_status=media_status)
    assert map_seerr_status(req) == expected


def test_map_seerr_status_media_available_beats_declined() -> None:
    """Media availability takes precedence over request declined."""
    req = _seerr_request(
        request_status=SEERR_REQ_DECLINED,
        media_status=SEERR_MEDIA_AVAILABLE,
    )
    assert map_seerr_status(req) == RequestStatus.downloaded


def _raw_seerr_request_payload(
    *,
    request_id: int = 1,
    media_id: int = 10,
    media_type: str = "tv",
    request_status: int = SEERR_REQ_APPROVED,
    media_status: int = SEERR_MEDIA_PARTIALLY_AVAILABLE,
    tmdb_id: int = 500,
    requested_seasons: list[dict] | None = None,
    media_seasons: list | None = None,
) -> dict:
    return {
        "id": request_id,
        "type": media_type,
        "status": request_status,
        "seasons": requested_seasons or [],
        "media": {
            "id": media_id,
            "mediaType": media_type,
            "status": media_status,
            "tmdbId": tmdb_id,
            "imdbId": "tt9999999",
            "seasons": media_seasons if media_seasons is not None else [],
        },
    }


@pytest.mark.parametrize(
    ("payload_kwargs", "expected"),
    [
        pytest.param(
            {
                "media_type": "movie",
                "media_status": SEERR_MEDIA_PARTIALLY_AVAILABLE,
                "requested_seasons": [{"seasonNumber": 1, "status": 1}],
                "media_seasons": [{"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE}],
            },
            RequestStatus.downloaded,
            id="movie_partial_unchanged",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": SEERR_MEDIA_PARTIALLY_AVAILABLE,
                "requested_seasons": [],
                "media_seasons": [{"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE}],
            },
            RequestStatus.downloaded,
            id="tv_no_requested_seasons_whole_show",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": SEERR_MEDIA_AVAILABLE,
                "requested_seasons": [{"seasonNumber": 2, "status": 1}],
                "media_seasons": [{"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE}],
            },
            RequestStatus.downloaded,
            id="tv_aggregate_full",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": SEERR_MEDIA_PARTIALLY_AVAILABLE,
                "requested_seasons": [{"seasonNumber": 1}, {"seasonNumber": 2}],
                "media_seasons": [
                    {"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE},
                    {"seasonNumber": 2, "status": SEERR_MEDIA_AVAILABLE},
                ],
            },
            RequestStatus.downloaded,
            id="tv_partial_all_requested_available",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": SEERR_MEDIA_PARTIALLY_AVAILABLE,
                "request_status": SEERR_REQ_APPROVED,
                "requested_seasons": [{"seasonNumber": 2, "status": 1}],
                "media_seasons": [
                    {"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE},
                    {"seasonNumber": 2, "status": 3},
                ],
            },
            RequestStatus.approved,
            id="tv_partial_season2_processing",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": SEERR_MEDIA_PARTIALLY_AVAILABLE,
                "request_status": SEERR_REQ_DECLINED,
                "requested_seasons": [{"seasonNumber": 2}],
                "media_seasons": [{"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE}],
            },
            RequestStatus.rejected,
            id="tv_partial_declined_fallback",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": 1,
                "request_status": SEERR_REQ_APPROVED,
                "requested_seasons": [{"seasonNumber": 2}],
                "media_seasons": [],
            },
            RequestStatus.approved,
            id="tv_non_aggregate_moderation",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": SEERR_MEDIA_PARTIALLY_AVAILABLE,
                "requested_seasons": [{"seasonNumber": 0}],
                "media_seasons": [{"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE}],
            },
            RequestStatus.approved,
            id="tv_season_zero_requires_evidence",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": SEERR_MEDIA_PARTIALLY_AVAILABLE,
                "requested_seasons": [{"seasonNumber": 2}, {"seasonNumber": 2}],
                "media_seasons": [{"seasonNumber": 2, "status": SEERR_MEDIA_AVAILABLE}],
            },
            RequestStatus.downloaded,
            id="tv_duplicate_requested_numbers",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": SEERR_MEDIA_PARTIALLY_AVAILABLE,
                "requested_seasons": [
                    {"seasonNumber": 2, "status": SEERR_MEDIA_AVAILABLE}
                ],
                "media_seasons": [
                    {"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE},
                    {"seasonNumber": 2, "status": 3},
                ],
            },
            RequestStatus.approved,
            id="ignore_request_moderation_status_domain",
        ),
        pytest.param(
            {
                "media_type": "tv",
                "media_status": SEERR_MEDIA_PARTIALLY_AVAILABLE,
                "requested_seasons": [{"seasonNumber": 2}],
                "media_seasons": [
                    {"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE},
                    {"seasonNumber": 2, "status": 5},
                    {"seasonNumber": 2, "status": 3},
                ],
            },
            RequestStatus.approved,
            id="conflicting_duplicate_media_season",
        ),
    ],
)
def test_requested_season_mapping(
    payload_kwargs: dict, expected: RequestStatus
) -> None:
    raw = _raw_seerr_request_payload(**payload_kwargs)
    parsed = SeerrClient._parse_request(raw)
    assert parsed is not None
    assert map_seerr_status(parsed) == expected


def test_requested_season_mapping_malformed_media_seasons() -> None:
    raw = _raw_seerr_request_payload(
        requested_seasons=[{"seasonNumber": 2}],
        media_seasons=[
            {"seasonNumber": True, "status": 5},
            {"seasonNumber": "2", "status": 5},
            {"seasonNumber": 2, "status": True},
        ],
    )
    parsed = SeerrClient._parse_request(raw)
    assert parsed is not None
    assert parsed.season_availability == {}
    assert map_seerr_status(parsed) == RequestStatus.approved


@pytest.mark.anyio
async def test_requested_season_get_tv_normalizes_media_info() -> None:
    client = SeerrClient("http://seerr.test", "key")

    async def _fake_get(path: str, **_params: object) -> dict:
        assert path == "/tv/123"
        return {
            "mediaInfo": {
                "seasons": [
                    {"seasonNumber": 2, "status": SEERR_MEDIA_AVAILABLE},
                    {"seasonNumber": True, "status": 5},
                ]
            }
        }

    client._get = _fake_get  # type: ignore[method-assign]
    result = await client.get_tv_season_availability(123)
    assert result == {2: SEERR_MEDIA_AVAILABLE}


@pytest.mark.anyio
async def test_requested_season_get_tv_http_error_returns_none() -> None:
    client = SeerrClient("http://seerr.test", "key")

    async def _boom(_path: str, **_params: object) -> dict:
        msg = "timeout"
        raise httpx2.HTTPError(msg)

    client._get = _boom  # type: ignore[method-assign]
    assert await client.get_tv_season_availability(123) is None


def test_requested_season_detail_lookup_cache() -> None:
    repo = SeerrSyncFakeRepository()
    shared_tmdb = 700
    req_a = _seerr_request(
        request_id=1,
        media_id=11,
        media_type="tv",
        request_status=SEERR_REQ_APPROVED,
        media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
        tmdb_id=shared_tmdb,
        imdb_id="tt700",
        seasons=[2],
        season_availability={1: SEERR_MEDIA_AVAILABLE},
    )
    req_b = _seerr_request(
        request_id=2,
        media_id=12,
        media_type="tv",
        request_status=SEERR_REQ_APPROVED,
        media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
        tmdb_id=shared_tmdb,
        imdb_id="tt700",
        seasons=[2],
        season_availability={1: SEERR_MEDIA_AVAILABLE},
    )
    req_other = _seerr_request(
        request_id=3,
        media_id=13,
        media_type="tv",
        request_status=SEERR_REQ_APPROVED,
        media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
        tmdb_id=701,
        imdb_id="tt701",
        seasons=[1],
        season_availability={},
    )
    client = FakeSeerrClient(
        requests=[req_a, req_b, req_other],
        title_imdb={
            ("tv", shared_tmdb): ("Show A", "tt700"),
            ("tv", 701): ("Show B", "tt701"),
        },
        tv_season_availability={
            shared_tmdb: {2: SEERR_MEDIA_AVAILABLE},
            701: {1: SEERR_MEDIA_AVAILABLE},
        },
    )
    synced = run_async(SeerrSyncService(repo, client).pull())

    assert synced == 3
    assert client.tv_lookup_calls == [shared_tmdb, 701]
    assert repo.by_seerr_id[1].status == RequestStatus.downloaded
    assert repo.by_seerr_id[2].status == RequestStatus.downloaded
    assert repo.by_seerr_id[3].status == RequestStatus.downloaded


def test_requested_season_detail_lookup_failure() -> None:
    repo = SeerrSyncFakeRepository()
    sr = _seerr_request(
        request_id=5,
        media_type="tv",
        request_status=SEERR_REQ_APPROVED,
        media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
        tmdb_id=800,
        imdb_id="tt800",
        seasons=[2],
        season_availability={1: SEERR_MEDIA_AVAILABLE},
    )
    client = FakeSeerrClient(
        requests=[sr],
        title_imdb={("tv", 800): ("Show", "tt800")},
        tv_season_raises={800: httpx2.HTTPError("fail")},
    )
    run_async(SeerrSyncService(repo, client).pull())
    assert client.tv_lookup_calls == [800]
    assert repo.by_seerr_id[5].status == RequestStatus.approved

    client.tv_lookup_calls.clear()
    client.tv_season_raises.clear()
    client.tv_season_availability[800] = {2: SEERR_MEDIA_AVAILABLE}
    run_async(SeerrSyncService(repo, client).pull())
    assert client.tv_lookup_calls == [800]
    assert repo.by_seerr_id[5].status == RequestStatus.downloaded


def test_requested_season_detail_lookup_skips_legacy_cases() -> None:
    repo = SeerrSyncFakeRepository()
    movie = _seerr_request(
        request_id=10,
        media_type="movie",
        media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
    )
    tv_full = _seerr_request(
        request_id=11,
        media_type="tv",
        media_status=SEERR_MEDIA_AVAILABLE,
        seasons=[2],
        tmdb_id=900,
        season_availability={1: SEERR_MEDIA_AVAILABLE},
    )
    tv_complete_list = _seerr_request(
        request_id=12,
        media_type="tv",
        media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
        tmdb_id=901,
        seasons=[2],
        season_availability={
            1: SEERR_MEDIA_AVAILABLE,
            2: SEERR_MEDIA_AVAILABLE,
        },
    )

    async def _boom(_tmdb_id: int) -> dict[int, int] | None:
        msg = "should not fetch"
        raise AssertionError(msg)

    client = FakeSeerrClient(requests=[movie, tv_full, tv_complete_list])
    client.get_tv_season_availability = _boom  # type: ignore[method-assign]
    run_async(SeerrSyncService(repo, client).pull())
    assert repo.by_seerr_id[10].status == RequestStatus.downloaded
    assert repo.by_seerr_id[11].status == RequestStatus.downloaded
    assert repo.by_seerr_id[12].status == RequestStatus.downloaded


@pytest.mark.anyio
async def test_requested_season_get_tv_malformed_top_level_returns_none() -> None:
    client = SeerrClient("http://seerr.test", "key")

    async def _list_response(_path: str, **_params: object) -> dict:
        return []

    client._get = _list_response  # type: ignore[method-assign,assignment]
    assert await client.get_tv_season_availability(123) is None


@pytest.mark.anyio
async def test_requested_season_get_tv_json_decode_returns_none() -> None:
    client = SeerrClient("http://seerr.test", "key")

    async def _bad_json(_path: str, **_params: object) -> dict:
        msg = "invalid json"
        raise ValueError(msg)

    client._get = _bad_json  # type: ignore[method-assign]
    assert await client.get_tv_season_availability(123) is None


def test_requested_season_malformed_detail_lookup_cached_and_persists() -> None:
    shared_tmdb = 600
    seerr = SeerrClient("http://seerr.test", "key")

    async def _malformed_tv_detail(path: str, **_params: object) -> dict:
        if path == f"/tv/{shared_tmdb}":
            return []
        msg = "unexpected path"
        raise AssertionError(msg)

    seerr._get = _malformed_tv_detail  # type: ignore[method-assign]

    class DetailClient(FakeSeerrClient):
        async def get_tv_season_availability(
            self, tmdb_id: int
        ) -> dict[int, int] | None:
            self.tv_lookup_calls.append(tmdb_id)
            return await seerr.get_tv_season_availability(tmdb_id)

    repo = SeerrSyncFakeRepository()
    for request_id in (1, 2):
        repo.seed(
            MediaRequest(
                id=MediaRequestId(uuid.uuid4()),
                media_type=MediaType.show,
                title="Series",
                external_id="tt600",
                imdb_id="tt600",
                status=RequestStatus.downloaded,
                source=RequestSource.seerr,
                tmdb_id=shared_tmdb,
                seerr_request_id=request_id,
                seerr_media_id=request_id,
                season_numbers=[2],
            )
        )
    requests = [
        _seerr_request(
            request_id=1,
            media_id=1,
            media_type="tv",
            request_status=SEERR_REQ_APPROVED,
            media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
            tmdb_id=shared_tmdb,
            imdb_id="tt600",
            seasons=[2],
            season_availability={1: SEERR_MEDIA_AVAILABLE},
        ),
        _seerr_request(
            request_id=2,
            media_id=2,
            media_type="tv",
            request_status=SEERR_REQ_APPROVED,
            media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
            tmdb_id=shared_tmdb,
            imdb_id="tt600",
            seasons=[2],
            season_availability={1: SEERR_MEDIA_AVAILABLE},
        ),
    ]
    client = DetailClient(requests=requests)
    synced = run_async(SeerrSyncService(repo, client).pull())

    assert synced == 2
    assert client.tv_lookup_calls == [shared_tmdb]
    assert repo.by_seerr_id[1].status == RequestStatus.approved
    assert repo.by_seerr_id[2].status == RequestStatus.approved


def test_requested_season_detail_lookup_session_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = SimpleNamespace(in_transaction=False)

    async def _track_release(_db: object) -> None:
        db.in_transaction = False  # type: ignore[attr-defined]

    class TrackingRepo(SeerrSyncFakeRepository):
        async def get_by_seerr_request_id(
            self, seerr_request_id: int
        ) -> MediaRequest | None:
            db.in_transaction = True
            return await super().get_by_seerr_request_id(seerr_request_id)

    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io",
        _track_release,
    )
    repo = TrackingRepo()
    repo.db = db  # type: ignore[assignment]
    sr = _seerr_request(
        request_id=20,
        media_type="tv",
        media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
        tmdb_id=950,
        imdb_id="tt950",
        seasons=[2],
        season_availability={1: SEERR_MEDIA_AVAILABLE},
    )
    detail_entered_in_transaction: list[bool] = []

    class DetailClient(FakeSeerrClient):
        async def get_tv_season_availability(
            self, tmdb_id: int
        ) -> dict[int, int] | None:
            detail_entered_in_transaction.append(db.in_transaction)
            self.tv_lookup_calls.append(tmdb_id)
            return {2: SEERR_MEDIA_AVAILABLE}

    client = DetailClient(requests=[sr])
    service = SeerrSyncService(repo, client)
    metadata_cache = {
        ("tv", 950): ResolvedTitleMetadata(
            title="Show", imdb_id="tt950", is_fallback=False
        )
    }
    run_async(service._upsert_one(sr, metadata_cache, {}))

    assert detail_entered_in_transaction == [False]
    assert client.tv_lookup_calls == [950]
    assert repo.by_seerr_id[20].status == RequestStatus.downloaded


def test_requested_season_pull_keeps_unavailable_season_active() -> None:
    raw = _raw_seerr_request_payload(
        request_id=30,
        media_id=30,
        tmdb_id=1000,
        request_status=SEERR_REQ_APPROVED,
        media_status=SEERR_MEDIA_PARTIALLY_AVAILABLE,
        requested_seasons=[{"seasonNumber": 2, "status": 1}],
        media_seasons=[{"seasonNumber": 1, "status": SEERR_MEDIA_AVAILABLE}],
    )
    parsed = SeerrClient._parse_request(raw)
    assert parsed is not None
    repo = SeerrSyncFakeRepository()
    client = FakeSeerrClient(
        requests=[parsed],
        title_imdb={("tv", 1000): ("Series", "tt1000")},
    )
    run_async(SeerrSyncService(repo, client).pull())
    row = repo.by_seerr_id[30]
    assert row.status == RequestStatus.approved
    assert row.season_numbers == [2]

    stale_id = MediaRequestId(uuid.uuid4())
    repo.seed(
        MediaRequest(
            id=stale_id,
            media_type=MediaType.show,
            title="Series",
            external_id="tt1000",
            imdb_id="tt1000",
            status=RequestStatus.downloaded,
            source=RequestSource.seerr,
            tmdb_id=1000,
            seerr_request_id=30,
            seerr_media_id=30,
            season_numbers=[2],
        )
    )
    run_async(SeerrSyncService(repo, client).pull())
    assert repo.by_seerr_id[30].status == RequestStatus.approved

    client.tv_season_availability[1000] = {2: SEERR_MEDIA_AVAILABLE}
    run_async(SeerrSyncService(repo, client).pull())
    assert repo.by_seerr_id[30].status == RequestStatus.downloaded
    assert repo.by_seerr_id[30].season_numbers == [2]


# ---------------------------------------------------------------------------
# pull / _upsert_one
# ---------------------------------------------------------------------------


def test_pull_creates_new_request_with_mapped_status() -> None:
    repo = SeerrSyncFakeRepository()
    client = FakeSeerrClient(
        requests=[
            _seerr_request(
                request_id=42,
                media_id=7,
                request_status=SEERR_REQ_APPROVED,
                imdb_id="tt2222222",
                tmdb_id=555,
            )
        ],
        title_imdb={("movie", 555): ("Synced Movie", "tt2222222")},
    )
    synced = run_async(SeerrSyncService(repo, client).pull())

    assert synced == 1
    assert len(repo.upsert_calls) == 1
    row = repo.by_seerr_id[42]
    assert row.title == "Synced Movie"
    assert row.status == RequestStatus.approved
    assert row.source == RequestSource.seerr
    assert row.external_id == "tt2222222"
    assert row.tmdb_id == 555
    assert row.seerr_media_id == 7


def test_pull_updates_existing_by_seerr_request_id_without_duplicating() -> None:
    existing_id = MediaRequestId(uuid.uuid4())
    repo = SeerrSyncFakeRepository()
    repo.seed(
        MediaRequest(
            id=existing_id,
            media_type=MediaType.movie,
            title="Old Title",
            external_id="tt2222222",
            imdb_id="tt2222222",
            status=RequestStatus.pending,
            source=RequestSource.seerr,
            tmdb_id=555,
            seerr_request_id=42,
            seerr_media_id=7,
        )
    )
    client = FakeSeerrClient(
        requests=[
            _seerr_request(
                request_id=42,
                media_id=7,
                request_status=SEERR_REQ_APPROVED,
                media_status=SEERR_MEDIA_AVAILABLE,
                imdb_id="tt2222222",
                tmdb_id=555,
            )
        ],
        title_imdb={("movie", 555): ("New Title", "tt2222222")},
    )

    synced = run_async(SeerrSyncService(repo, client).pull())

    assert synced == 1
    assert len(repo.by_id) == 1
    assert len(repo.by_seerr_id) == 1
    row = repo.by_seerr_id[42]
    assert row.id == existing_id
    assert row.title == "Old Title"
    assert row.status == RequestStatus.downloaded


def test_pull_exception_on_one_request_does_not_abort_batch() -> None:
    """Current behavior: per-item exceptions are isolated; remaining still sync."""
    repo = SeerrSyncFakeRepository()
    good = _seerr_request(request_id=2, tmdb_id=200, imdb_id="tt200")
    bad = _seerr_request(request_id=1, tmdb_id=100, imdb_id=None)
    client = FakeSeerrClient(
        requests=[bad, good],
        title_imdb={("movie", 200): ("Good Movie", "tt200")},
    )

    async def _boom(
        media_type: str,  # noqa: ARG001 — matches SeerrClient signature
        tmdb_id: int,
    ) -> tuple[str, str | None]:
        if tmdb_id == 100:
            msg = "title lookup exploded"
            raise RuntimeError(msg)
        return ("Good Movie", "tt200")

    client.resolve_title_imdb = _boom  # type: ignore[method-assign]

    synced = run_async(SeerrSyncService(repo, client).pull())

    assert synced == 1
    assert 2 in repo.by_seerr_id
    assert 1 not in repo.by_seerr_id


def test_pull_failed_title_lookup_still_upserts_with_fallback_title() -> None:
    """resolve_title_imdb HTTP-style fallback does not skip the mirror write."""
    repo = SeerrSyncFakeRepository()
    client = FakeSeerrClient(
        requests=[_seerr_request(request_id=9, tmdb_id=999, imdb_id=None)],
        # default FakeSeerrClient fallback: ("movie 999", None)
    )

    synced = run_async(SeerrSyncService(repo, client).pull())

    assert synced == 1
    row = repo.by_seerr_id[9]
    assert row.title == "movie 999"
    assert row.external_id == ""
    assert row.imdb_id is None


# ---------------------------------------------------------------------------
# pull into the real repository: which side owns which field
# ---------------------------------------------------------------------------


class _AsyncSession:
    """The async calls that the repository uses, over a sync SQLite session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, instance: object) -> None:
        self._session.add(instance)

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if "pg_advisory_xact_lock" in str(statement):
            return None
        return self._session.execute(statement, params)

    async def scalar(self, statement: Any) -> Any:
        return self._session.scalar(statement)

    async def commit(self) -> None:
        self._session.commit()

    async def close(self) -> None:
        self._session.close()


@pytest.fixture
def request_repository(tmp_path: Path) -> Generator[RequestRepository]:
    from miramedia.auth.db import OAuthAccount, User

    engine = create_engine(f"sqlite:///{tmp_path / 'requests.sqlite'}")
    OrmMediaRequest.metadata.create_all(
        engine,
        tables=[
            model.__table__
            for model in (OrmMediaRequest, SeerrRequestAction, User, OAuthAccount)
        ],
    )
    with Session(engine, expire_on_commit=False, autoflush=False) as session:
        yield RequestRepository(_AsyncSession(session))  # type: ignore[arg-type]
    engine.dispose()


def _linked_request(**overrides: Any) -> MediaRequest:
    return MediaRequest(
        **{
            "media_type": MediaType.movie,
            "title": "The Circus",
            "external_id": "28978",
            "metadata_provider": "tmdb",
            "status": RequestStatus.approved,
            "tmdb_id": 28978,
            "seerr_request_id": 42,
            "seerr_media_id": 7,
            **overrides,
        }
    )


def _circus_in_seerr(**overrides: Any) -> FakeSeerrClient:
    return FakeSeerrClient(
        requests=[
            _seerr_request(
                **{
                    "request_id": 42,
                    "media_id": 7,
                    "request_status": SEERR_REQ_APPROVED,
                    "tmdb_id": 28978,
                    "imdb_id": "tt0018773",
                    **overrides,
                }
            )
        ],
        title_imdb={("movie", 28978): ("The Circus", "tt0018773")},
    )


def test_pull_starts_the_download_of_an_approved_request_once(
    request_repository: RequestRepository,
) -> None:
    async def run() -> list[RequestStatus]:
        sync = SeerrSyncService(request_repository, _circus_in_seerr())  # type: ignore[arg-type]
        seen: list[RequestStatus] = []
        for _ in range(3):
            await sync.pull()
            # The fulfillment task searches only for rows that are "approved".
            for row in await request_repository.get_approved_not_downloaded():
                seen.append(row.status)
                await request_repository.update_request(
                    row.id, status=RequestStatus.downloading
                )
        return seen

    assert run_async(run()) == [
        RequestStatus.approved,
        RequestStatus.downloading,
        RequestStatus.downloading,
    ]


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ({"media_status": SEERR_MEDIA_AVAILABLE}, RequestStatus.downloaded),
        ({"request_status": SEERR_REQ_DECLINED}, RequestStatus.rejected),
    ],
    ids=["available", "declined"],
)
def test_pull_still_ends_a_running_download(
    request_repository: RequestRepository,
    remote: dict[str, int],
    expected: RequestStatus,
) -> None:
    async def run() -> MediaRequest:
        stored = await request_repository.save_request(
            _linked_request(status=RequestStatus.downloading)
        )
        await SeerrSyncService(
            request_repository,
            _circus_in_seerr(**remote),  # type: ignore[arg-type]
        ).pull()
        return await request_repository.get_request(stored.id)

    assert run_async(run()).status == expected


@pytest.mark.parametrize(
    ("provider", "stored_id", "expected_id"),
    [
        ("tmdb", "28978", "28978"),
        ("tvdb", "1234", "1234"),
        ("native", "tt0000001", "tt0018773"),
        ("", "", "tt0018773"),
    ],
)
def test_pull_keeps_the_external_id_of_its_metadata_provider(
    request_repository: RequestRepository,
    provider: str,
    stored_id: str,
    expected_id: str,
) -> None:
    async def run() -> MediaRequest:
        stored = await request_repository.save_request(
            _linked_request(metadata_provider=provider, external_id=stored_id)
        )
        await SeerrSyncService(request_repository, _circus_in_seerr()).pull()  # type: ignore[arg-type]
        return await request_repository.get_request(stored.id)

    row = run_async(run())

    assert (row.metadata_provider, row.external_id) == (provider, expected_id)
    assert row.imdb_id == "tt0018773"


def test_pull_stores_all_seasons_of_a_request() -> None:
    repo = SeerrSyncFakeRepository()
    client = FakeSeerrClient(
        requests=[_seerr_request(request_id=1, media_type="tv", seasons=[3, 1])]
    )

    run_async(SeerrSyncService(repo, client).pull())  # type: ignore[arg-type]

    assert repo.by_seerr_id[1].season_numbers == [1, 3]


def test_pull_deletes_only_the_copies_that_seerr_confirms_as_gone(
    request_repository: RequestRepository,
) -> None:
    async def run() -> set[int | None]:
        for seerr_id, overrides in (
            (1, {}),
            (2, {}),
            (3, {"requested_by_id": uuid.uuid4()}),
            (4, {}),
        ):
            await request_repository.save_request(
                _linked_request(
                    id=MediaRequestId(uuid.uuid4()),
                    seerr_request_id=seerr_id,
                    source=RequestSource.seerr,
                    **overrides,
                )
            )
        client = _circus_in_seerr(request_id=1)
        # The list can miss request 4, but Seerr still has it.
        client.gone_ids = {2, 3}
        await SeerrSyncService(request_repository, client).pull()  # type: ignore[arg-type]
        rows = await request_repository.get_requests()
        return {row.seerr_request_id for row in rows}

    assert run_async(run()) == {1, 3, 4}


# ---------------------------------------------------------------------------
# push
# ---------------------------------------------------------------------------


def test_push_sends_only_unsynced_native_with_resolvable_tmdb() -> None:
    repo = SeerrSyncFakeRepository()
    should_push = make_request(
        title="Push Me",
        status=RequestStatus.approved,
        external_id="tt3333333",
        imdb_id="tt3333333",
    )
    should_push = should_push.model_copy(
        update={"source": RequestSource.native, "tmdb_id": 333}
    )
    already_synced = make_request(
        title="Synced",
        status=RequestStatus.approved,
        external_id="tt4444444",
    ).model_copy(
        update={
            "source": RequestSource.native,
            "tmdb_id": 444,
            "seerr_request_id": 50,
        }
    )
    rejected = make_request(
        title="Rejected",
        status=RequestStatus.rejected,
        external_id="tt5555555",
    ).model_copy(update={"source": RequestSource.native, "tmdb_id": 555})
    unresolvable = make_request(
        title="No TMDB",
        status=RequestStatus.pending,
        external_id="xyz",
        imdb_id=None,
        metadata_provider="native",
    ).model_copy(update={"source": RequestSource.native, "tmdb_id": None})

    for row in (should_push, already_synced, rejected, unresolvable):
        repo.seed(row)

    client = FakeSeerrClient()
    pushed = run_async(SeerrSyncService(repo, client).push())

    assert pushed == 1
    assert client.created == [("movie", 333, None)]
    assert client.approved_ids == [9001]
    updated = repo.by_id[should_push.id]
    assert updated.seerr_request_id == 9001
    assert updated.seerr_media_id == 8001


def test_push_client_http_error_isolates_remaining_requests() -> None:
    """Current behavior: httpx2.HTTPError on one item does not abort the batch."""
    repo = SeerrSyncFakeRepository()
    first = make_request(title="First", external_id="tt1111111", imdb_id="tt1111111")
    first = first.model_copy(
        update={
            "source": RequestSource.native,
            "tmdb_id": 111,
            "status": RequestStatus.pending,
        }
    )
    second = make_request(title="Second", external_id="tt2222222", imdb_id="tt2222222")
    second = second.model_copy(
        update={
            "source": RequestSource.native,
            "tmdb_id": 222,
            "status": RequestStatus.pending,
        }
    )
    # Stable iteration order via insertion
    repo.seed(first)
    repo.seed(second)

    client = FakeSeerrClient(
        create_raises={
            1: httpx2.HTTPError("upstream failed"),
        }
    )
    pushed = run_async(SeerrSyncService(repo, client).push())

    assert pushed == 1
    assert len(client.created) == 2
    assert repo.by_id[first.id].seerr_request_id is None
    assert repo.by_id[second.id].seerr_request_id == 9002


def test_push_happy_path_persists_link_before_approve() -> None:
    """Create succeeds, approve succeeds — link persisted, push returns 1."""
    repo = SeerrSyncFakeRepository()
    row = make_request(
        title="Happy",
        status=RequestStatus.approved,
        external_id="tt1111111",
        imdb_id="tt1111111",
    ).model_copy(update={"source": RequestSource.native, "tmdb_id": 111})
    repo.seed(row)

    client = FakeSeerrClient()
    pushed = run_async(SeerrSyncService(repo, client).push())

    assert pushed == 1
    assert client.call_log == ["create_request", "approve"]
    assert repo.link_calls == [(row.id, 9001, 8001)]
    assert len(repo.actions) == 1
    assert repo.by_id[row.id].seerr_request_id == 9001
    assert client.approved_ids == [9001]


def test_push_persists_link_when_approve_fails() -> None:
    """Approve HTTPError after create — link already written, push does not re-raise."""
    repo = SeerrSyncFakeRepository()
    row = make_request(
        title="Approve Fails",
        status=RequestStatus.approved,
        external_id="tt2222222",
        imdb_id="tt2222222",
    ).model_copy(update={"source": RequestSource.native, "tmdb_id": 222})
    repo.seed(row)

    client = FakeSeerrClient(approve_raises=httpx2.HTTPError("approve failed"))
    pushed = run_async(SeerrSyncService(repo, client).push())

    assert pushed == 1
    assert client.call_log == ["create_request", "approve"]
    assert repo.link_calls == [(row.id, 9001, 8001)]
    assert len(repo.actions) == 1
    assert repo.actions[0].acked_at is None
    assert repo.by_id[row.id].seerr_request_id == 9001
    assert client.approved_ids == []


def test_push_does_not_duplicate_create_after_approve_failure() -> None:
    """Linked row is excluded from the next push cycle — create called exactly once."""
    repo = SeerrSyncFakeRepository()
    row = make_request(
        title="No Duplicate",
        status=RequestStatus.approved,
        external_id="tt3333333",
        imdb_id="tt3333333",
    ).model_copy(update={"source": RequestSource.native, "tmdb_id": 333})
    repo.seed(row)

    client = FakeSeerrClient(approve_raises=httpx2.HTTPError("approve failed"))
    first = run_async(SeerrSyncService(repo, client).push())
    second = run_async(SeerrSyncService(repo, client).push())

    assert first == 1
    assert second == 0
    assert len(client.created) == 1
    assert repo.by_id[row.id].seerr_request_id == 9001


def test_push_initial_create_replay_heals_after_approve_failure_and_pull(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "miramedia.requests.repository.SEERR_ACTION_RETRY_BASE_SECONDS",
        0,
    )
    repo = SeerrSyncFakeRepository()
    row = make_request(
        title="Replay Heal",
        status=RequestStatus.approved,
        external_id="tt5555555",
        imdb_id="tt5555555",
    ).model_copy(update={"source": RequestSource.native, "tmdb_id": 555})
    repo.seed(row)

    client = FakeSeerrClient(approve_raises=httpx2.HTTPError("approve failed"))
    pushed = run_async(SeerrSyncService(repo, client).push())

    assert pushed == 1
    assert repo.by_id[row.id].seerr_request_id == 9001
    assert repo.by_id[row.id].status == RequestStatus.approved
    assert len(repo.actions) == 1
    assert client.approved_ids == []

    client.requests = [
        _seerr_request(
            request_id=9001,
            media_id=8001,
            request_status=SEERR_REQ_PENDING,
            tmdb_id=555,
            imdb_id="tt5555555",
        )
    ]
    run_async(SeerrSyncService(repo, client).pull())

    assert repo.by_id[row.id].status == RequestStatus.approved

    client.approve_raises = None
    run_async(
        replay_pending_seerr_actions(repo, client, limit=1, seerr_request_id=9001)
    )

    assert client.approved_ids == [9001]
    assert repo.actions[0].acked_at is not None


def test_push_create_returns_none_skips_update() -> None:
    """create_request returns None — no link persisted, row stays unsynced."""
    repo = SeerrSyncFakeRepository()
    row = make_request(
        title="No Create",
        status=RequestStatus.approved,
        external_id="tt4444444",
        imdb_id="tt4444444",
    ).model_copy(update={"source": RequestSource.native, "tmdb_id": 444})
    repo.seed(row)

    client = FakeSeerrClient(create_results={1: None})
    pushed = run_async(SeerrSyncService(repo, client).push())

    assert pushed == 0
    assert client.call_log == ["create_request"]
    assert repo.update_calls == []
    assert repo.by_id[row.id].seerr_request_id is None
    assert client.approved_ids == []


def test_push_approves_or_declines_based_on_native_status() -> None:
    repo = SeerrSyncFakeRepository()
    approved = make_request(
        title="Approved",
        status=RequestStatus.approved,
        external_id="tt1",
        imdb_id="tt1",
    ).model_copy(update={"source": RequestSource.native, "tmdb_id": 1})
    # rejected is filtered out by list_native_unsynced — seed pending then
    # exercise decline via a row that passes the gate: only pending/approved.
    # Pin: rejected native rows are not pushed at all.
    rejected = make_request(
        title="Rejected",
        status=RequestStatus.rejected,
        external_id="tt2",
        imdb_id="tt2",
    ).model_copy(update={"source": RequestSource.native, "tmdb_id": 2})
    repo.seed(approved)
    repo.seed(rejected)

    client = FakeSeerrClient()
    pushed = run_async(SeerrSyncService(repo, client).push())

    assert pushed == 1
    assert client.approved_ids == [9001]
    assert client.declined_ids == []


# ---------------------------------------------------------------------------
# RequestService transitions
# ---------------------------------------------------------------------------


@dataclass
class TrackingRequestProvider(AbstractRequestProvider):
    created: list[tuple[MediaRequestCreate, UUID, bool]] = field(default_factory=list)
    approved: list[tuple[MediaRequestId, UUID]] = field(default_factory=list)
    rejected: list[tuple[MediaRequestId, UUID]] = field(default_factory=list)
    downloading: list[MediaRequestId] = field(default_factory=list)
    rows: dict[MediaRequestId, MediaRequest] = field(default_factory=dict)

    async def create_request(
        self,
        data: MediaRequestCreate,
        requested_by_id: UUID,
        auto_approve: bool,
        *,
        max_open: int | None = None,
    ) -> MediaRequest:
        self.created.append((data, requested_by_id, auto_approve))
        self.max_open = max_open
        row = MediaRequest(
            media_type=data.media_type,
            title=data.title,
            external_id=data.external_id,
            imdb_id=data.imdb_id,
            metadata_provider=data.metadata_provider,
            requested_by_id=requested_by_id,
            status=(RequestStatus.approved if auto_approve else RequestStatus.pending),
        )
        self.rows[row.id] = row
        return row

    def _matching(
        self,
        status: RequestStatus | None,
        media_type: MediaType | None,
        requested_by_id: UUID | None,
    ) -> list[MediaRequest]:
        matched = [
            row
            for row in self.rows.values()
            if (status is None or row.status == status)
            and (media_type is None or row.media_type == media_type)
            and (requested_by_id is None or row.requested_by_id == requested_by_id)
        ]
        matched.sort(key=lambda row: (row.created_at, row.id.int), reverse=True)
        return matched

    async def list_requests(
        self,
        status: RequestStatus | None = None,
        media_type: MediaType | None = None,
        requested_by_id: UUID | None = None,
        search: str | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[MediaRequest]:
        assert search is None
        matched = self._matching(status, media_type, requested_by_id)
        return matched[offset : offset + limit]

    async def count_requests(
        self,
        status: RequestStatus | None = None,
        media_type: MediaType | None = None,
        requested_by_id: UUID | None = None,
        search: str | None = None,
    ) -> int:
        assert search is None
        return len(self._matching(status, media_type, requested_by_id))

    async def get_request(self, request_id: MediaRequestId) -> MediaRequest:
        return self.rows[request_id]

    async def update_request(
        self,
        request_id: MediaRequestId,
        data: MediaRequestUpdate,  # noqa: ARG002
        user_id: UUID,  # noqa: ARG002
    ) -> MediaRequest:
        return self.rows[request_id]

    async def approve_request(
        self, request_id: MediaRequestId, decided_by_id: UUID
    ) -> MediaRequest:
        self.approved.append((request_id, decided_by_id))
        row = self.rows[request_id].model_copy(
            update={
                "status": RequestStatus.approved,
                "decided_by_id": decided_by_id,
            }
        )
        self.rows[request_id] = row
        return row

    async def reject_request(
        self, request_id: MediaRequestId, decided_by_id: UUID
    ) -> MediaRequest:
        self.rejected.append((request_id, decided_by_id))
        row = self.rows[request_id].model_copy(
            update={
                "status": RequestStatus.rejected,
                "decided_by_id": decided_by_id,
            }
        )
        self.rows[request_id] = row
        return row

    async def delete_request(self, request_id: MediaRequestId) -> None:
        self.rows.pop(request_id, None)

    async def get_approved_not_downloaded(self) -> list[MediaRequest]:
        return [
            r
            for r in self.rows.values()
            if r.status in (RequestStatus.approved, RequestStatus.downloading)
        ]

    async def mark_downloading(self, request_id: MediaRequestId) -> MediaRequest:
        self.downloading.append(request_id)
        row = self.rows[request_id].model_copy(
            update={"status": RequestStatus.downloading}
        )
        self.rows[request_id] = row
        return row

    async def mark_downloaded(self, request_id: MediaRequestId) -> MediaRequest:
        row = self.rows[request_id].model_copy(
            update={"status": RequestStatus.downloaded}
        )
        self.rows[request_id] = row
        return row

    async def set_imdb_id(
        self, request_id: MediaRequestId, imdb_id: str
    ) -> MediaRequest:
        row = self.rows[request_id].model_copy(update={"imdb_id": imdb_id})
        self.rows[request_id] = row
        return row


def test_request_service_create_pending_for_non_superuser(monkeypatch) -> None:
    monkeypatch.setattr(
        "miramedia.requests.service.MiraMediaConfig",
        lambda: SimpleNamespace(
            requests=SimpleNamespace(auto_approve_users=False, max_open_per_user=3),
        ),
    )
    provider = TrackingRequestProvider()
    service = RequestService(provider)
    user_id = uuid.uuid4()
    data = MediaRequestCreate(
        media_type=MediaType.movie,
        title="New Movie",
        external_id="tt7777777",
        imdb_id="tt7777777",
        metadata_provider="native",
    )

    result = run_async(service.create_request(data, user_id, is_superuser=False))

    assert result.status == RequestStatus.pending
    assert len(provider.created) == 1
    assert provider.created[0][2] is False
    assert provider.max_open == 3


def test_request_service_create_auto_approves_superuser(monkeypatch) -> None:
    monkeypatch.setattr(
        "miramedia.requests.service.MiraMediaConfig",
        lambda: SimpleNamespace(
            requests=SimpleNamespace(auto_approve_users=False, max_open_per_user=3),
        ),
    )
    provider = TrackingRequestProvider()
    service = RequestService(provider)
    user_id = uuid.uuid4()
    data = MediaRequestCreate(
        media_type=MediaType.movie,
        title="Admin Movie",
        external_id="tt8888888",
        imdb_id="tt8888888",
    )

    result = run_async(service.create_request(data, user_id, is_superuser=True))

    assert result.status == RequestStatus.approved
    assert provider.created[0][2] is True
    assert provider.max_open is None


def test_request_service_approve_reject_mark_downloading() -> None:
    provider = TrackingRequestProvider()
    pending = MediaRequest(
        media_type=MediaType.movie,
        title="Decide Me",
        external_id="tt9999999",
        status=RequestStatus.pending,
    )
    provider.rows[pending.id] = pending
    service = RequestService(provider)
    decider = uuid.uuid4()

    approved = run_async(service.approve_request(pending.id, decider))
    assert approved.status == RequestStatus.approved
    assert provider.approved == [(pending.id, decider)]

    rejected_id = MediaRequestId(uuid.uuid4())
    provider.rows[rejected_id] = MediaRequest(
        id=rejected_id,
        media_type=MediaType.movie,
        title="No",
        external_id="tt0000001",
        status=RequestStatus.pending,
    )
    rejected = run_async(service.reject_request(rejected_id, decider))
    assert rejected.status == RequestStatus.rejected
    assert provider.rejected == [(rejected_id, decider)]

    downloading = run_async(service.mark_downloading(pending.id))
    assert downloading.status == RequestStatus.downloading
    assert provider.downloading == [pending.id]
