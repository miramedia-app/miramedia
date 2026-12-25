"""DB-free tests for bounded request list pagination."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from miramedia.requests.backends.composite import CompositeRequestProvider
from miramedia.requests.backends.native import NativeRequestProvider
from miramedia.requests.repository import RequestRepository
from miramedia.requests.schemas import (
    MediaRequest,
    MediaRequestId,
    MediaType,
    RequestStatus,
)
from miramedia.requests.service import RequestService

PREFIX = "/api/v1/requests"


class StatefulRequestRepository:
    """In-memory list/count with the same filter, order, and slice rules as SQL."""

    def __init__(self, rows: list[MediaRequest]) -> None:
        self.rows = list(rows)

    def _matching(
        self,
        status: RequestStatus | None,
        media_type: MediaType | None,
        requested_by_id: UUID | None,
    ) -> list[MediaRequest]:
        matched = [
            row
            for row in self.rows
            if (status is None or row.status == status)
            and (media_type is None or row.media_type == media_type)
            and (requested_by_id is None or row.requested_by_id == requested_by_id)
        ]
        matched.sort(key=lambda row: (row.created_at, row.id.int), reverse=True)
        return matched

    async def get_requests(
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


def _row(
    *,
    index: int,
    owner: UUID,
    status: RequestStatus = RequestStatus.pending,
    media_type: MediaType = MediaType.movie,
    created_at: datetime | None = None,
    request_id: UUID | None = None,
) -> MediaRequest:
    created = created_at or datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=index)
    return MediaRequest(
        id=MediaRequestId(request_id or uuid.uuid4()),
        media_type=media_type,
        title=f"Title {index:04d}",
        external_id=f"ext-{index}",
        status=status,
        requested_by_id=owner,
        created_at=created,
        updated_at=created,
    )


def _service(rows: list[MediaRequest]) -> RequestService:
    repo = StatefulRequestRepository(rows)
    native = NativeRequestProvider(repo)  # type: ignore[arg-type]
    return RequestService(CompositeRequestProvider(native, repo, None))  # type: ignore[arg-type]


@contextmanager
def _client(
    *,
    rows: list[MediaRequest],
    is_superuser: bool,
    user_id: UUID,
) -> Generator[TestClient]:
    from miramedia.auth.users import current_active_user
    from miramedia.database import get_session
    from miramedia.main import app
    from miramedia.requests.dependencies import (
        get_request_service,
        require_requests_enabled,
    )

    service = _service(rows)

    async def _stub_session() -> Any:
        yield None

    async def _active_user() -> Any:
        user = type("User", (), {})()
        user.id = user_id
        user.is_superuser = is_superuser
        return user

    async def _request_service() -> Any:
        yield service

    prior = dict(app.dependency_overrides)
    app.dependency_overrides[get_session] = _stub_session
    app.dependency_overrides[current_active_user] = _active_user
    app.dependency_overrides[require_requests_enabled] = lambda: None
    app.dependency_overrides[get_request_service] = _request_service
    client = TestClient(app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)


def test_default_page_is_an_array_and_total_includes_rows_past_100() -> None:
    owner = uuid.uuid4()
    rows = [_row(index=i, owner=owner) for i in range(105)]
    with _client(rows=rows, is_superuser=False, user_id=owner) as client:
        response = client.get(PREFIX)

    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, list)
    assert len(body) == 100
    assert response.headers["X-Total-Count"] == "105"
    assert body[0]["title"] == "Title 0104"
    assert body[-1]["title"] == "Title 0005"
    assert all(item["status"] == "pending" for item in body)


def test_offset_returns_the_following_slice() -> None:
    owner = uuid.uuid4()
    rows = [_row(index=i, owner=owner) for i in range(105)]
    with _client(rows=rows, is_superuser=False, user_id=owner) as client:
        response = client.get(PREFIX, params={"offset": 100, "limit": 10})

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["title"] for item in body] == [
        "Title 0004",
        "Title 0003",
        "Title 0002",
        "Title 0001",
        "Title 0000",
    ]
    assert response.headers["X-Total-Count"] == "105"


def test_equal_timestamps_order_by_id_desc() -> None:
    owner = uuid.uuid4()
    created = datetime(2026, 6, 1, tzinfo=UTC)
    low = UUID(int=1)
    high = UUID(int=2)
    rows = [
        _row(index=1, owner=owner, created_at=created, request_id=low),
        _row(index=2, owner=owner, created_at=created, request_id=high),
    ]
    with _client(rows=rows, is_superuser=False, user_id=owner) as client:
        response = client.get(PREFIX)

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [str(high), str(low)]
    assert response.headers["X-Total-Count"] == "2"


def test_filtered_total_is_not_the_page_length_or_pending_count() -> None:
    owner = uuid.uuid4()
    rows = [
        *[_row(index=i, owner=owner, status=RequestStatus.pending) for i in range(120)],
        *[
            _row(index=200 + i, owner=owner, status=RequestStatus.downloaded)
            for i in range(8)
        ],
        _row(
            index=300,
            owner=owner,
            status=RequestStatus.pending,
            media_type=MediaType.show,
        ),
    ]
    with _client(rows=rows, is_superuser=True, user_id=owner) as client:
        pending = client.get(PREFIX, params={"status": "pending", "limit": 50})
        shows = client.get(PREFIX, params={"media_type": "show"})
        movies_pending = client.get(
            PREFIX, params={"status": "pending", "media_type": "movie", "limit": 50}
        )
        everything = client.get(PREFIX, params={"limit": 10})

    assert pending.status_code == 200, pending.text
    pending_body = pending.json()
    assert isinstance(pending_body, list)
    assert len(pending_body) == 50
    assert pending.headers["X-Total-Count"] == "121"
    assert all(item["status"] == "pending" for item in pending_body)

    assert shows.headers["X-Total-Count"] == "1"
    assert shows.json()[0]["media_type"] == "show"

    assert movies_pending.headers["X-Total-Count"] == "120"
    assert all(item["media_type"] == "movie" for item in movies_pending.json())

    # 121 pending + 8 downloaded. The header is the filtered total, not 121.
    assert everything.headers["X-Total-Count"] == "129"
    assert len(everything.json()) == 10


def test_owner_isolation_and_superuser_mine() -> None:
    owner_a = uuid.uuid4()
    owner_b = uuid.uuid4()
    rows = [
        _row(index=1, owner=owner_a, status=RequestStatus.approved),
        _row(index=2, owner=owner_a, status=RequestStatus.rejected),
        _row(index=3, owner=owner_b),
        _row(index=4, owner=owner_b),
        _row(index=5, owner=owner_b),
    ]

    with _client(rows=rows, is_superuser=False, user_id=owner_a) as client:
        own = client.get(PREFIX)
        forced = client.get(PREFIX, params={"mine": False})
    assert own.headers["X-Total-Count"] == "2"
    assert {item["requested_by_id"] for item in own.json()} == {str(owner_a)}
    assert forced.headers["X-Total-Count"] == "2"
    assert {item["requested_by_id"] for item in forced.json()} == {str(owner_a)}

    with _client(rows=rows, is_superuser=True, user_id=owner_a) as client:
        everyone = client.get(PREFIX)
        mine = client.get(PREFIX, params={"mine": True})
    assert everyone.headers["X-Total-Count"] == "5"
    assert len(everyone.json()) == 5
    assert mine.headers["X-Total-Count"] == "2"
    assert {item["requested_by_id"] for item in mine.json()} == {str(owner_a)}


def test_limit_and_offset_bounds() -> None:
    owner = uuid.uuid4()
    rows = [_row(index=i, owner=owner) for i in range(3)]
    with _client(rows=rows, is_superuser=False, user_id=owner) as client:
        assert client.get(PREFIX, params={"limit": 0}).status_code == 422
        assert client.get(PREFIX, params={"limit": 501}).status_code == 422
        assert client.get(PREFIX, params={"offset": -1}).status_code == 422
        one = client.get(PREFIX, params={"limit": 1})
        widest = client.get(PREFIX, params={"limit": 500, "offset": 0})

    assert one.status_code == 200, one.text
    assert len(one.json()) == 1
    assert one.headers["X-Total-Count"] == "3"
    assert widest.status_code == 200, widest.text
    assert len(widest.json()) == 3
    assert widest.headers["X-Total-Count"] == "3"


def test_openapi_lists_paging_parameters_and_total_header() -> None:
    from miramedia.main import app

    operation = app.openapi()["paths"]["/api/v1/requests"]["get"]
    params = {item["name"]: item for item in operation["parameters"]}
    assert params["limit"]["schema"]["default"] == 100
    assert params["limit"]["schema"]["minimum"] == 1
    assert params["limit"]["schema"]["maximum"] == 500
    assert params["offset"]["schema"]["default"] == 0
    assert params["offset"]["schema"]["minimum"] == 0
    header = operation["responses"]["200"]["headers"]["X-Total-Count"]
    assert header["schema"]["type"] == "integer"
    body = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert body["type"] == "array"


class _Scalars:
    def unique(self) -> _Scalars:
        return self

    def all(self) -> list[object]:
        return []


class _Result:
    def scalars(self) -> _Scalars:
        return _Scalars()

    def scalar(self) -> int:
        return 0


class _RecordingSession:
    def __init__(self) -> None:
        self.statements: list[Any] = []

    async def execute(self, stmt: Any) -> _Result:
        self.statements.append(stmt)
        return _Result()


def _compile(stmt: Any) -> str:
    return str(
        stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def test_sql_orders_by_created_at_and_id_and_count_shares_filters() -> None:
    session = _RecordingSession()
    repo = RequestRepository(session)  # type: ignore[arg-type]
    owner = uuid.uuid4()

    asyncio.run(
        repo.get_requests(
            status=RequestStatus.approved,
            media_type=MediaType.show,
            requested_by_id=owner,
            search=" 50% ",
            limit=25,
            offset=40,
        )
    )
    asyncio.run(repo.get_requests())
    asyncio.run(
        repo.count_requests(
            status=RequestStatus.approved,
            media_type=MediaType.show,
            requested_by_id=owner,
            search=" 50% ",
        )
    )

    filtered, default, counted = session.statements
    filtered_sql = _compile(filtered)
    default_sql = _compile(default)
    counted_sql = _compile(counted)

    assert "media_request.created_at DESC" in filtered_sql
    assert "media_request.id DESC" in filtered_sql
    assert "LIMIT 25" in filtered_sql
    assert "OFFSET 40" in filtered_sql
    assert "LIMIT 100" in default_sql
    assert "OFFSET 0" in default_sql
    assert "LIMIT" not in counted_sql
    assert "OFFSET" not in counted_sql
    for sql in (filtered_sql, counted_sql):
        assert "media_request.status" in sql
        assert "media_request.media_type" in sql
        assert "media_request.requested_by_id" in sql
        # The user types text, not a pattern.
        assert "50/%" in sql
    assert filtered.whereclause.compare(counted.whereclause)


def test_tracking_provider_slices_and_counts_state() -> None:
    from tests.test_seerr_sync import TrackingRequestProvider

    owner = uuid.uuid4()
    other = uuid.uuid4()
    provider = TrackingRequestProvider()
    created = datetime(2026, 3, 1, tzinfo=UTC)
    for index in range(130):
        row = _row(
            index=index, owner=owner, created_at=created + timedelta(seconds=index)
        )
        provider.rows[row.id] = row
    extra = _row(index=999, owner=other, status=RequestStatus.downloaded)
    provider.rows[extra.id] = extra

    page = asyncio.run(
        provider.list_requests(requested_by_id=owner, limit=100, offset=100)
    )
    total = asyncio.run(provider.count_requests(requested_by_id=owner))
    unfiltered = asyncio.run(provider.count_requests())

    assert total == 130
    assert unfiltered == 131
    assert [row.title for row in page] == [
        "Title 0029",
        "Title 0028",
        "Title 0027",
        "Title 0026",
        "Title 0025",
        "Title 0024",
        "Title 0023",
        "Title 0022",
        "Title 0021",
        "Title 0020",
        "Title 0019",
        "Title 0018",
        "Title 0017",
        "Title 0016",
        "Title 0015",
        "Title 0014",
        "Title 0013",
        "Title 0012",
        "Title 0011",
        "Title 0010",
        "Title 0009",
        "Title 0008",
        "Title 0007",
        "Title 0006",
        "Title 0005",
        "Title 0004",
        "Title 0003",
        "Title 0002",
        "Title 0001",
        "Title 0000",
    ]
