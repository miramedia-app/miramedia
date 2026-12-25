"""First-visit setup: the first account is the administrator, created once.

No install starts with an account that has a known password.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable, Iterator
from pathlib import Path
from typing import Any, Self
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import miramedia.movies.models
import miramedia.shows.models  # noqa: F401
from miramedia.auth.config import OpenIdConfig
from miramedia.auth.db import (
    OAuthAccount,
    RevokedSession,
    User,
    UserDatabase,
    UserSession,
)
from miramedia.auth.exceptions import SetupCompleteError, SetupRequiredError
from miramedia.auth.passwords import PasswordHasher
from miramedia.auth.runtime import (
    FORCE_PASSWORD_LOGIN_ENV,
    AuthRuntimeGeneration,
    auth_runtime_store,
    initialize_auth_runtime,
    reset_auth_runtime_for_tests,
)
from miramedia.auth.second_factor import UserSecondFactor
from miramedia.auth.users import UserManager
from miramedia.config import MiraMediaConfig
from miramedia.database import get_session
from miramedia.settings.service import apply_live_config_from_overrides
from tests.oauth_test_helpers import ENDPOINT_DEFAULT

SETUP = "/api/v1/auth/setup"
REGISTER = "/api/v1/auth/register"
EMAIL = "owner@example.com"
PASSWORD = "first-visit-password"
BODY = {"email": EMAIL, "password": PASSWORD}


class _AsyncSession:
    """The async calls that the auth code uses, over a real sync SQLite session.

    SQLite has no advisory locks, so ``advisory_lock`` stands in: the lock
    statement takes it, and the end of the transaction releases it.
    """

    def __init__(self, session: Session, advisory_lock: asyncio.Lock) -> None:
        self._session = session
        self._advisory_lock = advisory_lock
        self._holds_lock = False

    @property
    def in_transaction(self) -> bool:
        return self._session.in_transaction()

    def _end_transaction(self) -> None:
        if self._holds_lock:
            self._holds_lock = False
            self._advisory_lock.release()

    def add(self, instance: object) -> None:
        self._session.add(instance)

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if "pg_advisory_xact_lock" in str(statement):
            await self._advisory_lock.acquire()
            self._holds_lock = True
            return None
        await asyncio.sleep(0)
        return self._session.execute(statement, params)

    async def scalar(self, statement: Any) -> Any:
        result = self._session.scalar(statement)
        await asyncio.sleep(0)
        return result

    async def commit(self) -> None:
        self._session.commit()
        self._end_transaction()

    async def rollback(self) -> None:
        self._session.rollback()
        self._end_transaction()

    async def refresh(self, instance: object) -> None:
        self._session.refresh(instance)

    async def close(self) -> None:
        self._session.close()
        self._end_transaction()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()


class _Store:
    """User rows in SQLite; each request gets its own session."""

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
        self.advisory_lock = asyncio.Lock()

    def session(self) -> Self:
        return _AsyncSession(
            Session(self.engine, expire_on_commit=False, autoflush=False),
            self.advisory_lock,
        )

    def manager(self, hasher: PasswordHasher | None = None) -> UserManager:
        return UserManager(UserDatabase(self.session()), hasher)  # type: ignore[arg-type]

    def add_user(self, email: str = "existing@example.com") -> None:
        with Session(self.engine) as session:
            session.add(User(email=email, hashed_password="hash"))
            session.commit()

    def users(self) -> list[User]:
        with Session(self.engine, expire_on_commit=False) as session:
            return list(session.query(User).all())


@pytest.fixture
def store(tmp_path: Path) -> Iterator[_Store]:
    store = _Store(tmp_path / "auth.sqlite")
    yield store
    store.engine.dispose()


@pytest.fixture
def client(
    store: _Store,
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    from miramedia.main import _login_limiter, _register_limiter, app

    _login_limiter._buckets.clear()
    _register_limiter._buckets.clear()
    monkeypatch.setattr(MiraMediaConfig().auth, "allow_registration", True)

    async def _session() -> AsyncGenerator[_AsyncSession]:
        async with store.session() as session:
            yield session

    override_dependency(get_session, _session)
    return TestClient(app, raise_server_exceptions=False)


# --- Status and setup routes -------------------------------------------------


def test_status_says_only_if_setup_is_necessary(
    client: TestClient, store: _Store
) -> None:
    response = client.get(SETUP)
    assert response.status_code == 200
    assert response.json() == {"setup_required": True}

    store.add_user()

    assert client.get(SETUP).json() == {"setup_required": False}


def test_setup_creates_the_administrator_who_can_then_sign_in(
    client: TestClient, store: _Store, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = client.post(SETUP, json=BODY)

    assert response.status_code == 201
    # The page sends the user to the normal sign-in.
    assert "set-cookie" not in response.headers
    assert "token" not in response.text
    (user,) = store.users()
    assert user.email == EMAIL
    assert (user.is_superuser, user.is_active, user.is_verified) == (True, True, True)
    assert user.hashed_password.startswith("$argon2id$")
    assert PASSWORD not in caplog.text
    assert EMAIL not in caplog.text

    assert client.get(SETUP).json() == {"setup_required": False}
    login = client.post(
        "/api/v1/auth/jwt/login", data={"username": EMAIL, "password": PASSWORD}
    )
    assert login.status_code == 200


@pytest.mark.parametrize("email", [EMAIL, "other@example.com"])
def test_setup_works_only_once(client: TestClient, store: _Store, email: str) -> None:
    assert client.post(SETUP, json=BODY).status_code == 201

    # The answer is the same for a known and an unknown address, and it comes
    # before the password check.
    for password in ("another-password", "short"):
        response = client.post(SETUP, json={"email": email, "password": password})
        assert response.status_code == 409
        assert response.json() == {"detail": "SETUP_ALREADY_COMPLETE"}
    assert len(store.users()) == 1


@pytest.mark.parametrize("password", ["short", EMAIL.upper()])
def test_setup_applies_the_password_policy(
    client: TestClient, store: _Store, password: str
) -> None:
    response = client.post(SETUP, json={"email": EMAIL, "password": password})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "SETUP_INVALID_PASSWORD"
    assert response.json()["detail"]["reason"].startswith("Password must")
    assert store.users() == []


def test_setup_refuses_a_bad_address(client: TestClient, store: _Store) -> None:
    response = client.post(SETUP, json={"email": "owner", "password": PASSWORD})
    assert response.status_code == 422
    assert store.users() == []


def test_setup_ignores_other_fields(client: TestClient, store: _Store) -> None:
    response = client.post(SETUP, json={**BODY, "is_active": False})
    assert response.status_code == 201
    assert store.users()[0].is_active is True


def test_setup_is_rate_limited_but_the_status_is_not(client: TestClient) -> None:
    from miramedia.main import _LOGIN_BUDGET

    weak = {"email": EMAIL, "password": "short"}
    for _ in range(_LOGIN_BUDGET):
        assert client.post(SETUP, json=weak).status_code == 400
        assert client.get(SETUP).status_code == 200
    assert client.post(SETUP, json=weak).status_code == 429
    assert client.get(SETUP).status_code == 200


def _hash_in_step(monkeypatch: pytest.MonkeyPatch, parties: int) -> None:
    """Make parallel requests finish the hash together and then race to create."""
    arrived = 0
    all_arrived = asyncio.Event()

    async def _hash(_hasher: PasswordHasher, _password: str) -> str:
        nonlocal arrived
        arrived += 1
        if arrived >= parties:
            all_arrived.set()
        await all_arrived.wait()
        return "hash"

    monkeypatch.setattr("miramedia.auth.users.hash_password", _hash)


def test_parallel_setup_gives_one_account(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hash_in_step(monkeypatch, 4)

    async def _run() -> list[User | BaseException]:
        return await asyncio.gather(
            *(
                store.manager().create_first_admin(f"owner{n}@example.com", PASSWORD)
                for n in range(4)
            ),
            return_exceptions=True,
        )

    results = asyncio.run(_run())

    assert sum(isinstance(result, User) for result in results) == 1
    assert sum(isinstance(result, SetupCompleteError) for result in results) == 3
    assert len(store.users()) == 1


def test_no_database_transaction_is_open_during_the_password_hash(
    store: _Store,
) -> None:
    open_during_hash: list[bool] = []

    class _Hasher(PasswordHasher):
        def hash(self, password: str) -> str:
            open_during_hash.append(manager.user_db.session.in_transaction)  # type: ignore[attr-defined]
            return f"hash-{len(password)}"

    manager = store.manager(_Hasher())
    asyncio.run(manager.create_first_admin(EMAIL, PASSWORD))

    assert open_during_hash == [False]


# --- Self-registration ---------------------------------------------------------


def test_registration_waits_for_the_setup(client: TestClient, store: _Store) -> None:
    signup = {"email": "guest@example.com", "password": "guest-password"}
    refused = client.post(REGISTER, json=signup)
    assert refused.status_code == 403
    assert refused.json() == {"detail": "SETUP_REQUIRED"}
    assert store.users() == []

    assert client.post(SETUP, json=BODY).status_code == 201

    assert client.post(REGISTER, json=signup).status_code == 201
    guest = next(u for u in store.users() if u.email == signup["email"])
    assert (guest.is_superuser, guest.is_verified) == (False, False)


# --- Provider login --------------------------------------------------------------


def _provider_login(
    store: _Store, account_id: str, *, is_admin: bool, verified: bool = True
) -> User:
    return asyncio.run(
        store.manager().oauth_callback(
            "https://idp.example.com",
            account_id,
            f"{account_id}@example.com",
            is_verified_by_default=verified,
            is_admin=is_admin,
        )
    )


def test_provider_login_without_admin_group_cannot_take_the_first_account(
    store: _Store,
) -> None:
    with pytest.raises(SetupRequiredError):
        _provider_login(store, "guest", is_admin=False)
    assert store.users() == []


@pytest.mark.parametrize("verified", [True, False])
def test_provider_admin_becomes_the_first_administrator(
    store: _Store, verified: bool
) -> None:
    user = _provider_login(store, "boss", is_admin=True, verified=verified)

    # An unverified administrator could not use the app, and nobody else could
    # approve the account.
    assert (user.is_superuser, user.is_active, user.is_verified) == (True, True, True)
    assert _provider_login(store, "boss", is_admin=True).id == user.id
    assert len(store.users()) == 1
    # After that, other provider accounts are normal accounts.
    guest = _provider_login(store, "guest", is_admin=False)
    assert guest.is_superuser is False


@pytest.mark.parametrize("winner", ["setup", "provider"])
def test_provider_admin_and_setup_in_parallel_give_one_first_account(
    store: _Store, monkeypatch: pytest.MonkeyPatch, winner: str
) -> None:
    _hash_in_step(monkeypatch, 2)
    create_first = UserDatabase.create_first

    async def _create_first(db: UserDatabase, columns: dict[str, Any]) -> User | None:
        # Both requests saw an empty table; let the winner take the lock first.
        if ("oauth_accounts" in columns) != (winner == "provider"):
            await asyncio.sleep(0.05)
        return await create_first(db, columns)

    monkeypatch.setattr(UserDatabase, "create_first", _create_first)

    async def _run() -> list[User | BaseException]:
        return await asyncio.gather(
            store.manager().create_first_admin(EMAIL, PASSWORD),
            store.manager().oauth_callback(
                "https://idp.example.com",
                "boss",
                "boss@example.com",
                is_admin=True,
            ),
            return_exceptions=True,
        )

    setup, provider = asyncio.run(_run())

    # A provider account that comes second is a normal account; the group sync
    # after it sets the role.
    assert isinstance(provider, User)
    assert provider.is_superuser is (winner == "provider")
    assert isinstance(setup, User if winner == "setup" else SetupCompleteError)
    assert sum(user.is_superuser for user in store.users()) == 1


# --- Password login off ------------------------------------------------------------


def test_setup_with_password_login_off_needs_the_override(
    client: TestClient, store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = MiraMediaConfig().auth.model_copy(
        update={
            "openid_connect": OpenIdConfig(enabled=True, disable_password_login=True)
        }
    )
    monkeypatch.setattr("miramedia.auth.runtime.get_live_auth_config", lambda: auth)
    monkeypatch.delenv(FORCE_PASSWORD_LOGIN_ENV, raising=False)
    reset_auth_runtime_for_tests()
    auth_runtime_store.swap(
        AuthRuntimeGeneration(
            generation_id=0,
            oidc_enabled=True,
            provider_name="IdP",
            account_provider_name="idp",
            client=MagicMock(),
        )
    )
    try:
        assert client.get(SETUP).json() == {"setup_required": True}
        refused = client.post(SETUP, json=BODY)
        assert refused.status_code == 403
        assert "Password login is disabled" in refused.json()["detail"]
        assert store.users() == []

        monkeypatch.setenv(FORCE_PASSWORD_LOGIN_ENV, "1")
        assert client.post(SETUP, json=BODY).status_code == 201
    finally:
        reset_auth_runtime_for_tests()


def _start_with_provider(
    monkeypatch: pytest.MonkeyPatch, *, disable_password_login: bool, provider: str
) -> None:
    """Start with a provider that is ``up``, ``down`` or ``disabled``."""
    if provider == "down":

        def _down(**_kwargs: object) -> MagicMock:
            msg = "discovery failed"
            raise RuntimeError(msg)

        monkeypatch.setattr("miramedia.auth.runtime.OpenID", _down)
    monkeypatch.delenv(FORCE_PASSWORD_LOGIN_ENV, raising=False)
    apply_live_config_from_overrides(
        {
            "auth": {
                "allow_registration": True,
                "email_password_resets": True,
                "openid_connect": {
                    "enabled": provider != "disabled",
                    "client_id": "client-a",
                    "client_secret": "secret",
                    "configuration_endpoint": ENDPOINT_DEFAULT,
                    "disable_password_login": disable_password_login,
                },
            }
        }
    )
    asyncio.run(initialize_auth_runtime())
    assert auth_runtime_store.get_active().oidc_enabled is (provider == "up")


def _account_route_statuses(client: TestClient, store: _Store) -> dict[str, int]:
    """Status of each route that creates an account or sets a password."""
    from miramedia.main import _reset_password_limiter

    _reset_password_limiter._buckets.clear()
    statuses = {"setup": client.post(SETUP, json=BODY).status_code}
    if not store.users():
        store.add_user()
    accounts = len(store.users())
    signup = {"email": "guest@example.com", "password": "guest-password"}
    statuses["sign-up"] = client.post(REGISTER, json=signup).status_code
    assert len(store.users()) == accounts + (statuses["sign-up"] == 201)
    statuses["forgot"] = client.post(
        "/api/v1/auth/forgot-password", json={"email": "nobody@example.com"}
    ).status_code
    statuses["reset"] = client.post(
        "/api/v1/auth/reset-password",
        json={"token": "bad-token", "password": "another-password"},
    ).status_code
    return statuses


_REFUSED = {"setup": 403, "sign-up": 403, "forgot": 403, "reset": 403}
# "reset" passes the guard and then refuses the bad token.
_OPEN = {"setup": 201, "sign-up": 201, "forgot": 202, "reset": 400}


@pytest.mark.parametrize("provider", ["up", "down", "disabled"])
def test_account_routes_stay_closed_when_the_operator_turned_password_login_off(
    client: TestClient,
    store: _Store,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
) -> None:
    _start_with_provider(monkeypatch, disable_password_login=True, provider=provider)
    assert _account_route_statuses(client, store) == _REFUSED


def test_override_variable_opens_the_account_routes(
    client: TestClient, store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start_with_provider(monkeypatch, disable_password_login=True, provider="down")
    monkeypatch.setenv(FORCE_PASSWORD_LOGIN_ENV, "1")
    assert _account_route_statuses(client, store) == _OPEN


@pytest.mark.parametrize("provider", ["up", "down", "disabled"])
def test_account_routes_work_when_password_login_is_on(
    client: TestClient,
    store: _Store,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
) -> None:
    _start_with_provider(monkeypatch, disable_password_login=False, provider=provider)
    assert _account_route_statuses(client, store) == _OPEN


@pytest.mark.parametrize(
    ("provider", "expected"), [("up", 403), ("down", 200), ("disabled", 200)]
)
def test_password_login_comes_back_only_without_a_loaded_provider(
    client: TestClient,
    store: _Store,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    expected: int,
) -> None:
    asyncio.run(store.manager().create_first_admin(EMAIL, PASSWORD))
    _start_with_provider(monkeypatch, disable_password_login=True, provider=provider)
    login = client.post(
        "/api/v1/auth/jwt/login", data={"username": EMAIL, "password": PASSWORD}
    )
    assert login.status_code == expected


@pytest.mark.parametrize(
    ("disable_password_login", "provider", "password_login", "accounts", "setup"),
    [
        pytest.param(True, "up", False, False, True, id="provider-only"),
        pytest.param(True, "down", True, False, False, id="provider-only-down"),
        pytest.param(True, "disabled", True, False, False, id="provider-only-disabled"),
        pytest.param(False, "up", True, True, True, id="both"),
        pytest.param(False, "down", True, True, True, id="both-down"),
    ],
)
def test_public_answers_agree_with_the_routes(
    client: TestClient,
    store: _Store,
    monkeypatch: pytest.MonkeyPatch,
    disable_password_login: bool,
    provider: str,
    password_login: bool,
    accounts: bool,
    setup: bool,
) -> None:
    _start_with_provider(
        monkeypatch, disable_password_login=disable_password_login, provider=provider
    )
    metadata = client.get("/api/v1/auth/metadata").json()
    assert metadata["password_login"] is password_login
    assert metadata["allow_registration"] is accounts
    assert metadata["password_reset"] is accounts
    assert bool(metadata["oauth_providers"]) is (provider == "up")
    # Without a loaded provider and without the form, nobody can do the setup now.
    assert client.get(SETUP).json() == {"setup_required": setup}

    statuses = _account_route_statuses(client, store)
    assert (statuses["sign-up"] == 201) is accounts
    assert (statuses["setup"] == 201) is accounts


def test_setup_is_offered_again_when_the_provider_is_back(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as outage:
        _start_with_provider(outage, disable_password_login=True, provider="down")
        assert client.get(SETUP).json() == {"setup_required": False}
    monkeypatch.delenv(FORCE_PASSWORD_LOGIN_ENV, raising=False)
    asyncio.run(initialize_auth_runtime())

    # The page then shows only the provider button, for an admin_groups member.
    assert client.get(SETUP).json() == {"setup_required": True}
    metadata = client.get("/api/v1/auth/metadata").json()
    assert metadata["password_login"] is False
    assert len(metadata["oauth_providers"]) == 1


# --- Startup -------------------------------------------------------------------------


@pytest.mark.parametrize("existing", [False, True])
def test_startup_creates_no_account(
    store: _Store,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    existing: bool,
) -> None:
    from miramedia.startup import start_persistence
    from tests.test_startup_partial_failure import _patched_persistence

    if existing:
        store.add_user()
    monkeypatch.setattr("miramedia.startup.init_engine", lambda _config: None)
    monkeypatch.setattr("miramedia.database.SessionLocal", store.session)
    monkeypatch.setenv("MIRAMEDIA_EVENT_BRIDGE_DISABLED", "true")

    async def _run() -> None:
        async with _patched_persistence(fail_after_subscriber=False):
            await start_persistence()

    with caplog.at_level(logging.DEBUG):
        asyncio.run(_run())

    emails = [user.email for user in store.users()]
    assert emails == (["existing@example.com"] if existing else [])
    assert "password" not in caplog.text.lower()
