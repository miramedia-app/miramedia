"""OIDC admin-group mapping and the "OIDC only" password-login switch."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

import miramedia.movies.models
import miramedia.shows.models  # noqa: F401
from miramedia.auth.config import OpenIdConfig
from miramedia.auth.oidc_roles import group_names, sync_superuser_from_groups
from miramedia.auth.runtime import (
    FORCE_PASSWORD_LOGIN_ENV,
    AuthRuntimeGeneration,
    auth_runtime_store,
    oauth_runtime_request_scope,
    password_login_enabled,
    reset_auth_runtime_for_tests,
)
from miramedia.auth.users import UserManager, get_user_manager
from miramedia.database import get_session
from tests.fakes.auth import MemoryUserDatabase


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (["admins", "media"], {"admins", "media"}),
        ("admins", {"admins"}),
        ({"admin": {"org": "x"}, "viewer": {}}, {"admin", "viewer"}),
        ([1, "a", None, {"x": 1}], {"1", "a"}),
        (None, set()),
    ],
)
def test_group_names_accepts_list_string_and_object(
    value: object, expected: set[str]
) -> None:
    assert group_names(value) == expected


class _Db(MemoryUserDatabase):
    def __init__(self) -> None:
        super().__init__()
        self.session = AsyncMock()


def _sync(
    *, is_superuser: bool, claims: dict[str, Any], admin_groups: list[str]
) -> bool:
    db = _Db()
    user = db.add_local_user(
        email="u@example.com", is_verified=True, is_superuser=is_superuser
    )
    db.add_local_user(email="other-admin@example.com", is_superuser=True)
    oidc = OpenIdConfig(admin_groups=admin_groups)
    result = asyncio.run(
        sync_superuser_from_groups(UserManager(db), user, claims, oidc)
    )
    return result.is_superuser


def test_member_of_admin_group_becomes_superuser() -> None:
    assert _sync(
        is_superuser=False, claims={"groups": ["admins"]}, admin_groups=["admins"]
    )


def test_non_member_loses_superuser() -> None:
    assert not _sync(
        is_superuser=True, claims={"groups": ["media"]}, admin_groups=["admins"]
    )


def test_missing_groups_claim_keeps_role() -> None:
    assert _sync(is_superuser=True, claims={}, admin_groups=["admins"])


def test_no_admin_groups_never_changes_role() -> None:
    assert _sync(is_superuser=True, claims={"groups": []}, admin_groups=[])


def test_custom_claim_with_role_object() -> None:
    db = _Db()
    user = db.add_local_user(email="u@example.com", is_verified=True)
    claim = "urn:zitadel:iam:org:project:roles"
    oidc = OpenIdConfig(admin_groups=["admin"], groups_claim=claim)
    result = asyncio.run(
        sync_superuser_from_groups(
            UserManager(db), user, {claim: {"admin": {"1": "org"}}}, oidc
        )
    )
    assert result.is_superuser


def test_config_cleans_lists() -> None:
    oidc = OpenIdConfig(admin_groups=[" admins ", ""], extra_scopes=["groups", " "])
    assert oidc.admin_groups == ["admins"]
    assert oidc.extra_scopes == ["groups"]
    with pytest.raises(ValueError, match="spaces"):
        OpenIdConfig(extra_scopes=["a b"])


# --- Password login switch ---------------------------------------------------


@pytest.fixture
def oidc_only(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[[bool, bool], None]]:
    from miramedia.config import MiraMediaConfig

    def _set(disable_password_login: bool, oidc_active: bool) -> None:
        auth = MiraMediaConfig().auth.model_copy(
            update={
                "openid_connect": OpenIdConfig(
                    enabled=oidc_active, disable_password_login=disable_password_login
                )
            }
        )
        monkeypatch.setattr("miramedia.auth.runtime.get_live_auth_config", lambda: auth)
        reset_auth_runtime_for_tests()
        if oidc_active:
            auth_runtime_store.swap(
                AuthRuntimeGeneration(
                    generation_id=0,
                    oidc_enabled=True,
                    provider_name="IdP",
                    account_provider_name="idp",
                    client=MagicMock(),
                )
            )

    monkeypatch.delenv(FORCE_PASSWORD_LOGIN_ENV, raising=False)
    yield _set
    reset_auth_runtime_for_tests()


@pytest.mark.parametrize(
    ("disable", "active", "expected"),
    [(False, True, True), (True, False, True), (True, True, False)],
)
def test_password_login_disabled_only_while_oidc_is_active(
    oidc_only: Callable[[bool, bool], None], disable: bool, active: bool, expected: bool
) -> None:
    oidc_only(disable, active)
    assert password_login_enabled() is expected


def test_a_request_keeps_its_provider_state_for_the_password_login(
    oidc_only: Callable[[bool, bool], None],
) -> None:
    oidc_only(True, True)

    async def run() -> None:
        async with oauth_runtime_request_scope():
            reset_auth_runtime_for_tests()
            assert password_login_enabled() is False
        assert password_login_enabled() is True

    asyncio.run(run())


def test_env_var_restores_password_login(
    oidc_only: Callable[[bool, bool], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    oidc_only(True, True)
    monkeypatch.setenv(FORCE_PASSWORD_LOGIN_ENV, "1")
    assert password_login_enabled() is True


def test_oidc_only_refuses_password_routes_but_allows_logout(
    oidc_only: Callable[[bool, bool], None],
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.main import app

    async def _manager() -> Any:
        yield UserManager(_Db())

    async def _session() -> Any:
        yield AsyncMock()

    override_dependency(get_user_manager, _manager)
    override_dependency(get_session, _session)
    oidc_only(True, True)
    client = TestClient(app, raise_server_exceptions=False)

    for path, kwargs in [
        ("/api/v1/auth/jwt/login", {"data": {"username": "a@b.c", "password": "x"}}),
        ("/api/v1/auth/cookie/login", {"data": {"username": "a@b.c", "password": "x"}}),
        ("/api/v1/auth/register", {"json": {"email": "a@b.c", "password": "x" * 9}}),
        ("/api/v1/auth/forgot-password", {"json": {"email": "a@b.c"}}),
        ("/api/v1/auth/reset-password", {"json": {"token": "t", "password": "x" * 9}}),
    ]:
        assert client.post(path, **kwargs).status_code == 403, path
    # Logout is not gated: without a session it is 401, not 403.
    assert client.post("/api/v1/auth/cookie/logout").status_code == 401

    metadata = client.get("/api/v1/auth/metadata").json()
    assert metadata["password_login"] is False
    assert metadata["allow_registration"] is False
    assert metadata["oauth_providers"] == ["IdP"]
