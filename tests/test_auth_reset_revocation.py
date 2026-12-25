"""Unit tests for password-reset session and API token revocation."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import jwt
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import miramedia.movies.models
import miramedia.shows.models  # noqa: F401
from miramedia.auth.db import (
    OAuthAccount,
    RevokedSession,
    User,
    UserDatabase,
    UserSession,
)
from miramedia.auth.exceptions import InvalidResetPasswordTokenError
from miramedia.auth.passwords import PasswordHasher
from miramedia.auth.schemas import UserUpdate
from miramedia.auth.second_factor import UserSecondFactor
from miramedia.auth.tokens import SESSION_AUDIENCE, encode_jwt
from miramedia.auth.users import (
    CachedJWTStrategy,
    UserManager,
    invalidate_auth_cache,
)
from tests.fakes.auth import MemoryUserDatabase

_SECRET = "test-signing-key-of-32-bytes-or-more"


@pytest.fixture(autouse=True)
def _clear_auth_cache() -> None:
    invalidate_auth_cache()
    yield
    invalidate_auth_cache()


def _make_user(
    *,
    credentials_changed_at: datetime | None = None,
) -> User:
    user = User()
    user.id = uuid.uuid4()
    user.email = "user@example.com"
    user.is_active = True
    user.is_superuser = False
    user.is_verified = True
    user.oauth_accounts = []
    user.credentials_changed_at = credentials_changed_at
    return user


def _make_user_manager(user: User) -> UserManager:
    manager = MagicMock(spec=UserManager)
    manager.parse_id = lambda user_id: uuid.UUID(str(user_id))
    manager.get = AsyncMock(return_value=user)
    manager.user_db = MemoryUserDatabase()
    return manager


def _make_strategy() -> CachedJWTStrategy:
    return CachedJWTStrategy(secret=_SECRET, lifetime_seconds=3600)


def test_jwt_minted_before_reset_is_rejected() -> None:
    async def _run() -> None:
        strategy = _make_strategy()
        user = _make_user(credentials_changed_at=None)
        manager = _make_user_manager(user)

        token = await strategy.write_token(user)
        user.credentials_changed_at = datetime.now(UTC) + timedelta(seconds=5)

        assert await strategy.read_token(token, manager) is None

    asyncio.run(_run())


def _token_issued_at(user: User, iat: int) -> str:
    return encode_jwt(
        {"sub": str(user.id), "aud": SESSION_AUDIENCE, "iat": iat}, _SECRET, 3600
    )


@pytest.mark.parametrize(
    ("seconds_before_change", "accepted"),
    # ``iat`` has whole seconds, so a login later in the second of the change
    # carries an ``iat`` that is a fraction before it.
    [(30, False), (1, False), (0, True)],
)
def test_jwt_is_rejected_when_issued_before_the_second_of_the_change(
    seconds_before_change: int, accepted: bool
) -> None:
    changed_at = datetime.now(UTC).replace(microsecond=900_000)
    user = _make_user(credentials_changed_at=changed_at)
    token = _token_issued_at(user, int(changed_at.timestamp()) - seconds_before_change)

    result = asyncio.run(_make_strategy().read_token(token, _make_user_manager(user)))

    assert (result is not None) is accepted


def test_jwt_minted_after_reset_is_accepted() -> None:
    async def _run() -> None:
        strategy = _make_strategy()
        user = _make_user(
            credentials_changed_at=datetime.now(UTC) - timedelta(seconds=1)
        )
        manager = _make_user_manager(user)

        token = await strategy.write_token(user)

        result = await strategy.read_token(token, manager)
        assert result is not None
        assert result.id == user.id

    asyncio.run(_run())


def test_legacy_token_without_iat_accepted_when_no_credentials_change() -> None:
    async def _run() -> None:
        strategy = _make_strategy()
        user = _make_user(credentials_changed_at=None)
        manager = _make_user_manager(user)

        token = encode_jwt(
            {"sub": str(user.id), "aud": SESSION_AUDIENCE},
            _SECRET,
            3600,
        )

        result = await strategy.read_token(token, manager)
        assert result is not None
        assert result.id == user.id

    asyncio.run(_run())


def test_legacy_token_without_iat_rejected_after_credentials_change() -> None:
    async def _run() -> None:
        strategy = _make_strategy()
        user = _make_user(credentials_changed_at=datetime.now(UTC))
        manager = _make_user_manager(user)

        token = encode_jwt(
            {"sub": str(user.id), "aud": SESSION_AUDIENCE},
            _SECRET,
            3600,
        )

        assert await strategy.read_token(token, manager) is None

    asyncio.run(_run())


def test_cache_invalidation_allows_stale_token_rejection() -> None:
    async def _run() -> None:
        strategy = _make_strategy()
        user = _make_user(credentials_changed_at=None)
        manager = _make_user_manager(user)

        token = await strategy.write_token(user)
        first_read = await strategy.read_token(token, manager)
        assert first_read is not None

        user.credentials_changed_at = datetime.now(UTC) + timedelta(seconds=5)
        invalidate_auth_cache(user.id)

        assert await strategy.read_token(token, manager) is None

    asyncio.run(_run())


def test_write_token_includes_iat_claim() -> None:
    async def _run() -> None:
        strategy = _make_strategy()
        user = _make_user()

        token = await strategy.write_token(user)
        payload = jwt.decode(
            token, options={"verify_signature": False}, algorithms=["HS256"]
        )

        assert "iat" in payload

    asyncio.run(_run())


class _AsyncSession:
    """The async calls that the auth code uses, over a real sync SQLite session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, instance: object) -> None:
        self._session.add(instance)

    async def execute(self, statement: Any) -> Any:
        return self._session.execute(statement)

    async def scalar(self, statement: Any) -> Any:
        return self._session.scalar(statement)

    async def commit(self) -> None:
        self._session.commit()

    async def refresh(self, instance: object) -> None:
        self._session.refresh(instance)

    async def close(self) -> None:
        self._session.close()


class _Store:
    """User rows in SQLite; each manager gets its own session, as each request does."""

    old_password = "old-password-123"
    email = "user@example.com"

    def __init__(self, path: Path) -> None:
        self.engine = create_engine(f"sqlite:///{path}")
        User.metadata.create_all(
            self.engine,
            tables=[
                User.__table__,
                OAuthAccount.__table__,
                UserSecondFactor.__table__,
                UserSession.__table__,
                RevokedSession.__table__,
            ],
        )
        with self.engine.begin() as connection:
            # The mapped table has a JSONB column, which SQLite cannot create.
            connection.execute(text("CREATE TABLE user_api_tokens (user_id CHAR(32))"))
            connection.execute(
                text("CREATE TABLE calendar_feed_tokens (user_id CHAR(32))")
            )
        self.sessions: list[Session] = []
        self.user_id = uuid.uuid4()
        session = self._session()
        session.add(
            User(
                id=self.user_id,
                email=self.email,
                hashed_password=PasswordHasher().hash(self.old_password),
            )
        )
        session.commit()
        with self.engine.begin() as connection:
            for table in ("user_api_tokens", "calendar_feed_tokens"):
                connection.execute(
                    text(f"INSERT INTO {table} VALUES (:user_id)"),  # noqa: S608
                    {"user_id": self.user_id.hex},
                )

    def _session(self) -> Session:
        session = Session(self.engine, expire_on_commit=False, autoflush=False)
        self.sessions.append(session)
        return session

    def manager(self) -> UserManager:
        return UserManager(UserDatabase(_AsyncSession(self._session())))

    def stored_user(self) -> User:
        user = self._session().get(User, self.user_id)
        assert user is not None
        return user

    def api_token_count(self) -> int:
        with self.engine.connect() as connection:
            return connection.scalar(
                text(
                    "SELECT (SELECT count(*) FROM user_api_tokens)"
                    " + (SELECT count(*) FROM calendar_feed_tokens)"
                )
            )

    def reset_token(self) -> str:
        """Request a reset and return the token that the user would get by email."""
        manager = self.manager()
        tokens: list[str] = []

        async def capture(_user: User, token: str) -> None:
            tokens.append(token)

        manager.on_after_forgot_password = capture

        async def request() -> None:
            await manager.forgot_password(await manager.get(self.user_id))

        asyncio.run(request())
        return tokens[0]

    def close(self) -> None:
        for session in self.sessions:
            session.close()
        self.engine.dispose()


@pytest.fixture
def store(tmp_path: Path) -> Iterator[_Store]:
    store = _Store(tmp_path / "auth.sqlite")
    yield store
    store.close()


def _password_matches(user: User, password: str) -> bool:
    return PasswordHasher().verify_and_update(password, user.hashed_password)[0]


def test_reset_password_changes_password_and_revokes_credentials(store: _Store) -> None:
    token = store.reset_token()

    asyncio.run(store.manager().reset_password(token, "new-password-123"))

    user = store.stored_user()
    assert _password_matches(user, "new-password-123")
    assert user.credentials_changed_at is not None
    assert store.api_token_count() == 0


def test_update_password_changes_password_and_revokes_credentials(
    store: _Store,
) -> None:
    async def _run() -> None:
        manager = store.manager()
        await manager.update(
            UserUpdate(password="new-password-123"), await manager.get(store.user_id)
        )

    asyncio.run(_run())

    user = store.stored_user()
    assert _password_matches(user, "new-password-123")
    assert user.credentials_changed_at is not None
    assert store.api_token_count() == 0


def test_concurrent_resets_with_one_token_succeed_once(store: _Store) -> None:
    token = store.reset_token()
    passwords = ["first-password-1", "second-password-2"]

    async def _run() -> list[Any]:
        # Both requests read the old hash before one of them writes.
        both_read = asyncio.Barrier(2)
        managers = [store.manager(), store.manager()]
        for manager in managers:
            validate = manager.validate_password

            async def validate_after_both_read(
                *args: Any, validate: Any = validate, **kwargs: Any
            ) -> None:
                await both_read.wait()
                await validate(*args, **kwargs)

            manager.validate_password = validate_after_both_read
        return await asyncio.gather(
            *(
                manager.reset_password(token, password)
                for manager, password in zip(managers, passwords, strict=True)
            ),
            return_exceptions=True,
        )

    results = asyncio.run(asyncio.wait_for(_run(), timeout=30))

    failures = [r for r in results if isinstance(r, BaseException)]
    assert [type(f) for f in failures] == [InvalidResetPasswordTokenError]
    winner = passwords[next(i for i, r in enumerate(results) if isinstance(r, User))]
    assert _password_matches(store.stored_user(), winner)


@pytest.mark.parametrize("action", ["update", "reset"])
def test_interrupted_password_change_still_ends_old_sessions(
    store: _Store, action: str
) -> None:
    token = store.reset_token()

    async def interrupted(*_args: Any, **_kwargs: Any) -> None:
        msg = "process stopped"
        raise RuntimeError(msg)

    async def _run() -> None:
        manager = store.manager()
        manager.on_after_update = interrupted
        manager.on_after_reset_password = interrupted
        if action == "reset":
            await manager.reset_password(token, "new-password-123")
        else:
            await manager.update(
                UserUpdate(password="new-password-123"),
                await manager.get(store.user_id),
            )

    with pytest.raises(RuntimeError, match="process stopped"):
        asyncio.run(_run())

    user = store.stored_user()
    assert _password_matches(user, "new-password-123")
    assert user.credentials_changed_at is not None


def test_on_after_update_without_password_does_not_revoke(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        manager = UserManager.__new__(UserManager)
        user = _make_user()

        update_calls: list[dict[str, Any]] = []
        execute_calls: list[Any] = []
        commit_calls: list[None] = []
        cache_invalidations: list[uuid.UUID | None] = []

        async def fake_update(updated_user: User, update_dict: dict[str, Any]) -> User:
            update_calls.append(update_dict)
            return updated_user

        session = MagicMock()
        session.execute = AsyncMock(side_effect=lambda stmt: execute_calls.append(stmt))
        session.commit = AsyncMock(side_effect=lambda: commit_calls.append(None))

        user_db = MagicMock()
        user_db.update = fake_update
        user_db.session = session
        manager.user_db = user_db

        monkeypatch.setattr(
            "miramedia.auth.users.invalidate_auth_cache",
            lambda user_id=None: cache_invalidations.append(user_id),
        )

        await manager.on_after_update(user, {"is_active": False})

        assert not any("credentials_changed_at" in call for call in update_calls)
        assert len(execute_calls) == 0
        assert len(commit_calls) == 0
        assert cache_invalidations == [user.id]

    asyncio.run(_run())
