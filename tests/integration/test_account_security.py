"""PostgreSQL tests for account uniqueness, session revocation, and the admin guard."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from miramedia.auth.db import UserDatabase
from miramedia.auth.exceptions import UserAlreadyExistsError

pytestmark = pytest.mark.integration


def _user(email: str, **flags: bool) -> dict[str, object]:
    return {"email": email, "hashed_password": "x", **flags}


def test_an_address_in_another_case_is_taken(db, run_async) -> None:
    async def _run() -> None:
        users = UserDatabase(db)
        await users.create(_user("ada@example.com"))
        with pytest.raises(UserAlreadyExistsError):
            await users.create(_user("ADA@example.com"))
        assert await users.get_by_email("Ada@Example.com") is not None

    run_async(_run())


def test_a_revoked_session_stays_revoked_until_it_expires(db, run_async) -> None:
    async def _run() -> None:
        users = UserDatabase(db)
        now = datetime.now(UTC)
        await users.revoke_session("a" * 64, now - timedelta(seconds=5))
        await users.revoke_session("b" * 64, now + timedelta(hours=1))
        await users.revoke_session("b" * 64, now + timedelta(hours=1))
        assert await users.is_session_revoked("b" * 64)
        assert not await users.is_session_revoked("a" * 64)

    run_async(_run())


def test_other_active_superuser(db, run_async) -> None:
    async def _run() -> None:
        users = UserDatabase(db)
        first = await users.create(_user("one@example.com", is_superuser=True))
        await users.create(_user("off@example.com", is_superuser=True, is_active=False))
        assert not await users.has_other_active_superuser({first.id})
        second = await users.create(_user("two@example.com", is_superuser=True))
        assert await users.has_other_active_superuser({first.id})
        assert not await users.has_other_active_superuser([first.id, second.id])
        assert await users.has_other_active_superuser([uuid.uuid4()])

    run_async(_run())
