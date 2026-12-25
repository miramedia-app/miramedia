"""Legacy OAuth identity reconciliation and provider redirect address tests."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient

from miramedia.auth import exceptions as user_exceptions
from miramedia.auth import oidc_client
from miramedia.auth.config import AuthConfig, OpenIdConfig
from miramedia.auth.oauth_provider import (
    OAuthProviderConflictError,
    plan_legacy_oauth_migration,
    reconcile_legacy_oauth_account,
)
from miramedia.auth.runtime import (
    build_auth_runtime_generation,
    commit_auth_runtime_generation,
)
from miramedia.config import BasicConfig
from tests.oauth_test_helpers import (
    ENDPOINT_DEFAULT,
    KEY_DEFAULT,
    discovery_configuration_for_endpoint,
)


def test_plan_legacy_migration_noop_when_canonical_exists() -> None:
    user_id = uuid.uuid4()
    plan = plan_legacy_oauth_migration(
        account_id="acct-1",
        display_name="LegacyName",
        canonical_user_id=user_id,
        legacy_user_id=user_id,
    )
    assert plan.action == "noop"


def test_plan_legacy_migration_dedupe_when_canonical_and_provable_legacy_same_user() -> (
    None
):
    user_id = uuid.uuid4()
    plan = plan_legacy_oauth_migration(
        account_id="acct-1",
        display_name="LegacyName",
        canonical_user_id=user_id,
        legacy_user_id=user_id,
        provable_legacy_count=1,
    )
    assert plan.action == "dedupe"


def test_plan_legacy_migration_noop_when_canonical_has_unprovable_legacy_alias() -> (
    None
):
    user_id = uuid.uuid4()
    plan = plan_legacy_oauth_migration(
        account_id="acct-1",
        display_name="NewDisplay",
        canonical_user_id=user_id,
        legacy_user_id=None,
        same_user_legacy_count=1,
    )
    assert plan.action == "noop"


def test_plan_legacy_migration_manual_when_legacy_aliases_do_not_match_display() -> (
    None
):
    plan = plan_legacy_oauth_migration(
        account_id="acct-1",
        display_name="NewDisplay",
        canonical_user_id=None,
        legacy_user_id=uuid.uuid4(),
        same_user_legacy_count=1,
        provable_legacy_count=0,
    )
    assert plan.action == "manual"


def test_plan_legacy_migration_rename_when_only_provable_legacy_exists() -> None:
    plan = plan_legacy_oauth_migration(
        account_id="acct-1",
        display_name="LegacyName",
        canonical_user_id=None,
        legacy_user_id=uuid.uuid4(),
        provable_legacy_count=1,
    )
    assert plan.action == "rename"
    assert plan.legacy_oauth_name == "LegacyName"


def test_plan_legacy_migration_conflict_for_different_users() -> None:
    plan = plan_legacy_oauth_migration(
        account_id="acct-1",
        display_name="LegacyName",
        canonical_user_id=uuid.uuid4(),
        legacy_user_id=uuid.uuid4(),
    )
    assert plan.action == "conflict"


def test_reconcile_legacy_oauth_account_renames_row() -> None:
    user_id = uuid.uuid4()
    account = SimpleNamespace(
        id=uuid.uuid4(),
        account_id="acct-1",
        oauth_name="LegacyName",
        access_token="token",
        account_email="user@example.com",
        expires_at=None,
        refresh_token=None,
    )
    user = SimpleNamespace(id=user_id, oauth_accounts=[account])
    user_db = AsyncMock()

    async def _lookup(oauth: str, _account_id: str) -> object:
        if oauth == KEY_DEFAULT:
            raise user_exceptions.UserNotFoundError()
        return user

    user_db.get_by_oauth_account = AsyncMock(side_effect=_lookup)
    user_db.update_oauth_account = AsyncMock(return_value=user)
    user_db.session = AsyncMock()

    async def _run() -> None:
        await reconcile_legacy_oauth_account(
            user_db,
            account_id="acct-1",
            display_name="LegacyName",
            provider_key=KEY_DEFAULT,
        )

    asyncio.run(_run())
    user_db.update_oauth_account.assert_awaited_once()
    assert user_db.update_oauth_account.await_args.args[2]["oauth_name"] == KEY_DEFAULT


def test_reconcile_legacy_oauth_account_dedupes_canonical_and_legacy_same_user() -> (
    None
):
    user_id = uuid.uuid4()
    canonical = SimpleNamespace(
        id=uuid.uuid4(),
        account_id="acct-1",
        oauth_name=KEY_DEFAULT,
        access_token="token",
        account_email="user@example.com",
        expires_at=None,
        refresh_token=None,
    )
    legacy = SimpleNamespace(
        id=uuid.uuid4(),
        account_id="acct-1",
        oauth_name="LegacyName",
        access_token="token",
        account_email="user@example.com",
        expires_at=None,
        refresh_token=None,
    )
    user = SimpleNamespace(id=user_id, oauth_accounts=[canonical, legacy])
    user_db = AsyncMock()
    user_db.get_by_oauth_account = AsyncMock(return_value=user)
    user_db.session = AsyncMock()
    user_db.session.delete = AsyncMock()
    user_db.session.commit = AsyncMock()

    async def _run() -> None:
        await reconcile_legacy_oauth_account(
            user_db,
            account_id="acct-1",
            display_name="LegacyName",
            provider_key=KEY_DEFAULT,
        )

    asyncio.run(_run())
    user_db.session.delete.assert_awaited_once_with(legacy)
    user_db.session.commit.assert_awaited_once()


def test_reconcile_leaves_unprovable_legacy_when_display_name_changed() -> None:
    user_id = uuid.uuid4()
    canonical = SimpleNamespace(
        id=uuid.uuid4(),
        account_id="acct-1",
        oauth_name=KEY_DEFAULT,
        access_token="token",
        account_email="user@example.com",
        expires_at=None,
        refresh_token=None,
    )
    legacy = SimpleNamespace(
        id=uuid.uuid4(),
        account_id="acct-1",
        oauth_name="OldDisplay",
        access_token="token",
        account_email="user@example.com",
        expires_at=None,
        refresh_token=None,
    )
    user = SimpleNamespace(id=user_id, oauth_accounts=[canonical, legacy])
    user_db = AsyncMock()
    user_db.get_by_oauth_account = AsyncMock(return_value=user)
    user_db.session = AsyncMock()
    user_db.session.delete = AsyncMock()
    user_db.session.commit = AsyncMock()
    user_db.update_oauth_account = AsyncMock()

    async def _run() -> None:
        await reconcile_legacy_oauth_account(
            user_db,
            account_id="acct-1",
            display_name="NewDisplay",
            provider_key=KEY_DEFAULT,
        )

    asyncio.run(_run())
    user_db.session.delete.assert_not_awaited()
    user_db.update_oauth_account.assert_not_awaited()


def test_reconcile_legacy_oauth_account_fails_closed_on_conflict() -> None:
    canonical_user = SimpleNamespace(id=uuid.uuid4(), oauth_accounts=[])
    legacy_user = SimpleNamespace(id=uuid.uuid4(), oauth_accounts=[])

    async def _lookup(oauth: str, _account_id: str) -> object:
        if oauth == KEY_DEFAULT:
            return canonical_user
        return legacy_user

    user_db = AsyncMock()
    user_db.get_by_oauth_account = AsyncMock(side_effect=_lookup)

    async def _run() -> None:
        with pytest.raises(OAuthProviderConflictError):
            await reconcile_legacy_oauth_account(
                user_db,
                account_id="acct-1",
                display_name="LegacyName",
                provider_key=KEY_DEFAULT,
            )

    asyncio.run(_run())


@pytest.fixture
def token_requests(monkeypatch: pytest.MonkeyPatch) -> list[httpx2.Request]:
    """Token requests that reach the provider. It refuses each code."""
    received: list[httpx2.Request] = []
    document = discovery_configuration_for_endpoint(ENDPOINT_DEFAULT) | {
        "jwks_uri": "https://idp.example/jwks"
    }
    real_async_client = httpx2.AsyncClient

    def _answer(request: httpx2.Request) -> httpx2.Response:
        if str(request.url) == ENDPOINT_DEFAULT:
            return httpx2.Response(200, json=document)
        received.append(request)
        return httpx2.Response(400, json={"error": "invalid_grant"})

    def _async_client(**kwargs: Any) -> httpx2.AsyncClient:
        return real_async_client(transport=httpx2.MockTransport(_answer), **kwargs)

    monkeypatch.setattr(oidc_client.httpx2, "AsyncClient", _async_client)
    # conftest.py replaces the client with a mock; this test needs the real one.
    monkeypatch.setattr("miramedia.auth.runtime.OpenID", oidc_client.OpenID)
    return received


@pytest.mark.parametrize(
    ("frontend_url", "registered"),
    [
        (
            "https://media.example.com",
            "https://media.example.com/api/v1/auth/oauth/callback",
        ),
        (
            "https://example.com/media/",
            "https://example.com/media/api/v1/auth/oauth/callback",
        ),
    ],
)
def test_provider_gets_the_configured_redirect_address(
    token_requests: list[httpx2.Request],
    override_dependency: Callable[..., None],
    frontend_url: str,
    registered: str,
) -> None:
    from miramedia.auth.users import get_user_manager
    from miramedia.main import app

    override_dependency(get_user_manager, lambda: None)
    auth_config = AuthConfig(
        openid_connect=OpenIdConfig(
            enabled=True,
            client_id="client-a",
            client_secret="secret",
            configuration_endpoint=ENDPOINT_DEFAULT,
        )
    )
    commit_auth_runtime_generation(
        asyncio.run(
            build_auth_runtime_generation(
                auth_config, BasicConfig(frontend_url=frontend_url)
            )
        )
    )

    client = TestClient(app, headers={"host": "attacker.example"})
    authorize = client.get("/api/v1/auth/oauth/authorize")
    query = parse_qs(urlsplit(authorize.json()["authorization_url"]).query)
    assert query["redirect_uri"] == [registered]

    # The cookies are Secure, so the client does not send them over http itself.
    cookies = "; ".join(
        header.split(";", 1)[0] for header in authorize.headers.get_list("set-cookie")
    )
    client.get(
        "/api/v1/auth/oauth/callback",
        params={"code": "auth-code", "state": query["state"][0]},
        headers={"cookie": cookies},
    )
    assert len(token_requests) == 1
    form = parse_qs(token_requests[0].content.decode())
    assert form["redirect_uri"] == [registered]
