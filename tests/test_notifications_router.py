"""Route-level tests for /api/v1/notifications, the inbox of the caller."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from miramedia.exceptions import NotFoundError
from miramedia.notifications.schemas import (
    Notification,
    NotificationCategory,
    NotificationId,
    NotificationPreferences,
)

PREFIX = "/api/v1/notifications"


@pytest.fixture
def user() -> MagicMock:
    return MagicMock(id=uuid.uuid4(), is_superuser=False)


@pytest.fixture
def service() -> MagicMock:
    return MagicMock(
        list_notifications=AsyncMock(return_value=([], 0)),
        count_unread=AsyncMock(return_value=3),
        get_notification=AsyncMock(),
        set_read=AsyncMock(),
        mark_all_read=AsyncMock(),
        delete_notification=AsyncMock(),
        get_preferences=AsyncMock(return_value=NotificationPreferences(muted=[])),
        set_preferences=AsyncMock(side_effect=lambda _user, value: value),
    )


@pytest.fixture
def client(
    user: MagicMock,
    service: MagicMock,
    override_dependency: Callable[[Callable, object], None],
) -> TestClient:
    from miramedia.auth.users import current_active_user
    from miramedia.main import app
    from miramedia.notifications.dependencies import get_notification_service

    override_dependency(current_active_user, lambda: user)
    override_dependency(get_notification_service, lambda: service)
    return TestClient(app, raise_server_exceptions=False)


def test_a_user_without_the_administrator_role_reads_the_own_inbox(
    client: TestClient, service: MagicMock, user: MagicMock
) -> None:
    row = Notification(
        id=NotificationId(uuid.uuid4()),
        read=False,
        message="Request approved: Metropolis was approved.",
        timestamp=datetime.now(UTC),
        category=NotificationCategory.requests,
    )
    service.list_notifications.return_value = ([row], 41)

    response = client.get(PREFIX, params={"unread": True, "limit": 1, "offset": 2})

    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "41"
    assert response.json()[0]["category"] == "requests"
    service.list_notifications.assert_awaited_once_with(
        user, unread_only=True, limit=1, offset=2
    )


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
def test_page_limits(client: TestClient, params: dict[str, int]) -> None:
    assert client.get(PREFIX, params=params).status_code == 422


def test_fixed_paths_are_not_read_as_an_id(
    client: TestClient, service: MagicMock, user: MagicMock
) -> None:
    assert client.get(f"{PREFIX}/unread-count").json() == {"unread": 3}
    assert client.get(f"{PREFIX}/preferences").json() == {"muted": []}
    assert client.post(f"{PREFIX}/read-all").status_code == 204
    service.mark_all_read.assert_awaited_once_with(user)


def test_preferences_accept_known_categories_only(client: TestClient) -> None:
    good = client.put(f"{PREFIX}/preferences", json={"muted": ["requests"]})
    assert good.json() == {"muted": ["requests"]}
    bad = client.put(f"{PREFIX}/preferences", json={"muted": ["other"]})
    assert bad.status_code == 422


@pytest.mark.parametrize(
    ("method", "suffix", "call"),
    [
        ("GET", "", "get_notification"),
        ("PATCH", "/read", "set_read"),
        ("PATCH", "/unread", "set_read"),
        ("DELETE", "", "delete_notification"),
    ],
)
def test_a_message_of_another_user_is_not_found(
    client: TestClient, service: MagicMock, user: MagicMock, method, suffix, call
) -> None:
    nid = NotificationId(uuid.uuid4())
    getattr(service, call).side_effect = NotFoundError("Notification not found.")
    response = client.request(method, f"{PREFIX}/{nid}{suffix}")
    assert response.status_code == 404
    assert getattr(service, call).await_args.args == (nid, user)


def test_the_inbox_needs_a_login(
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.database import get_session
    from miramedia.main import app

    override_dependency(get_session, lambda: AsyncMock())
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get(PREFIX).status_code == 401
