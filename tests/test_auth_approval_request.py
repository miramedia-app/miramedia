"""POST /auth/request-verify-token asks the administrators to approve the account."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from miramedia.auth import users as users_module
from miramedia.auth.schemas import UserCreate
from miramedia.auth.users import UserManager
from tests.fakes.auth import MemoryUserDatabase


def _config(smtp_host: str = "smtp.example.com") -> SimpleNamespace:
    return SimpleNamespace(
        notifications=SimpleNamespace(smtp_config=SimpleNamespace(smtp_host=smtp_host)),
        misc=SimpleNamespace(frontend_url="https://media.example.com/"),
    )


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    users_module._approval_requests_sent.clear()
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(users_module, "MiraMediaConfig", _config)
    monkeypatch.setattr(
        users_module.miramedia.notifications.utils,
        "send_email",
        lambda **kwargs: calls.append(kwargs),
    )
    return calls


def _manager_with(*specs: tuple[str, bool, bool]) -> tuple[UserManager, list[Any]]:
    """Users as (email, is_superuser, is_active); returns the manager and users."""
    manager = UserManager(MemoryUserDatabase())

    async def create() -> list[Any]:
        created = []
        for email, superuser, active in specs:
            user = await manager.create(
                UserCreate(
                    email=email,
                    password="long-enough-password",
                    is_superuser=superuser,
                    is_active=active,
                    is_verified=superuser,
                ),
                safe=False,
            )
            created.append(user)
        return created

    return manager, asyncio.run(create())


def test_emails_every_active_administrator(sent: list[dict[str, Any]]) -> None:
    manager, (_, _, _, pending) = _manager_with(
        ("b-admin@example.com", True, True),
        ("a-admin@example.com", True, True),
        ("gone-admin@example.com", True, False),
        ("new@example.com", False, True),
    )

    asyncio.run(manager.request_verify(pending))

    assert [call["addressee"] for call in sent] == [
        "a-admin@example.com",
        "b-admin@example.com",
    ]
    html = sent[0]["html"]
    assert "new@example.com" in html
    assert "https://media.example.com/web/dashboard/system/users" in html
    assert sent[0]["subject"] == "MiraMedia - Account waiting for approval"


def test_never_sends_the_user_a_verify_token(sent: list[dict[str, Any]]) -> None:
    manager, (_, pending) = _manager_with(
        ("admin@example.com", True, True), ("new@example.com", False, True)
    )
    asyncio.run(manager.request_verify(pending))
    assert all(call["addressee"] != "new@example.com" for call in sent)
    assert all("token" not in call["html"].lower() for call in sent)


def test_sends_at_most_once_per_interval(sent: list[dict[str, Any]]) -> None:
    manager, (_, pending) = _manager_with(
        ("admin@example.com", True, True), ("new@example.com", False, True)
    )
    for _ in range(3):
        asyncio.run(manager.request_verify(pending))
    assert len(sent) == 1


def test_skips_without_smtp(
    sent: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(users_module, "MiraMediaConfig", lambda: _config(smtp_host=""))
    manager, (_, pending) = _manager_with(
        ("admin@example.com", True, True), ("new@example.com", False, True)
    )
    asyncio.run(manager.request_verify(pending))
    assert sent == []


def test_skips_without_an_active_administrator(sent: list[dict[str, Any]]) -> None:
    manager, (pending,) = _manager_with(("new@example.com", False, True))
    asyncio.run(manager.request_verify(pending))
    assert sent == []


def test_one_failing_address_does_not_stop_the_others(
    sent: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def send_email(**kwargs: Any) -> None:
        if kwargs["addressee"] == "a-admin@example.com":
            msg = "SMTP refused"
            raise OSError(msg)
        sent.append(kwargs)

    monkeypatch.setattr(
        users_module.miramedia.notifications.utils, "send_email", send_email
    )
    manager, (_, _, pending) = _manager_with(
        ("a-admin@example.com", True, True),
        ("b-admin@example.com", True, True),
        ("new@example.com", False, True),
    )
    asyncio.run(manager.request_verify(pending))
    assert [call["addressee"] for call in sent] == ["b-admin@example.com"]


def _signup(manager: UserManager, email: str) -> Any:
    """The signup form: ``safe=True`` drops privileged fields."""
    return asyncio.run(
        manager.create(
            UserCreate(email=email, password="long-enough-password"), safe=True
        )
    )


def test_signup_emails_the_administrators(sent: list[dict[str, Any]]) -> None:
    manager, _ = _manager_with(("admin@example.com", True, True))
    _signup(manager, "new@example.com")
    assert [call["addressee"] for call in sent] == ["admin@example.com"]
    assert "new@example.com" in sent[0]["html"]


def test_admin_created_account_sends_nothing(sent: list[dict[str, Any]]) -> None:
    # _manager_with creates through the admin path (safe=False), unverified included.
    _manager_with(
        ("admin@example.com", True, True), ("invited@example.com", False, True)
    )
    assert sent == []


def test_signup_promoted_by_admin_emails_sends_nothing(
    sent: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        users_module,
        "get_live_auth_config",
        lambda: SimpleNamespace(admin_emails=["boss@example.com"]),
    )

    async def grant(_session: object) -> bool:
        return True

    monkeypatch.setattr(users_module, "should_grant_admin_emails_superuser", grant)
    manager, _ = _manager_with(("admin@example.com", True, True))
    user = _signup(manager, "boss@example.com")
    assert user.is_verified
    assert sent == []


@pytest.mark.parametrize(("verified", "emails"), [(False, 1), (True, 0)])
def test_new_oidc_account_asks_only_when_unverified(
    sent: list[dict[str, Any]], verified: bool, emails: int
) -> None:
    manager, _ = _manager_with(("admin@example.com", True, True))
    asyncio.run(
        manager.oauth_callback(
            "oidc",
            "access-token",
            "account-1",
            "sso@example.com",
            is_verified_by_default=verified,
        )
    )
    assert len(sent) == emails
