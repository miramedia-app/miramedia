"""Local email changes and OIDC login must not invent account ownership."""

from __future__ import annotations

import asyncio

import pytest

import miramedia.movies.models
import miramedia.shows.models  # noqa: F401
from miramedia.auth.exceptions import UserAlreadyExistsError
from miramedia.auth.schemas import UserUpdate
from miramedia.auth.users import UserManager
from tests.fakes.auth import STORED_LOCAL_HASH, MemoryUserDatabase

LOCAL_EMAIL = "local@example.com"
NEW_EMAIL = "moved@example.com"
OTHER_EMAIL = "other@example.com"
PROVIDER = "oidc-test"
ACCOUNT_ID = "provider-account-1"


def _manager(user_db: MemoryUserDatabase) -> UserManager:
    return UserManager(user_db)


def test_safe_same_email_update_stays_unverified() -> None:
    async def _run() -> None:
        user_db = MemoryUserDatabase()
        user = user_db.add_local_user(email=LOCAL_EMAIL, is_verified=False)
        updated = await _manager(user_db).update(
            UserUpdate(email=LOCAL_EMAIL),
            user,
            safe=True,
        )

        assert updated.email == LOCAL_EMAIL
        assert updated.is_verified is False
        assert updated.hashed_password == STORED_LOCAL_HASH
        assert updated.credentials_changed_at is None

    asyncio.run(_run())


def test_safe_email_change_stays_unverified() -> None:
    async def _run() -> None:
        user_db = MemoryUserDatabase()
        user = user_db.add_local_user(email=LOCAL_EMAIL, is_verified=False)
        updated = await _manager(user_db).update(
            UserUpdate(email=NEW_EMAIL, is_verified=True),
            user,
            safe=True,
        )

        assert updated.email == NEW_EMAIL
        assert updated.is_verified is False
        assert updated.hashed_password == STORED_LOCAL_HASH
        assert updated.is_superuser is False
        assert updated.credentials_changed_at is None

    asyncio.run(_run())


def test_verified_user_email_change_clears_verification() -> None:
    async def _run() -> None:
        user_db = MemoryUserDatabase()
        user = user_db.add_local_user(email=LOCAL_EMAIL, is_verified=True)
        updated = await _manager(user_db).update(
            UserUpdate(email=NEW_EMAIL),
            user,
            safe=True,
        )

        assert updated.email == NEW_EMAIL
        assert updated.is_verified is False
        assert updated.hashed_password == STORED_LOCAL_HASH

    asyncio.run(_run())


def test_safe_update_cannot_set_is_verified() -> None:
    async def _run() -> None:
        user_db = MemoryUserDatabase()
        user = user_db.add_local_user(email=LOCAL_EMAIL, is_verified=False)
        updated = await _manager(user_db).update(
            UserUpdate(is_verified=True),
            user,
            safe=True,
        )

        assert updated.is_verified is False
        assert updated.email == LOCAL_EMAIL

    asyncio.run(_run())


def test_privileged_update_can_verify_user() -> None:
    async def _run() -> None:
        user_db = MemoryUserDatabase()
        user = user_db.add_local_user(email=LOCAL_EMAIL, is_verified=False)
        updated = await _manager(user_db).update(
            UserUpdate(is_verified=True),
            user,
            safe=False,
        )

        assert updated.is_verified is True
        assert updated.email == LOCAL_EMAIL
        assert updated.is_superuser is False
        assert updated.hashed_password == STORED_LOCAL_HASH

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("is_verified", "is_superuser"),
    [
        (False, False),
        (True, False),
        (True, True),
    ],
)
def test_email_only_oauth_collision_is_rejected(
    is_verified: bool,
    is_superuser: bool,
) -> None:
    async def _run() -> None:
        user_db = MemoryUserDatabase()
        user = user_db.add_local_user(
            email=LOCAL_EMAIL,
            is_verified=is_verified,
            is_superuser=is_superuser,
        )
        with pytest.raises(UserAlreadyExistsError):
            await _manager(user_db).oauth_callback(
                PROVIDER,
                "new-access-token",
                ACCOUNT_ID,
                LOCAL_EMAIL,
                associate_by_email=False,
                is_verified_by_default=True,
            )

        assert user.oauth_accounts == []
        assert user.hashed_password == STORED_LOCAL_HASH
        assert user.is_verified is is_verified
        assert user.is_superuser is is_superuser
        assert user.is_active is True
        assert len(user_db.users) == 1

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("associate_by_email", "is_verified_by_default"),
    [
        (False, False),
        (True, True),
    ],
)
def test_known_oauth_account_logs_in_without_email_reassociation(
    associate_by_email: bool,
    is_verified_by_default: bool,
) -> None:
    async def _run() -> None:
        user_db = MemoryUserDatabase()
        linked = user_db.add_local_user(email=LOCAL_EMAIL, is_verified=False)
        other = user_db.add_local_user(
            email=OTHER_EMAIL,
            is_verified=True,
            is_superuser=True,
        )
        account = user_db.attach_oauth_account(
            linked,
            oauth_name=PROVIDER,
            account_id=ACCOUNT_ID,
            account_email=LOCAL_EMAIL,
        )
        result = await _manager(user_db).oauth_callback(
            PROVIDER,
            "new-access-token",
            ACCOUNT_ID,
            OTHER_EMAIL,
            associate_by_email=associate_by_email,
            is_verified_by_default=is_verified_by_default,
        )

        assert result.id == linked.id
        assert linked.is_verified is False
        assert linked.email == LOCAL_EMAIL
        assert linked.hashed_password == STORED_LOCAL_HASH
        assert len(linked.oauth_accounts) == 1
        assert account.access_token == "new-access-token"
        assert other.oauth_accounts == []
        assert other.is_superuser is True
        assert other.hashed_password == STORED_LOCAL_HASH
        assert len(user_db.users) == 2

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("is_verified_by_default", "expected_verified"),
    [
        (True, True),
        (False, False),
    ],
)
def test_new_oauth_account_verification_follows_provider_flag(
    is_verified_by_default: bool,
    expected_verified: bool,
) -> None:
    async def _run() -> None:
        user_db = MemoryUserDatabase()
        user_db.add_local_user(email=OTHER_EMAIL, is_superuser=True)
        created = await _manager(user_db).oauth_callback(
            PROVIDER,
            "new-access-token",
            ACCOUNT_ID,
            NEW_EMAIL,
            associate_by_email=False,
            is_verified_by_default=is_verified_by_default,
        )

        assert created.email == NEW_EMAIL
        assert created.is_verified is expected_verified
        assert created.is_active is True
        assert created.hashed_password
        assert len(created.oauth_accounts) == 1
        assert created.oauth_accounts[0].account_id == ACCOUNT_ID
        assert created.oauth_accounts[0].oauth_name == PROVIDER
        assert len(user_db.users) == 2

    asyncio.run(_run())
