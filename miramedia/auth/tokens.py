"""Signed JWT helpers for session, reset, verify and OAuth state tokens.

HS256 with the app's ``auth.token_secret``. The audience strings keep the
names that fastapi-users gave them, so tokens issued before the change stay
valid.
"""

# ruff: noqa: S105 -- audience names, not secrets

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

JWT_ALGORITHM = "HS256"
SESSION_AUDIENCE = ["fastapi-users:auth"]
RESET_PASSWORD_TOKEN_AUDIENCE = "fastapi-users:reset"
VERIFY_USER_TOKEN_AUDIENCE = "fastapi-users:verify"
OAUTH_STATE_TOKEN_AUDIENCE = "fastapi-users:oauth-state"


def encode_jwt(
    claims: dict[str, Any], secret: str, lifetime_seconds: int | None = None
) -> str:
    """Sign ``claims``; add ``exp`` when ``lifetime_seconds`` is set and non-zero."""
    payload = dict(claims)
    if lifetime_seconds:
        payload["exp"] = datetime.now(UTC) + timedelta(seconds=lifetime_seconds)
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


def decode_jwt(token: str, secret: str, audience: list[str]) -> dict[str, Any]:
    """Verify signature, ``exp`` and audience; raise ``jwt.PyJWTError`` if invalid."""
    return jwt.decode(token, secret, audience=audience, algorithms=[JWT_ALGORITHM])
