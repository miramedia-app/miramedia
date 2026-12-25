"""Account rules: current password, server-side logout, and the last administrator."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest

from miramedia.auth.config import OpenIdConfig
from miramedia.auth.exceptions import (
    InvalidCurrentPasswordError,
    LastSuperuserError,
)
from miramedia.auth.oidc_roles import sync_superuser_from_groups
from miramedia.auth.passwords import password_hasher
from miramedia.auth.schemas import OwnUserUpdate, UserUpdate
from miramedia.auth.users import CachedJWTStrategy, UserManager, invalidate_auth_cache
from tests.fakes.auth import MemoryUserDatabase

PASSWORD = "current-password-1"
SECRET = "test-secret-with-enough-length-for-hs256"


class _Db(MemoryUserDatabase):
    def __init__(self) -> None:
        super().__init__()
        self.session = AsyncMock()

    async def delete(self, user: Any) -> None:
        self.users.pop(user.id)


@pytest.fixture(autouse=True)
def _clear_auth_cache() -> None:
    invalidate_auth_cache()


@pytest.fixture
def db() -> _Db:
    return _Db()


def _user(db: _Db, email: str = "ada@example.com", **flags: bool) -> Any:
    return db.add_local_user(
        email=email,
        hashed_password=password_hasher.hash(PASSWORD),
        is_verified=True,
        **flags,
    )


@pytest.mark.parametrize(
    "change", [{"email": "new@example.com"}, {"password": "another-password-2"}]
)
@pytest.mark.parametrize("current", [None, "", "wrong-password"])
def test_an_open_session_alone_cannot_change_the_login(
    db: _Db, change: dict[str, str], current: str | None
) -> None:
    user = _user(db)
    before = (user.email, user.hashed_password)
    with pytest.raises(InvalidCurrentPasswordError):
        asyncio.run(
            UserManager(db).update_own(
                OwnUserUpdate(**change, current_password=current), user
            )
        )
    assert (user.email, user.hashed_password) == before


def test_the_current_password_permits_the_change(db: _Db) -> None:
    user = _user(db)
    asyncio.run(
        UserManager(db).update_own(
            OwnUserUpdate(email="new@example.com", current_password=PASSWORD), user
        )
    )
    assert user.email == "new@example.com"
    assert not hasattr(user, "current_password")


def test_a_user_can_change_the_case_of_the_own_address(db: _Db) -> None:
    user = _user(db)
    asyncio.run(
        UserManager(db).update_own(
            OwnUserUpdate(email="Ada@example.com", current_password=PASSWORD), user
        )
    )
    assert user.email == "Ada@example.com"
    assert user.is_verified


def test_logout_ends_a_copied_token_and_no_other_session(db: _Db) -> None:
    user = _user(db)
    manager = UserManager(db)
    strategy = CachedJWTStrategy(secret=SECRET, lifetime_seconds=3600)

    async def _run() -> None:
        copied = await strategy.write_token(user)
        other = await strategy.write_token(user)
        assert await strategy.read_token(copied, manager) is not None
        await strategy.destroy_token(copied, manager)
        assert await strategy.read_token(copied, manager) is None
        invalidate_auth_cache()
        assert await strategy.read_token(copied, manager) is None
        assert await strategy.read_token(other, manager) is not None

    asyncio.run(_run())


@pytest.mark.parametrize("change", [{"is_superuser": False}, {"is_active": False}])
def test_the_last_active_administrator_stays(db: _Db, change: dict[str, bool]) -> None:
    admin = _user(db, is_superuser=True)
    _user(db, "off@example.com", is_superuser=True, is_active=False)
    manager = UserManager(db)

    with pytest.raises(LastSuperuserError):
        asyncio.run(manager.update(UserUpdate(**change), admin))
    with pytest.raises(LastSuperuserError):
        asyncio.run(manager.delete(admin))
    assert admin.is_superuser
    assert admin.is_active
    assert admin.id in db.users

    _user(db, "second@example.com", is_superuser=True)
    asyncio.run(manager.update(UserUpdate(**change), admin))
    asyncio.run(manager.delete(admin))


def test_group_sync_keeps_the_last_administrator(db: _Db) -> None:
    admin = _user(db, is_superuser=True)
    oidc = OpenIdConfig(admin_groups=["admins"], groups_claim="groups")
    result = asyncio.run(
        sync_superuser_from_groups(UserManager(db), admin, {"groups": []}, oidc)
    )
    assert result.is_superuser
