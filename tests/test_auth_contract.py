"""Auth wire-format contract, pinned before fastapi-users is replaced.

The golden values below were produced by the fastapi-users based implementation
(fastapi-users 15.0.5, pwdlib 0.3.0). A replacement must accept them unchanged,
so users keep their passwords, sessions, and pending reset and verify links.

When the implementation changes, port the calls in these tests to the new API.
Do not regenerate the golden values or the OpenAPI fixture to make a test pass:
a change there is a breaking change for existing users or API clients.

Regenerate ``fixtures/auth_openapi_contract.json`` only for a deliberate API
change: ``uv run --python 3.13 python -m tests.test_auth_contract``.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import jwt
import pytest
from fastapi.testclient import TestClient

import miramedia.movies.models
import miramedia.shows.models  # noqa: F401
from miramedia.auth import exceptions as auth_exceptions
from miramedia.auth.passwords import PasswordHasher
from miramedia.auth.users import (
    SECRET,
    CachedJWTStrategy,
    UserManager,
    get_user_manager,
    invalidate_auth_cache,
)
from miramedia.database import get_session
from tests.fakes.auth import MemoryUserDatabase

GOLDEN_SECRET = "contract-golden-secret-not-for-production"
GOLDEN_USER_ID = uuid.UUID("5f0c8a52-3c1e-4f43-9a51-0d4a1c6b9e21")
GOLDEN_EMAIL = "golden@example.com"
GOLDEN_PASSWORD = "golden-password-1"

# pwdlib Argon2Hasher defaults (argon2id, m=65536, t=3, p=4).
GOLDEN_ARGON2_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$Lf+Ft84Bd8LY22ZtbBxkrA"
    "$R6V7PIBNQFvfDLqGw0kUUkddUULJM+ENpnagyVXmfn4"
)
# Legacy bcrypt hash; verifying it must return an argon2id upgrade.
GOLDEN_BCRYPT_HASH = "$2b$12$VDmJy6VCZzWMmpHmalGx2.OA0GsgPvtzRdSG1Pa7qT7rtMdCmpCJO"

# Session JWT (cookie and bearer). iat 1763100000, exp 4159896613 (year 2101).
GOLDEN_SESSION_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiI1ZjBjOGE1Mi0zYzFlLTRmNDMtOWE1MS0wZDRhMWM2YjllMjEiLCJhdWQiOlsiZmFz"
    "dGFwaS11c2VyczphdXRoIl0sImlhdCI6MTc2MzEwMDAwMCwiZXhwIjo0MTU5ODk2NjEzfQ."
    "jR5ZAne7KdH7VnqUqiEoIdy2_YyHxHFqLBL8Q02Y72M"
)
# Password-reset JWT for a user whose hashed_password is GOLDEN_ARGON2_HASH.
GOLDEN_RESET_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiI1ZjBjOGE1Mi0zYzFlLTRmNDMtOWE1MS0wZDRhMWM2YjllMjEiLCJwYXNzd29yZF9m"
    "Z3B0IjoiJGFyZ29uMmlkJHY9MTkkbT02NTUzNix0PTMscD00JEYrb2o5bjJpQklNbnBQbWg5dUtk"
    "R1EkSGNPVUdPUVJJZmkzZTFhWW1EUmVuMTE1M0hKSkJsb096dzlScjVjN1dNWSIsImF1ZCI6ImZh"
    "c3RhcGktdXNlcnM6cmVzZXQiLCJleHAiOjQxNTk4OTY2MTN9."
    "GpY0wvT2QaABz1-n4VsDV553jx1z7EnuAtKoFi2ywmw"
)
# Email-verification JWT for GOLDEN_EMAIL.
GOLDEN_VERIFY_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiI1ZjBjOGE1Mi0zYzFlLTRmNDMtOWE1MS0wZDRhMWM2YjllMjEiLCJlbWFpbCI6Imdv"
    "bGRlbkBleGFtcGxlLmNvbSIsImF1ZCI6ImZhc3RhcGktdXNlcnM6dmVyaWZ5IiwiZXhwIjo0MTU5"
    "ODk2NjEzfQ."
    "EFxXH1CFeqBTwjsk-MzcP2_3KYqUX2t3khi5KjeIv-I"
)

SESSION_AUDIENCE = ["fastapi-users:auth"]
RESET_AUDIENCE = "fastapi-users:reset"
VERIFY_AUDIENCE = "fastapi-users:verify"
SESSION_COOKIE = "fastapiusersauth"

OPENAPI_FIXTURE = Path(__file__).parent / "fixtures" / "auth_openapi_contract.json"
AUTH_PATH_PREFIXES = ("/api/v1/auth", "/api/v1/users")


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


class _ContractUserDatabase(MemoryUserDatabase):
    """Memory store plus the session that credential revocation writes to."""

    def __init__(self) -> None:
        super().__init__()
        self.session = AsyncMock()


def _golden_db(*, hashed_password: str = GOLDEN_ARGON2_HASH) -> _ContractUserDatabase:
    db = _ContractUserDatabase()
    user = db.add_local_user(
        email=GOLDEN_EMAIL, hashed_password=hashed_password, is_verified=False
    )
    db.users.pop(user.id)
    user.id = GOLDEN_USER_ID
    db.users[GOLDEN_USER_ID] = user
    return db


def _golden_manager(db: MemoryUserDatabase) -> UserManager:
    manager = UserManager(db)
    manager.reset_password_token_secret = GOLDEN_SECRET
    manager.verification_token_secret = GOLDEN_SECRET
    return manager


@pytest.fixture(autouse=True)
def _clear_auth_cache() -> Iterator[None]:
    invalidate_auth_cache()
    yield
    invalidate_auth_cache()


# --- Password hashes -------------------------------------------------------


def test_golden_argon2_hash_verifies_without_rehash() -> None:
    verified, updated = PasswordHasher().verify_and_update(
        GOLDEN_PASSWORD, GOLDEN_ARGON2_HASH
    )
    assert verified is True
    assert updated is None


def test_golden_bcrypt_hash_verifies_and_upgrades_to_argon2id() -> None:
    verified, updated = PasswordHasher().verify_and_update(
        GOLDEN_PASSWORD, GOLDEN_BCRYPT_HASH
    )
    assert verified is True
    assert updated is not None
    assert updated.startswith("$argon2id$v=19$m=65536,t=3,p=4$")


@pytest.mark.parametrize("stored", [GOLDEN_ARGON2_HASH, GOLDEN_BCRYPT_HASH])
def test_wrong_password_fails_for_both_hash_formats(stored: str) -> None:
    verified, _ = PasswordHasher().verify_and_update("wrong-password", stored)
    assert verified is False


def test_new_hashes_use_argon2id_defaults() -> None:
    assert (
        PasswordHasher()
        .hash(GOLDEN_PASSWORD)
        .startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    )


def test_login_with_legacy_bcrypt_hash_stores_argon2id() -> None:
    db = _golden_db(hashed_password=GOLDEN_BCRYPT_HASH)
    manager = _golden_manager(db)

    class _Credentials:
        username = GOLDEN_EMAIL
        password = GOLDEN_PASSWORD

    user = _run(manager.authenticate(_Credentials()))  # type: ignore[arg-type]

    assert user is not None
    assert user.hashed_password.startswith("$argon2id$")


# --- Session JWT -----------------------------------------------------------


def _golden_strategy(lifetime_seconds: int = 3600) -> CachedJWTStrategy:
    return CachedJWTStrategy(secret=GOLDEN_SECRET, lifetime_seconds=lifetime_seconds)


def test_golden_session_token_claims_and_header() -> None:
    assert jwt.get_unverified_header(GOLDEN_SESSION_TOKEN) == {
        "alg": "HS256",
        "typ": "JWT",
    }
    claims = jwt.decode(
        GOLDEN_SESSION_TOKEN,
        GOLDEN_SECRET,
        algorithms=["HS256"],
        audience=SESSION_AUDIENCE,
    )
    assert claims == {
        "sub": str(GOLDEN_USER_ID),
        "aud": SESSION_AUDIENCE,
        "iat": 1763100000,
        "exp": 4159896613,
    }


def test_golden_session_token_authenticates_user() -> None:
    db = _golden_db()
    db.users[GOLDEN_USER_ID].is_verified = True
    user = _run(
        _golden_strategy().read_token(GOLDEN_SESSION_TOKEN, _golden_manager(db))
    )
    assert user is not None
    assert user.id == GOLDEN_USER_ID


def test_new_session_token_has_the_golden_shape() -> None:
    db = _golden_db()
    token = _run(
        _golden_strategy(lifetime_seconds=900).write_token(db.users[GOLDEN_USER_ID])
    )
    assert jwt.get_unverified_header(token) == {"alg": "HS256", "typ": "JWT"}
    claims = jwt.decode(
        token, GOLDEN_SECRET, algorithms=["HS256"], audience=SESSION_AUDIENCE
    )
    assert set(claims) == {"sub", "aud", "iat", "exp", "jti"}
    assert claims["sub"] == str(GOLDEN_USER_ID)
    assert claims["aud"] == SESSION_AUDIENCE
    assert 899 <= claims["exp"] - claims["iat"] <= 901


def _forged(claims: dict[str, Any], *, key: str = GOLDEN_SECRET) -> str:
    return jwt.encode(claims, key, algorithm="HS256")


@pytest.mark.parametrize(
    "token",
    [
        pytest.param(GOLDEN_SESSION_TOKEN[:-2] + "xx", id="bad-signature"),
        pytest.param(
            _forged(
                {
                    "sub": str(GOLDEN_USER_ID),
                    "aud": [RESET_AUDIENCE],
                    "iat": 1763100000,
                    "exp": 4159896613,
                }
            ),
            id="reset-audience",
        ),
        pytest.param(
            _forged(
                {
                    "sub": str(GOLDEN_USER_ID),
                    "aud": SESSION_AUDIENCE,
                    "iat": 1763100000,
                    "exp": 1763100600,
                }
            ),
            id="expired",
        ),
        pytest.param(
            _forged(
                {
                    "sub": str(GOLDEN_USER_ID),
                    "aud": SESSION_AUDIENCE,
                    "iat": 1763100000,
                    "exp": 4159896613,
                },
                key="another-secret-of-the-same-length-xx",
            ),
            id="other-secret",
        ),
        pytest.param(
            jwt.encode(
                {
                    "sub": str(GOLDEN_USER_ID),
                    "aud": SESSION_AUDIENCE,
                    "iat": 1763100000,
                    "exp": 4159896613,
                },
                key=None,
                algorithm="none",
            ),
            id="alg-none",
        ),
    ],
)
def test_session_token_rejections(token: str) -> None:
    db = _golden_db()
    db.users[GOLDEN_USER_ID].is_verified = True
    assert _run(_golden_strategy().read_token(token, _golden_manager(db))) is None


# --- Reset and verify tokens -----------------------------------------------


def test_golden_reset_token_claims() -> None:
    claims = jwt.decode(
        GOLDEN_RESET_TOKEN,
        GOLDEN_SECRET,
        algorithms=["HS256"],
        audience=RESET_AUDIENCE,
    )
    assert set(claims) == {"sub", "password_fgpt", "aud", "exp"}
    assert claims["sub"] == str(GOLDEN_USER_ID)
    assert claims["aud"] == RESET_AUDIENCE


def test_golden_reset_token_resets_password_once() -> None:
    db = _golden_db()
    manager = _golden_manager(db)

    user = _run(manager.reset_password(GOLDEN_RESET_TOKEN, "new-password-123"))

    verified, _ = PasswordHasher().verify_and_update(
        "new-password-123", user.hashed_password
    )
    assert verified is True
    assert user.credentials_changed_at is not None
    # The fingerprint no longer matches the stored hash, so the link is spent.
    with pytest.raises(auth_exceptions.InvalidResetPasswordTokenError):
        _run(manager.reset_password(GOLDEN_RESET_TOKEN, "another-password-1"))


def test_golden_reset_token_rejected_after_password_change() -> None:
    db = _golden_db(hashed_password=PasswordHasher().hash("changed-password-1"))
    with pytest.raises(auth_exceptions.InvalidResetPasswordTokenError):
        _run(_golden_manager(db).reset_password(GOLDEN_RESET_TOKEN, "new-password-123"))


def test_golden_verify_token_claims() -> None:
    claims = jwt.decode(
        GOLDEN_VERIFY_TOKEN,
        GOLDEN_SECRET,
        algorithms=["HS256"],
        audience=VERIFY_AUDIENCE,
    )
    assert claims == {
        "sub": str(GOLDEN_USER_ID),
        "email": GOLDEN_EMAIL,
        "aud": VERIFY_AUDIENCE,
        "exp": 4159896613,
    }


def test_golden_verify_token_verifies_user() -> None:
    db = _golden_db()
    user = _run(_golden_manager(db).verify(GOLDEN_VERIFY_TOKEN))
    assert user.is_verified is True


def test_golden_verify_token_rejected_after_email_change() -> None:
    db = _golden_db()
    db.users[GOLDEN_USER_ID].email = "moved@example.com"
    with pytest.raises(auth_exceptions.InvalidVerifyTokenError):
        _run(_golden_manager(db).verify(GOLDEN_VERIFY_TOKEN))


# --- HTTP routes -----------------------------------------------------------

ROUTE_PASSWORD = "route-password-1"


@pytest.fixture
def route_db(
    override_dependency: Callable[[Callable, object], None],
) -> _ContractUserDatabase:
    from miramedia.main import (
        _login_limiter,
        _register_limiter,
        _reset_password_limiter,
        _verify_limiter,
    )

    for limiter in (
        _login_limiter,
        _reset_password_limiter,
        _register_limiter,
        _verify_limiter,
    ):
        limiter._buckets.clear()

    db = _ContractUserDatabase()
    password_hash = PasswordHasher().hash(ROUTE_PASSWORD)
    db.add_local_user(
        email="active@example.com", hashed_password=password_hash, is_verified=True
    )
    db.add_local_user(email="unverified@example.com", hashed_password=password_hash)
    db.add_local_user(
        email="inactive@example.com",
        hashed_password=password_hash,
        is_verified=True,
        is_active=False,
    )

    async def _manager() -> Any:
        yield UserManager(db)

    async def _session() -> Any:
        yield AsyncMock()

    override_dependency(get_user_manager, _manager)
    override_dependency(get_session, _session)
    return db


def _client() -> TestClient:
    from miramedia.main import app

    return TestClient(app, raise_server_exceptions=False)


def _login(client: TestClient, backend: str, email: str, password: str) -> Any:
    return client.post(
        f"/api/v1/auth/{backend}/login",
        data={"username": email, "password": password},
    )


@pytest.mark.usefixtures("route_db")
def test_cookie_login_sets_session_cookie() -> None:
    from miramedia.config import MiraMediaConfig

    response = _login(_client(), "cookie", "active@example.com", ROUTE_PASSWORD)

    assert response.status_code == 204
    set_cookie = response.headers["set-cookie"]
    name, _, rest = set_cookie.partition("=")
    token, _, attributes = rest.partition(";")
    assert name == SESSION_COOKIE
    parts = {part.strip().lower() for part in attributes.split(";")}
    assert "httponly" in parts
    assert "path=/" in parts
    assert "samesite=lax" in parts
    lifetime = MiraMediaConfig().auth.session_lifetime
    assert f"max-age={lifetime}" in parts
    claims = jwt.decode(token, SECRET, algorithms=["HS256"], audience=SESSION_AUDIENCE)
    assert set(claims) == {"sub", "aud", "iat", "exp", "jti"}


@pytest.mark.usefixtures("route_db")
def test_bearer_login_returns_access_token() -> None:
    response = _login(_client(), "jwt", "active@example.com", ROUTE_PASSWORD)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"access_token", "token_type"}
    assert body["token_type"] == "bearer"
    jwt.decode(
        body["access_token"], SECRET, algorithms=["HS256"], audience=SESSION_AUDIENCE
    )


@pytest.mark.parametrize("backend", ["cookie", "jwt"])
@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("active@example.com", "wrong-password"),
        ("nobody@example.com", ROUTE_PASSWORD),
        ("inactive@example.com", ROUTE_PASSWORD),
    ],
)
@pytest.mark.usefixtures("route_db")
def test_login_failures_return_bad_credentials(
    backend: str, email: str, password: str
) -> None:
    response = _login(_client(), backend, email, password)
    assert response.status_code == 400
    assert response.json() == {"detail": "LOGIN_BAD_CREDENTIALS"}


@pytest.mark.usefixtures("route_db")
def test_unverified_user_can_log_in() -> None:
    response = _login(_client(), "jwt", "unverified@example.com", ROUTE_PASSWORD)
    assert response.status_code == 200


def _bearer_for(client: TestClient, email: str) -> dict[str, str]:
    token = _login(client, "jwt", email, ROUTE_PASSWORD).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_current_user_status_codes(route_db: _ContractUserDatabase) -> None:
    client = _client()
    active = _bearer_for(client, "active@example.com")
    unverified = _bearer_for(client, "unverified@example.com")

    assert client.get("/api/v1/users/me").status_code == 401
    assert (
        client.get(
            "/api/v1/users/me", headers={"Authorization": "Bearer not-a-token"}
        ).status_code
        == 401
    )
    me = client.get("/api/v1/users/me", headers=active)
    assert me.status_code == 200
    assert me.json()["email"] == "active@example.com"
    # The users router does not require verification, so an unverified user can
    # read their own profile; routes that need a verified user return 403.
    assert client.get("/api/v1/users/me", headers=unverified).status_code == 200
    assert client.get("/api/v1/users/me/tokens", headers=unverified).status_code == 403
    other_id = next(iter(route_db.users))
    assert client.get(f"/api/v1/users/{other_id}", headers=active).status_code == 403


def test_deactivated_user_session_is_rejected(route_db: _ContractUserDatabase) -> None:
    client = _client()
    headers = _bearer_for(client, "active@example.com")
    user = next(u for u in route_db.users.values() if u.email == "active@example.com")
    user.is_active = False
    invalidate_auth_cache()

    assert client.get("/api/v1/users/me", headers=headers).status_code == 401


@pytest.mark.usefixtures("route_db")
def test_session_cookie_authenticates() -> None:
    client = _client()
    _login(client, "cookie", "active@example.com", ROUTE_PASSWORD)

    response = client.get("/api/v1/users/me")

    assert response.status_code == 200
    assert response.json()["email"] == "active@example.com"


@pytest.mark.usefixtures("route_db")
def test_cookie_logout_clears_session_cookie() -> None:
    client = _client()
    _login(client, "cookie", "active@example.com", ROUTE_PASSWORD)

    response = client.post("/api/v1/auth/cookie/logout")

    assert response.status_code == 204
    set_cookie = response.headers["set-cookie"]
    assert set_cookie.startswith(f"{SESSION_COOKIE}=")
    parts = {part.strip().lower() for part in set_cookie.split(";")}
    assert "max-age=0" in parts
    assert "path=/" in parts
    assert "httponly" in parts
    assert "samesite=lax" in parts


def test_patch_me_writes_the_stored_user_after_a_cached_read(
    route_db: _ContractUserDatabase,
) -> None:
    # Regression: the auth cache returns a detached copy of the user. Writing
    # to that copy made SQLAlchemy INSERT a duplicate row (409) instead of
    # updating the stored user, so password changes from Settings failed.
    client = _client()
    headers = _bearer_for(client, "active@example.com")
    assert client.get("/api/v1/users/me", headers=headers).status_code == 200

    response = client.patch(
        "/api/v1/users/me",
        json={"password": "changed-password-1", "current_password": ROUTE_PASSWORD},
        headers=headers,
    )

    assert response.status_code == 200
    stored = next(u for u in route_db.users.values() if u.email == "active@example.com")
    verified, _ = PasswordHasher().verify_and_update(
        "changed-password-1", stored.hashed_password
    )
    assert verified is True


@pytest.mark.usefixtures("route_db")
def test_forgot_password_does_not_reveal_unknown_email() -> None:
    response = _client().post(
        "/api/v1/auth/forgot-password", json={"email": "nobody@example.com"}
    )
    assert response.status_code == 202


@pytest.mark.parametrize(
    ("email", "work"),
    [
        ("active@example.com", ["session released", "hash", "mail"]),
        ("inactive@example.com", []),
        ("nobody@example.com", []),
    ],
)
def test_forgot_password_answers_before_the_slow_work(
    route_db: _ContractUserDatabase,
    monkeypatch: pytest.MonkeyPatch,
    email: str,
    work: list[str],
) -> None:
    from miramedia.config import MiraMediaConfig
    from miramedia.main import app

    events: list[str] = []

    def record_hash(_hasher: PasswordHasher, _password: str) -> str:
        events.append("hash")
        return "fingerprint"

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(PasswordHasher, "hash", record_hash)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **_kwargs: events.append("mail"),
    )
    session = AsyncMock()
    session.close.side_effect = lambda: events.append("session released")
    route_db.session = session

    async def recording_app(scope: Any, receive: Any, send: Any) -> None:
        async def record_send(message: Any) -> None:
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                events.append("answer")

        await app(scope, receive, record_send)

    response = TestClient(recording_app).post(
        "/api/v1/auth/forgot-password", json={"email": email}
    )

    assert response.status_code == 202
    assert response.json() is None
    assert events == ["answer", *work]


@pytest.mark.usefixtures("route_db")
def test_reset_password_bad_token() -> None:
    response = _client().post(
        "/api/v1/auth/reset-password",
        json={"token": "not-a-token", "password": "new-password-123"},
    )
    assert response.status_code == 400
    assert response.json() == {"detail": "RESET_PASSWORD_BAD_TOKEN"}


@pytest.mark.usefixtures("route_db")
def test_verify_bad_token() -> None:
    response = _client().post("/api/v1/auth/verify", json={"token": "not-a-token"})
    assert response.status_code == 400
    assert response.json() == {"detail": "VERIFY_USER_BAD_TOKEN"}


# --- OpenAPI ---------------------------------------------------------------


def _collect_refs(node: Any, found: set[str]) -> None:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            found.add(ref.rsplit("/", 1)[-1])
        for value in node.values():
            _collect_refs(value, found)
    elif isinstance(node, list):
        for value in node:
            _collect_refs(value, found)


def auth_openapi_projection() -> dict[str, Any]:
    """Auth and user paths, plus every component schema they reference."""
    from miramedia.main import app

    spec = app.openapi()
    paths = {
        path: item
        for path, item in spec["paths"].items()
        if path.startswith(AUTH_PATH_PREFIXES)
    }
    schemas = spec["components"]["schemas"]
    pending: set[str] = set()
    _collect_refs(paths, pending)
    selected: dict[str, Any] = {}
    while pending:
        name = pending.pop()
        if name in selected:
            continue
        selected[name] = schemas[name]
        _collect_refs(schemas[name], pending)
    return {
        "paths": paths,
        "schemas": dict(sorted(selected.items())),
        "securitySchemes": spec["components"].get("securitySchemes", {}),
    }


def test_auth_openapi_matches_contract() -> None:
    expected = json.loads(OPENAPI_FIXTURE.read_text())
    assert auth_openapi_projection() == expected


if __name__ == "__main__":
    OPENAPI_FIXTURE.write_text(
        json.dumps(auth_openapi_projection(), indent=2, sort_keys=True) + "\n"
    )
