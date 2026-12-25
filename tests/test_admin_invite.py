"""Admin invite endpoint reports password-reset email delivery accurately."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from miramedia.auth.passwords import PasswordHasher

INVITE_PATH = "/api/v1/users/invite"
_CREDENTIAL_KEYS = frozenset(
    {"token", "reset_token", "reset_url", "password", "reset_link"}
)


def _make_created_user(*, email: str = "invitee@example.com") -> Any:
    password_helper = PasswordHasher()
    return type(
        "CreatedUser",
        (),
        {
            "id": uuid.uuid4(),
            "email": email,
            "is_active": True,
            "hashed_password": password_helper.hash("invite-stub-password"),
        },
    )()


def _make_user_manager(created_user: Any) -> Any:
    from miramedia.auth.users import UserManager

    user_db = MagicMock()
    manager = UserManager(user_db)

    async def _create(_user_create: object) -> Any:
        return created_user

    manager.create = _create  # type: ignore[method-assign]
    return manager


@asynccontextmanager
async def _session_ctx() -> AsyncIterator[MagicMock]:
    yield MagicMock()


@asynccontextmanager
async def _user_db_ctx(_session: object) -> AsyncIterator[MagicMock]:
    yield MagicMock()


def _user_manager_context_factory(
    manager: Any,
) -> Callable[..., Any]:
    @asynccontextmanager
    async def _user_manager_ctx(_user_db: object) -> AsyncIterator[Any]:
        yield manager

    return _user_manager_ctx


def _assert_response_has_no_credentials(body: object) -> None:
    if isinstance(body, dict):
        assert _CREDENTIAL_KEYS.isdisjoint(body.keys())
        for value in body.values():
            _assert_response_has_no_credentials(value)
    elif isinstance(body, list):
        for item in body:
            _assert_response_has_no_credentials(item)
    elif isinstance(body, str):
        lowered = body.lower()
        assert "token=" not in lowered
        assert "reset-password?" not in lowered


@contextmanager
def _patched_invite_contexts(manager: Any) -> Generator[None]:
    user_manager_ctx = _user_manager_context_factory(manager)
    with (
        patch(
            "miramedia.auth.users.get_async_session_context",
            _session_ctx,
        ),
        patch("miramedia.auth.users.get_user_db_context", _user_db_ctx),
        patch(
            "miramedia.auth.users.get_user_manager_context",
            user_manager_ctx,
        ),
    ):
        yield


@pytest.mark.anyio
async def test_admin_invite_skipped_delivery_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.auth.router import InviteUserRequest, admin_invite_user
    from miramedia.config import MiraMediaConfig

    created = _make_created_user()
    manager = _make_user_manager(created)
    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", False)

    def must_not_run(**_kwargs: object) -> None:
        msg = "send_email must not run when delivery is disabled"
        raise AssertionError(msg)

    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        must_not_run,
    )

    with _patched_invite_contexts(manager):
        result = await admin_invite_user(InviteUserRequest(email=created.email))

    assert result.user_id == created.id
    assert result.email == created.email
    assert result.invite_email_sent is False
    assert manager.password_reset_email_sent is False


@pytest.mark.anyio
async def test_admin_invite_successful_delivery_returns_true(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.auth.router import InviteUserRequest, admin_invite_user
    from miramedia.config import MiraMediaConfig

    created = _make_created_user()
    manager = _make_user_manager(created)
    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **_kwargs: None,
    )

    with _patched_invite_contexts(manager):
        result = await admin_invite_user(InviteUserRequest(email=created.email))
        reset_result = await manager.forgot_password(created)

    assert reset_result is None
    assert result.user_id == created.id
    assert result.invite_email_sent is True


@pytest.mark.anyio
async def test_admin_invite_send_failure_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.auth.router import InviteUserRequest, admin_invite_user
    from miramedia.config import MiraMediaConfig

    created = _make_created_user()
    manager = _make_user_manager(created)
    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)

    def failing_send(**_kwargs: object) -> None:
        msg = "smtp delivery failed"
        raise RuntimeError(msg)

    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        failing_send,
    )

    with _patched_invite_contexts(manager):
        result = await admin_invite_user(InviteUserRequest(email=created.email))

    assert result.user_id == created.id
    assert result.invite_email_sent is False


def test_admin_invite_route_skipped_delivery_json(
    monkeypatch: pytest.MonkeyPatch,
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.auth.users import current_superuser
    from miramedia.config import MiraMediaConfig
    from miramedia.main import app

    created = _make_created_user()
    manager = _make_user_manager(created)
    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", False)

    async def _superuser() -> Any:
        user = MagicMock()
        user.id = uuid.uuid4()
        user.is_superuser = True
        return user

    override_dependency(current_superuser, _superuser)

    with _patched_invite_contexts(manager):
        client = TestClient(app)
        try:
            response = client.post(INVITE_PATH, json={"email": created.email})
        finally:
            client.close()

    assert response.status_code == 201
    body = response.json()
    assert body["user_id"] == str(created.id)
    assert body["email"] == created.email
    assert body["invite_email_sent"] is False
    _assert_response_has_no_credentials(body)


def test_admin_invite_route_successful_delivery_json(
    monkeypatch: pytest.MonkeyPatch,
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.auth.users import current_superuser
    from miramedia.config import MiraMediaConfig
    from miramedia.main import app

    created = _make_created_user()
    manager = _make_user_manager(created)
    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **_kwargs: None,
    )

    async def _superuser() -> Any:
        user = MagicMock()
        user.id = uuid.uuid4()
        user.is_superuser = True
        return user

    override_dependency(current_superuser, _superuser)

    with _patched_invite_contexts(manager):
        client = TestClient(app)
        try:
            response = client.post(INVITE_PATH, json={"email": created.email})
        finally:
            client.close()

    assert response.status_code == 201
    body = response.json()
    assert body["invite_email_sent"] is True
    _assert_response_has_no_credentials(body)
    serialized = json.dumps(body)
    assert "invite-stub-password" not in serialized


def _refuse_delivery(**_kwargs: object) -> None:
    msg = "smtp delivery failed for invitee@example.com"
    raise RuntimeError(msg)


@pytest.mark.parametrize(
    ("resets_enabled", "send_email", "expected_status"),
    [
        (True, lambda **_kwargs: None, 204),
        (True, _refuse_delivery, 503),
        (False, lambda **_kwargs: None, 503),
    ],
    ids=["sent", "delivery-failed", "resets-disabled"],
)
def test_admin_password_reset_route_reports_delivery(
    monkeypatch: pytest.MonkeyPatch,
    override_dependency: Callable[[Callable, object], None],
    resets_enabled: bool,
    send_email: Callable[..., None],
    expected_status: int,
) -> None:
    from miramedia.auth.users import current_superuser
    from miramedia.config import MiraMediaConfig
    from miramedia.main import app

    target = _make_created_user()
    user_db = MagicMock(get=AsyncMock(return_value=target), session=AsyncMock())
    manager = _make_user_manager(target)
    manager.user_db = user_db
    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", resets_enabled)
    monkeypatch.setattr("miramedia.notifications.utils.send_email", send_email)
    override_dependency(current_superuser, lambda: MagicMock(is_superuser=True))

    @asynccontextmanager
    async def _target_db_ctx(_session: object) -> AsyncIterator[MagicMock]:
        yield user_db

    with (
        _patched_invite_contexts(manager),
        patch("miramedia.auth.users.get_user_db_context", _target_db_ctx),
    ):
        response = TestClient(app).post(f"/api/v1/users/{target.id}/password-reset")

    assert response.status_code == expected_status
    if expected_status == 204:
        assert response.content == b""
    else:
        assert "was not sent" in response.json()["detail"]
        assert target.email not in response.text
