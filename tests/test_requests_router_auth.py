"""Route-level auth tests for request ownership on the list and count routes."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from miramedia.config import MiraMediaConfig
from miramedia.requests.schemas import MediaType, RequestStatus

PREFIX = "/api/v1/requests"


@contextmanager
def list_requests_client(
    *,
    is_superuser: bool,
    mine: bool | None = None,
    user_id: uuid.UUID | None = None,
) -> Generator[tuple[TestClient, uuid.UUID, AsyncMock, AsyncMock]]:
    from miramedia.auth.users import current_active_user
    from miramedia.database import get_session
    from miramedia.main import app
    from miramedia.requests.dependencies import (
        get_request_service,
        require_requests_enabled,
    )

    user_id = user_id or uuid.uuid4()

    async def _stub_session() -> Any:
        yield None

    async def _active_user() -> Any:
        user = MagicMock()
        user.id = user_id
        user.is_superuser = is_superuser
        return user

    list_requests = AsyncMock(return_value=[])
    count_requests = AsyncMock(return_value=0)

    async def _request_service() -> Any:
        service = MagicMock()
        service.list_requests = list_requests
        service.count_requests = count_requests
        yield service

    app.dependency_overrides[get_session] = _stub_session
    app.dependency_overrides[current_active_user] = _active_user
    app.dependency_overrides[require_requests_enabled] = lambda: None
    app.dependency_overrides[get_request_service] = _request_service
    try:
        client = TestClient(app, raise_server_exceptions=False)
        params: dict[str, bool] = {}
        if mine is not None:
            params["mine"] = mine
        response = client.get(PREFIX, params=params)
        assert response.status_code == 200, response.text
        assert isinstance(response.json(), list)
        assert response.headers["X-Total-Count"] == "0"
        yield client, user_id, list_requests, count_requests
    finally:
        app.dependency_overrides.clear()


def test_list_requests_ordinary_user_without_mine_filters_to_self() -> None:
    with list_requests_client(is_superuser=False, mine=None) as (
        _client,
        user_id,
        list_requests,
        count_requests,
    ):
        list_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=user_id,
            search=None,
            limit=100,
            offset=0,
        )
        count_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=user_id,
            search=None,
        )


def test_list_requests_ordinary_user_with_mine_false_filters_to_self() -> None:
    with list_requests_client(is_superuser=False, mine=False) as (
        _client,
        user_id,
        list_requests,
        count_requests,
    ):
        list_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=user_id,
            search=None,
            limit=100,
            offset=0,
        )
        count_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=user_id,
            search=None,
        )


def test_list_requests_ordinary_user_with_mine_true_filters_to_self() -> None:
    with list_requests_client(is_superuser=False, mine=True) as (
        _client,
        user_id,
        list_requests,
        count_requests,
    ):
        list_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=user_id,
            search=None,
            limit=100,
            offset=0,
        )
        count_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=user_id,
            search=None,
        )


def test_list_requests_superuser_without_mine_lists_all() -> None:
    with list_requests_client(is_superuser=True, mine=None) as (
        _client,
        _user_id,
        list_requests,
        count_requests,
    ):
        list_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=None,
            search=None,
            limit=100,
            offset=0,
        )
        count_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=None,
            search=None,
        )


def test_list_requests_superuser_with_mine_false_lists_all() -> None:
    with list_requests_client(is_superuser=True, mine=False) as (
        _client,
        _user_id,
        list_requests,
        count_requests,
    ):
        list_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=None,
            search=None,
            limit=100,
            offset=0,
        )
        count_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=None,
            search=None,
        )


def test_list_requests_superuser_with_mine_true_filters_to_self() -> None:
    with list_requests_client(is_superuser=True, mine=True) as (
        _client,
        user_id,
        list_requests,
        count_requests,
    ):
        list_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=user_id,
            search=None,
            limit=100,
            offset=0,
        )
        count_requests.assert_awaited_once_with(
            status=None,
            media_type=None,
            requested_by_id=user_id,
            search=None,
        )


def test_list_requests_two_ordinary_users_each_filter_to_self() -> None:
    """Each ordinary caller must pass only their own ID, never None."""
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()

    for user_id in (user_a, user_b):
        with list_requests_client(
            is_superuser=False,
            mine=None,
            user_id=user_id,
        ) as (
            _client,
            observed_id,
            list_requests,
            count_requests,
        ):
            assert observed_id == user_id
            list_requests.assert_awaited_once_with(
                status=None,
                media_type=None,
                requested_by_id=user_id,
                search=None,
                limit=100,
                offset=0,
            )
            count_requests.assert_awaited_once_with(
                status=None,
                media_type=None,
                requested_by_id=user_id,
                search=None,
            )


_USER_A = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000000")
_USER_B = uuid.UUID("bbbbbbbb-0000-4000-8000-000000000000")


class _AsyncSession:
    """The async calls that the count routes use, over a sync SQLite session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    async def execute(self, statement: Any) -> Any:
        return self._session.execute(statement)

    async def scalar(self, statement: Any) -> Any:
        return self._session.scalar(statement)


@pytest.fixture
def stored_requests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    override_dependency: Callable[[Callable, object], None],
) -> Generator[None]:
    """A has one pending request, B has two, and A has one approved request."""
    from miramedia.database import get_session
    from miramedia.movies.models import Movie, MovieFile
    from miramedia.requests.models import MediaRequest
    from miramedia.shows.models import EpisodeFile, Show
    from miramedia.torrents.models import Torrent

    engine = create_engine(f"sqlite:///{tmp_path / 'requests.sqlite'}")
    MediaRequest.metadata.create_all(
        engine,
        tables=[
            model.__table__
            for model in (MediaRequest, Movie, MovieFile, Show, EpisodeFile, Torrent)
        ],
    )
    with Session(engine) as session:
        for owner, status in (
            (_USER_A, RequestStatus.pending),
            (_USER_A, RequestStatus.approved),
            (_USER_B, RequestStatus.pending),
            (_USER_B, RequestStatus.pending),
        ):
            session.add(
                MediaRequest(
                    id=uuid.uuid4(),
                    media_type=MediaType.movie,
                    title="The Circus",
                    external_id="tt0018773",
                    status=status,
                    requested_by_id=owner,
                )
            )
        session.commit()

    async def _session() -> AsyncGenerator[Any]:
        with Session(engine) as session:
            yield _AsyncSession(session)

    monkeypatch.setattr(MiraMediaConfig().requests.native, "enabled", True)
    override_dependency(get_session, _session)
    yield
    engine.dispose()


@pytest.mark.parametrize(
    ("path", "field"),
    [
        (f"{PREFIX}/count", "pending"),
        ("/api/v1/dashboard/summary", "requests_pending"),
    ],
)
@pytest.mark.parametrize(
    ("user_id", "is_superuser", "expected"),
    [(_USER_A, False, 1), (_USER_B, False, 2), (_USER_A, True, 3)],
    ids=["user_a", "user_b", "superuser"],
)
@pytest.mark.usefixtures("stored_requests")
def test_pending_count_covers_only_requests_that_the_caller_can_list(
    override_dependency: Callable[[Callable, object], None],
    path: str,
    field: str,
    user_id: uuid.UUID,
    is_superuser: bool,
    expected: int,
) -> None:
    from miramedia.auth.users import current_active_user
    from miramedia.main import app

    user = MagicMock(id=user_id, is_superuser=is_superuser)
    override_dependency(current_active_user, lambda: user)

    response = TestClient(app).get(path)

    assert response.status_code == 200, response.text
    assert response.json()[field] == expected
