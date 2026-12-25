"""OAuth callback email_verified gating tests."""

from __future__ import annotations

import types
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from miramedia.auth.errors import ErrorCode
from tests.fakes.auth import STORED_LOCAL_HASH, MemoryUserDatabase
from tests.oauth_test_helpers import (
    ENDPOINT_DEFAULT,
    KEY_DEFAULT,
    build_openid_client_mock,
)

SETTINGS_PREFIX = "/api/v1/system/settings"
OIDC_AUTHORIZE_PATH = "/api/v1/auth/oauth/authorize"
OIDC_CALLBACK_PATH = "/api/v1/auth/oauth/callback"


@pytest.fixture(autouse=True)
def _noop_legacy_oauth_reconcile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "miramedia.auth.oauth_router.reconcile_legacy_oauth_account",
        AsyncMock(),
    )


@pytest.fixture(autouse=True)
def _reset_auth_state() -> Generator[None]:
    from miramedia.auth.runtime import reset_auth_runtime_for_tests
    from miramedia.settings.mutation import reset_settings_mutation_state_for_tests
    from miramedia.settings.service import apply_live_config_from_overrides

    reset_auth_runtime_for_tests()
    reset_settings_mutation_state_for_tests()
    apply_live_config_from_overrides({})
    yield
    reset_auth_runtime_for_tests()
    reset_settings_mutation_state_for_tests()
    apply_live_config_from_overrides({})


def _openid_client_with_profile(
    *,
    email_verified: bool | None,
    email: str = "user@example.com",
    account_id: str = "account-1",
    groups: list[str] | None = None,
) -> MagicMock:
    client = build_openid_client_mock(endpoint=ENDPOINT_DEFAULT)
    profile: dict[str, object] = {"sub": account_id, "email": email}
    if email_verified is not None:
        profile["email_verified"] = email_verified
    if groups is not None:
        profile["groups"] = groups
    client.get_profile = AsyncMock(return_value=profile)
    return client


@pytest.fixture
def fake_openid(monkeypatch: pytest.MonkeyPatch) -> list[MagicMock]:
    created: list[MagicMock] = []

    def _factory(**_kwargs: object) -> MagicMock:
        client = _openid_client_with_profile(email_verified=True)
        created.append(client)
        return client

    monkeypatch.setattr("miramedia.auth.runtime.OpenID", _factory)
    return created


@contextmanager
def settings_client() -> Generator[TestClient]:
    from miramedia.auth.users import current_superuser
    from miramedia.database import get_session
    from miramedia.main import app
    from miramedia.settings.dependencies import get_settings_repository
    from tests.fakes.repositories import FakeSettingsRepository

    async def _stub_session() -> Any:
        yield None

    async def _superuser() -> Any:
        user = MagicMock()
        user.id = uuid.uuid4()
        user.is_superuser = True
        return user

    def _repo_dep() -> FakeSettingsRepository:
        return FakeSettingsRepository()

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_session] = _stub_session
    app.dependency_overrides[current_superuser] = _superuser
    app.dependency_overrides[get_settings_repository] = _repo_dep
    try:
        with (
            patch(
                "miramedia.scheduler.refresh_dynamic_schedules",
                new_callable=AsyncMock,
            ),
            patch(
                "miramedia.settings.router._cleanup_stale_media_preferences",
                new_callable=AsyncMock,
            ),
        ):
            client = TestClient(app, raise_server_exceptions=False)
            try:
                yield client
            finally:
                client.close()
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


@contextmanager
def _client_with_user_db(user_db: MemoryUserDatabase) -> Generator[TestClient]:
    from miramedia.auth.users import UserManager, get_user_manager
    from miramedia.main import app

    manager = UserManager(user_db)

    async def _override() -> Any:
        yield manager

    app.dependency_overrides[get_user_manager] = _override
    try:
        with settings_client() as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_user_manager, None)


def _oidc_payload(*, enabled: bool = True) -> dict[str, Any]:
    return {
        "auth": {
            "openid_connect": {
                "enabled": enabled,
                "name": "ConfiguredProvider",
                "client_id": "client-a",
                "client_secret": "secret",
                "configuration_endpoint": ENDPOINT_DEFAULT,
            }
        }
    }


def _oauth_authorize_cookies(authorize_response: object) -> dict[str, str]:
    import re

    from miramedia.auth.oauth_router import CSRF_TOKEN_COOKIE_NAME
    from miramedia.auth.oauth_state import OAUTH_SNAPSHOT_COOKIE_NAME

    headers = getattr(authorize_response, "headers", {})
    cookies: dict[str, str] = {}
    for header in headers.get_list("set-cookie"):
        for name in (CSRF_TOKEN_COOKIE_NAME, OAUTH_SNAPSHOT_COOKIE_NAME):
            match = re.search(rf"{re.escape(name)}=([^;]+)", header, re.IGNORECASE)
            if match:
                cookies[name] = match.group(1)
    return cookies


def _send_cookies(client: TestClient, cookies: dict[str, str]) -> None:
    """Put cookies on the client for its next requests.

    The authorize reply sets ``Secure`` cookies, which the jar does not send
    over the test client's ``http://``. Per-request ``cookies=`` is deprecated
    in httpx2, so set plain copies on the client instead.
    """
    for name, value in cookies.items():
        client.cookies.set(name, value)


def _run_oauth_callback(
    client: TestClient,
    *,
    email_verified: bool | None,
    email: str = "user@example.com",
    account_id: str = "account-1",
    groups: list[str] | None = None,
    admin_groups: list[str] | None = None,
) -> tuple[object, list[MagicMock]]:
    created: list[MagicMock] = []

    def _factory(**_kwargs: object) -> MagicMock:
        openid_client = _openid_client_with_profile(
            email_verified=email_verified,
            email=email,
            account_id=account_id,
            groups=groups,
        )
        created.append(openid_client)
        return openid_client

    with patch("miramedia.auth.runtime.OpenID", side_effect=_factory):
        payload = _oidc_payload()
        payload["auth"]["openid_connect"]["admin_groups"] = admin_groups or []
        client.put(SETTINGS_PREFIX, json=payload)
        authorize = client.get(OIDC_AUTHORIZE_PATH)
        assert authorize.status_code == 200
        oauth_cookies = _oauth_authorize_cookies(authorize)
        state = parse_qs(urlparse(authorize.json()["authorization_url"]).query)[
            "state"
        ][0]
        _send_cookies(client, oauth_cookies)
        callback = client.get(
            OIDC_CALLBACK_PATH,
            params={"code": "auth-code", "state": state},
            follow_redirects=False,
        )
    return callback, created


def _capture_oauth_callback(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[bool, bool]]:
    from miramedia.auth.users import UserManager

    captured: list[tuple[bool, bool]] = []

    async def _oauth_callback(
        _self: UserManager,
        _provider: str,
        *_args: object,
        **kwargs: object,
    ) -> object:
        captured.append(
            (
                bool(kwargs.get("associate_by_email")),
                bool(kwargs.get("is_verified_by_default")),
            )
        )
        return types.SimpleNamespace(
            id=uuid.uuid4(),
            email="user@example.com",
            is_active=True,
        )

    monkeypatch.setattr(UserManager, "oauth_callback", _oauth_callback)
    return captured


def test_oauth_callback_verified_email_disables_association(
    monkeypatch: pytest.MonkeyPatch,
    fake_openid: list[MagicMock],  # noqa: ARG001
) -> None:
    captured = _capture_oauth_callback(monkeypatch)

    with settings_client() as client:
        callback, _created = _run_oauth_callback(client, email_verified=True)

    assert callback.status_code in {200, 204, 302, 307}
    assert captured == [(False, True)]


def test_oauth_callback_unverified_email_disables_association(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _capture_oauth_callback(monkeypatch)

    with settings_client() as client:
        callback, _created = _run_oauth_callback(client, email_verified=False)

    assert callback.status_code in {200, 204, 302, 307}
    assert captured == [(False, False)]


def test_oauth_callback_missing_email_verified_disables_association(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _capture_oauth_callback(monkeypatch)

    with settings_client() as client:
        callback, _created = _run_oauth_callback(client, email_verified=None)

    assert callback.status_code in {200, 204, 302, 307}
    assert captured == [(False, False)]


@pytest.mark.parametrize(
    ("is_verified", "is_superuser", "email_verified"),
    [
        (False, False, True),
        (True, False, True),
        (True, True, True),
        (False, False, False),
        (True, True, None),
    ],
)
def test_email_collision_returns_already_exists_without_linking(
    is_verified: bool,
    is_superuser: bool,
    email_verified: bool | None,
) -> None:
    user_db = MemoryUserDatabase()
    user = user_db.add_local_user(
        email="existing@example.com",
        is_verified=is_verified,
        is_superuser=is_superuser,
    )

    with _client_with_user_db(user_db) as client:
        callback, _created = _run_oauth_callback(
            client,
            email_verified=email_verified,
            email="existing@example.com",
            account_id="new-provider-account",
        )

    assert callback.status_code == 400
    assert callback.json()["detail"] == ErrorCode.OAUTH_USER_ALREADY_EXISTS
    assert user.oauth_accounts == []
    assert user.hashed_password == STORED_LOCAL_HASH
    assert user.is_verified is is_verified
    assert user.is_superuser is is_superuser
    assert user.is_active is True
    assert len(user_db.users) == 1


@pytest.mark.parametrize("email_verified", [False, None, True])
def test_known_provider_account_logs_in_without_joining_other_email(
    email_verified: bool | None,
) -> None:
    user_db = MemoryUserDatabase()
    linked = user_db.add_local_user(email="linked@example.com", is_verified=False)
    other = user_db.add_local_user(
        email="other@example.com",
        is_verified=True,
        is_superuser=True,
    )
    account = user_db.attach_oauth_account(
        linked,
        oauth_name=KEY_DEFAULT,
        account_id="known-account",
        account_email="linked@example.com",
    )

    with _client_with_user_db(user_db) as client:
        callback, _created = _run_oauth_callback(
            client,
            email_verified=email_verified,
            email="other@example.com",
            account_id="known-account",
        )

    assert callback.status_code == 302
    assert account.access_token == "access-token"
    assert len(linked.oauth_accounts) == 1
    assert linked.email == "linked@example.com"
    assert linked.is_verified is False
    assert linked.hashed_password == STORED_LOCAL_HASH
    assert other.oauth_accounts == []
    assert other.is_superuser is True
    assert other.hashed_password == STORED_LOCAL_HASH
    assert len(user_db.users) == 2


def test_known_inactive_provider_account_is_rejected() -> None:
    user_db = MemoryUserDatabase()
    user = user_db.add_local_user(email="linked@example.com", is_active=False)
    user_db.attach_oauth_account(
        user,
        oauth_name=KEY_DEFAULT,
        account_id="known-account",
        account_email="linked@example.com",
    )

    with _client_with_user_db(user_db) as client:
        callback, _created = _run_oauth_callback(
            client,
            email_verified=False,
            email="linked@example.com",
            account_id="known-account",
        )

    assert callback.status_code == 400
    assert callback.json()["detail"] == ErrorCode.LOGIN_BAD_CREDENTIALS
    assert user.is_active is False
    assert len(user.oauth_accounts) == 1
    assert user.hashed_password == STORED_LOCAL_HASH
    assert len(user_db.users) == 1


@pytest.mark.parametrize(
    ("email_verified", "expected_verified"),
    [
        (True, True),
        (False, False),
        (None, False),
    ],
)
def test_new_provider_account_verification_follows_provider(
    email_verified: bool | None,
    expected_verified: bool,
) -> None:
    user_db = MemoryUserDatabase()
    owner = user_db.add_local_user(email="owner@example.com", is_superuser=True)

    with _client_with_user_db(user_db) as client:
        callback, _created = _run_oauth_callback(
            client,
            email_verified=email_verified,
            email="fresh@example.com",
            account_id="fresh-account",
        )

    assert callback.status_code == 302
    (created,) = (user for user in user_db.users.values() if user is not owner)
    assert created.email == "fresh@example.com"
    assert created.is_verified is expected_verified
    assert created.is_active is True
    assert created.hashed_password
    assert len(created.oauth_accounts) == 1
    assert created.oauth_accounts[0].account_id == "fresh-account"
    assert created.oauth_accounts[0].oauth_name == KEY_DEFAULT


@pytest.mark.parametrize(
    ("groups", "admin_groups"),
    [
        (["admins"], []),
        (["media"], ["admins"]),
        (None, ["admins"]),
    ],
)
def test_first_account_is_refused_without_an_admin_group(
    groups: list[str] | None, admin_groups: list[str]
) -> None:
    user_db = MemoryUserDatabase()

    with _client_with_user_db(user_db) as client:
        callback, _created = _run_oauth_callback(
            client, email_verified=True, groups=groups, admin_groups=admin_groups
        )

    assert callback.status_code == 403
    assert callback.json() == {"detail": ErrorCode.SETUP_REQUIRED}
    assert user_db.users == {}


def test_first_account_of_an_admin_group_member_is_the_administrator() -> None:
    user_db = MemoryUserDatabase()
    user_db.session = AsyncMock()

    with _client_with_user_db(user_db) as client:
        callback, _created = _run_oauth_callback(
            client, email_verified=None, groups=["admins"], admin_groups=["admins"]
        )

    assert callback.status_code == 302
    (created,) = user_db.users.values()
    assert created.is_superuser is True
    assert created.is_verified is True
    assert len(created.oauth_accounts) == 1
