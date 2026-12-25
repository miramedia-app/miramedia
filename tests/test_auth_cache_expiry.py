"""Tests for CachedJWTStrategy auth-cache expiry on hits."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from miramedia.auth.db import User
from miramedia.auth.tokens import SESSION_AUDIENCE
from miramedia.auth.users import (
    CachedJWTStrategy,
    UserManager,
    _detached_user_copy,
    _token_cache_key,
    _user_cache,
    invalidate_auth_cache,
)
from tests.fakes.auth import MemoryUserDatabase

_TEST_SECRET = "test-jwt-cache-secret-of-32-bytes-or-more"


def _make_user() -> User:
    user = User()
    user.id = uuid.uuid4()
    user.email = "cache-test@example.com"
    user.is_active = True
    user.is_verified = True
    user.is_superuser = False
    user.hashed_password = "hashed"
    user.oauth_accounts = []
    return user


class _FakeUserManager:
    def __init__(self, user: User) -> None:
        self.user = user
        self.get_calls = 0
        self.user_db = MemoryUserDatabase()

    def parse_id(self, user_id: str) -> uuid.UUID:
        return uuid.UUID(user_id)

    async def get(self, user_id: uuid.UUID) -> User:  # noqa: ARG002
        self.get_calls += 1
        return self.user


@pytest.fixture(autouse=True)
def _clear_auth_cache() -> None:
    invalidate_auth_cache()
    yield
    invalidate_auth_cache()


def test_cache_hit_skips_user_manager_get() -> None:
    user = _make_user()
    manager = _FakeUserManager(user)
    strategy = CachedJWTStrategy(secret=_TEST_SECRET, lifetime_seconds=3600)
    token = asyncio.run(strategy.write_token(user))

    first = asyncio.run(strategy.read_token(token, manager))
    second = asyncio.run(strategy.read_token(token, manager))

    assert first is not None
    assert second is not None
    assert manager.get_calls == 1


def test_expired_cached_token_is_rejected() -> None:
    user = _make_user()
    manager = _FakeUserManager(user)
    strategy = CachedJWTStrategy(secret=_TEST_SECRET, lifetime_seconds=3600)
    expired_at = datetime.now(UTC) - timedelta(seconds=10)
    token = jwt.encode(
        {
            "sub": str(user.id),
            "aud": ["fastapi-users:auth"],
            "exp": expired_at,
        },
        _TEST_SECRET,
        algorithm="HS256",
    )
    key = _token_cache_key(token)
    assert key is not None
    _user_cache[key] = (_detached_user_copy(user), expired_at.timestamp(), None)

    result = asyncio.run(strategy.read_token(token, manager))

    assert result is None
    assert manager.get_calls == 0


def test_invalidate_auth_cache_evicts_tuple_entries() -> None:
    user = _make_user()
    manager = _FakeUserManager(user)
    strategy = CachedJWTStrategy(secret=_TEST_SECRET, lifetime_seconds=3600)
    token = asyncio.run(strategy.write_token(user))

    asyncio.run(strategy.read_token(token, manager))
    assert len(_user_cache) == 1

    invalidate_auth_cache(user.id)

    assert len(_user_cache) == 0


class _DeletingUserDatabase(MemoryUserDatabase):
    """In-memory store that removes users on delete; optional forced failure."""

    def __init__(self, *, fail_delete: bool = False) -> None:
        super().__init__()
        self.fail_delete = fail_delete

    async def delete(self, user: User) -> None:
        if self.fail_delete:
            msg = "simulated delete failure"
            raise RuntimeError(msg)
        self.users.pop(user.id, None)


def _session_token(*, user_id: uuid.UUID, iat: int, secret: str) -> str:
    exp = datetime.now(UTC) + timedelta(hours=1)
    return jwt.encode(
        {
            "sub": str(user_id),
            "aud": SESSION_AUDIENCE,
            "iat": iat,
            "exp": exp,
        },
        secret,
        algorithm="HS256",
    )


def test_delete_user_invalidates_cached_session_tokens() -> None:
    db = _DeletingUserDatabase()
    target = db.add_local_user(email="delete-me@example.com")
    other = db.add_local_user(email="other@example.com", is_superuser=True)
    manager = UserManager(db)
    strategy = CachedJWTStrategy(secret=_TEST_SECRET, lifetime_seconds=3600)

    token_normal = _session_token(
        user_id=target.id, iat=1_700_000_000, secret=_TEST_SECRET
    )
    token_super = _session_token(
        user_id=target.id, iat=1_700_000_100, secret=_TEST_SECRET
    )
    assert token_normal != token_super

    assert asyncio.run(strategy.read_token(token_normal, manager)) is not None
    stored = db.users[target.id]
    stored.is_superuser = True
    super_cached = asyncio.run(strategy.read_token(token_super, manager))
    assert super_cached is not None
    assert super_cached.is_superuser

    other_token = _session_token(
        user_id=other.id, iat=1_700_000_200, secret=_TEST_SECRET
    )
    other_user = asyncio.run(strategy.read_token(other_token, manager))
    assert other_user is not None
    assert other_user.id == other.id

    asyncio.run(manager.delete(target))

    assert asyncio.run(strategy.read_token(token_normal, manager)) is None
    assert asyncio.run(strategy.read_token(token_super, manager)) is None
    assert asyncio.run(strategy.read_token(other_token, manager)) is not None


def test_failed_delete_keeps_cached_session_usable() -> None:
    db = _DeletingUserDatabase(fail_delete=True)
    user = db.add_local_user(email="still-here@example.com")
    manager = UserManager(db)
    strategy = CachedJWTStrategy(secret=_TEST_SECRET, lifetime_seconds=3600)
    token = _session_token(user_id=user.id, iat=1_700_000_300, secret=_TEST_SECRET)

    assert asyncio.run(strategy.read_token(token, manager)) is not None

    with pytest.raises(RuntimeError, match="simulated delete failure"):
        asyncio.run(manager.delete(user))

    still_valid = asyncio.run(strategy.read_token(token, manager))
    assert still_valid is not None
    assert still_valid.id == user.id
