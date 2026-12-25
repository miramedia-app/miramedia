"""API-key auth for the Sonarr/Radarr compatibility shim."""

from __future__ import annotations

import secrets

from fastapi import HTTPException, Request, status

from miramedia.auth.api_tokens import find_api_token
from miramedia.auth.token_scopes import (
    API_TOKEN_PREFIX,
    SCOPE_LIBRARY_READ,
    effective_token_scopes,
)
from miramedia.config import MiraMediaConfig
from miramedia.rate_limit import SlidingWindowLimiter, effective_budget

_failed_auth_limiter = SlidingWindowLimiter(
    max_requests=effective_budget(30), window_seconds=60.0
)


def _configured_shim_api_key() -> str:
    return MiraMediaConfig().subtitles.bazarr.shim_api_key


def _is_shim_key(provided: str) -> bool:
    configured = _configured_shim_api_key()
    # Bytes, because ``compare_digest`` raises for non-ASCII text.
    return bool(configured) and secrets.compare_digest(
        provided.encode("utf-8"), configured.encode("utf-8")
    )


async def _is_library_token(provided: str) -> bool:
    """True for a personal API token of an administrator with ``library:read``.

    The answers contain the absolute file paths of the server, which the normal
    API shows to nobody.
    """
    match = await find_api_token(provided)
    return (
        match is not None
        and match.user.is_verified
        and match.user.is_superuser
        and SCOPE_LIBRARY_READ in effective_token_scopes(match.scopes)
    )


async def require_shim_api_key(request: Request) -> None:
    """Accept the shim key of Bazarr, or a personal API token with ``library:read``.

    Bazarr sends ``?apikey=...`` on every request. A personal token works only in
    the header ``X-Api-Key``, because access logs can contain the query.
    """
    header = request.headers.get("X-Api-Key") or ""
    provided = request.query_params.get("apikey") or header
    accepted = _is_shim_key(provided)
    if not accepted and provided == header and header.startswith(API_TOKEN_PREFIX):
        accepted = await _is_library_token(header)
    if not accepted:
        client_host = request.client.host if request.client else "unknown"
        _failed_auth_limiter.check(client_host)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )
