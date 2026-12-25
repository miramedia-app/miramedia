"""Auth runtime lifecycle: staged OIDC activation, atomic swaps, request snapshots."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
from collections.abc import AsyncGenerator
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Literal

from fastapi import HTTPException, Request, status
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from miramedia.auth.config import AuthConfig, OpenIdConfig
from miramedia.auth.oauth_identity import (
    OpenIdIssuerResolutionError,
    provider_identity_from_openid_configuration,
)
from miramedia.auth.oidc_client import OIDCConfigurationError, OpenID
from miramedia.config import BasicConfig, MiraMediaConfig
from miramedia.settings.service import build_isolated_config

log = logging.getLogger(__name__)

OAUTH_ROUTE_NAME = "oidc"
OIDC_CONFIG_INVALID_DETAIL = "OpenID Connect provider configuration is invalid."
_oauth_runtime_ctx: ContextVar[AuthRuntimeGeneration | None] = ContextVar(
    "auth_oidc_runtime_generation", default=None
)


class AuthRuntimeActivationError(Exception):
    """Prospective auth runtime could not be built or activated."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or OIDC_CONFIG_INVALID_DETAIL)


@dataclass(frozen=True, slots=True)
class AuthRuntimeGeneration:
    """Immutable OIDC runtime generation swapped atomically."""

    generation_id: int
    oidc_enabled: bool
    provider_name: str
    account_provider_name: str
    openid_issuer: str = ""
    client: OpenID | None = None
    configuration_endpoint: str = ""
    cookie_secure: bool = False
    frontend_url: str = ""
    session_lifetime: int = 3600


def join_frontend_path(frontend_url: str, path: str) -> str:
    """Join frontend base URL and relative path without missing/double slashes."""
    return f"{frontend_url.rstrip('/')}/{path.lstrip('/')}"


class AuthRuntimeStore:
    """Thread-safe holder for the active OIDC runtime generation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_id = 1
        self._active = AuthRuntimeGeneration(
            generation_id=0,
            oidc_enabled=False,
            provider_name="",
            account_provider_name="",
            openid_issuer="",
            client=None,
            configuration_endpoint="",
            cookie_secure=False,
            frontend_url="",
            session_lifetime=3600,
        )

    def get_active(self) -> AuthRuntimeGeneration:
        return self._active

    def swap(self, prospective: AuthRuntimeGeneration) -> AuthRuntimeGeneration:
        with self._lock:
            activated = replace(prospective, generation_id=self._next_id)
            self._next_id += 1
            self._active = activated
            return activated

    def restore(self, generation: AuthRuntimeGeneration) -> AuthRuntimeGeneration:
        with self._lock:
            self._active = generation
            return self._active

    def reset_for_tests(self) -> AuthRuntimeGeneration:
        with self._lock:
            self._next_id = 1
            self._active = AuthRuntimeGeneration(
                generation_id=0,
                oidc_enabled=False,
                provider_name="",
                account_provider_name="",
                openid_issuer="",
                client=None,
                cookie_secure=False,
                frontend_url="",
                session_lifetime=3600,
            )
            return self._active


auth_runtime_store = AuthRuntimeStore()


def get_live_auth_config() -> AuthConfig:
    return MiraMediaConfig().auth


FORCE_PASSWORD_LOGIN_ENV = "MIRAMEDIA_FORCE_PASSWORD_LOGIN"  # noqa: S105 -- env var name


def password_accounts_enabled() -> bool:
    """Whether setup, sign-up and password reset are open.

    Only the operator decides this. The state of the provider must not, else an
    outage lets a visitor create an account, or even the first administrator.
    """
    if os.environ.get(FORCE_PASSWORD_LOGIN_ENV) == "1":
        return True
    return not get_live_auth_config().openid_connect.disable_password_login


def password_login_enabled() -> bool:
    """Return False only while OIDC is active and password login is disabled.

    When the OIDC provider is disabled or its configuration does not activate,
    login with an existing password stays available, so a broken provider cannot
    lock everyone out. ``MIRAMEDIA_FORCE_PASSWORD_LOGIN=1`` restores it in any case.
    """
    return (
        password_accounts_enabled() or not auth_runtime_store.get_active().oidc_enabled
    )


def preview_auth_config(overrides: dict) -> AuthConfig:
    """Build prospective auth settings without mutating the live singleton."""
    return build_isolated_config(overrides).auth


def _build_openid_client_sync(oidc: OpenIdConfig) -> OpenID:
    scopes = ["openid", "email", "profile"]
    scopes += [s for s in oidc.extra_scopes if s not in scopes]
    client = OpenID(
        base_scopes=scopes,
        client_id=oidc.client_id,
        client_secret=oidc.client_secret,
        name=oidc.name,
        openid_configuration_endpoint=oidc.configuration_endpoint,
    )
    log.info("Configured OIDC provider: %s", oidc.name)
    return client


def _cookie_secure_from_config(auth: AuthConfig, misc: BasicConfig) -> bool:
    if auth.cookie_secure is not None:
        return auth.cookie_secure
    return str(misc.frontend_url).startswith("https://")


async def build_auth_runtime_generation(
    auth_config: AuthConfig,
    misc_config: BasicConfig,
    *,
    log_failure: bool = True,
) -> AuthRuntimeGeneration:
    """Validate/build a prospective OIDC runtime off the async event loop."""
    cookie_secure = _cookie_secure_from_config(auth_config, misc_config)
    frontend_url = str(misc_config.frontend_url)
    session_lifetime = auth_config.session_lifetime
    oidc = auth_config.openid_connect
    if not oidc.enabled:
        return AuthRuntimeGeneration(
            generation_id=0,
            oidc_enabled=False,
            provider_name="",
            account_provider_name="",
            openid_issuer="",
            client=None,
            cookie_secure=cookie_secure,
            frontend_url=frontend_url,
            session_lifetime=session_lifetime,
        )
    try:
        client = await asyncio.to_thread(_build_openid_client_sync, oidc)
        openid_issuer, provider_key = provider_identity_from_openid_configuration(
            client.openid_configuration
        )
    except OpenIdIssuerResolutionError as exc:
        raise AuthRuntimeActivationError() from exc
    except AuthRuntimeActivationError:
        raise
    except Exception as exc:
        if log_failure:
            log.warning(
                "OpenID Connect provider activation failed: %s",
                type(exc).__name__,
            )
        raise AuthRuntimeActivationError() from exc
    return AuthRuntimeGeneration(
        generation_id=0,
        oidc_enabled=True,
        provider_name=oidc.name,
        account_provider_name=provider_key,
        openid_issuer=openid_issuer,
        client=client,
        configuration_endpoint=oidc.configuration_endpoint,
        cookie_secure=cookie_secure,
        frontend_url=frontend_url,
        session_lifetime=session_lifetime,
    )


def log_provider_not_loaded(exc: AuthRuntimeActivationError) -> None:
    """Log one error for a stored provider that leaves OIDC inactive."""
    cause = exc.__cause__
    # Only these messages are fixed texts; others can contain the provider URL.
    known = isinstance(cause, (OIDCConfigurationError, OpenIdIssuerResolutionError))
    log.error(
        "OpenID Connect is off and password login is available, because the "
        "provider did not load: %s. Correct the provider in the settings. "
        "MiraMedia also tries again regularly.",
        cause if known else type(cause).__name__,
    )


async def _build_without_provider(
    auth_config: AuthConfig, misc_config: BasicConfig
) -> AuthRuntimeGeneration:
    without_provider = auth_config.model_copy(update={"openid_connect": OpenIdConfig()})
    return await build_auth_runtime_generation(without_provider, misc_config)


async def prepare_auth_runtime_for_unloadable_provider(
    overrides: dict,
) -> AuthRuntimeGeneration:
    """Stage stored settings whose provider does not load now.

    The active provider stays when it was built from the same provider settings,
    so a short outage does not end a working login. Else OIDC is inactive.
    """
    config = build_isolated_config(overrides)
    inactive = await _build_without_provider(config.auth, config.misc)
    if get_live_auth_config().openid_connect != config.auth.openid_connect:
        return inactive
    return replace(
        auth_runtime_store.get_active(),
        cookie_secure=inactive.cookie_secure,
        frontend_url=inactive.frontend_url,
        session_lifetime=inactive.session_lifetime,
    )


async def prepare_auth_runtime_for_overrides(
    overrides: dict,
) -> AuthRuntimeGeneration:
    """Stage a runtime generation from prospective overrides before persistence."""
    config = build_isolated_config(overrides)
    return await build_auth_runtime_generation(config.auth, config.misc)


def commit_auth_runtime_generation(
    prospective: AuthRuntimeGeneration,
) -> AuthRuntimeGeneration:
    """Atomically activate a pre-validated runtime generation."""
    return auth_runtime_store.swap(prospective)


async def initialize_auth_runtime() -> AuthRuntimeGeneration:
    """Initialize/refresh auth runtime from the live config singleton.

    A provider that does not load leaves OIDC inactive, so the API still starts
    and ``password_login_enabled`` keeps password login available.
    """
    live = MiraMediaConfig()
    try:
        prospective = await build_auth_runtime_generation(live.auth, live.misc)
    except AuthRuntimeActivationError as exc:
        log_provider_not_loaded(exc)
        prospective = await _build_without_provider(live.auth, live.misc)
    return commit_auth_runtime_generation(prospective)


async def activate_auth_runtime_for_overrides(
    overrides: dict,
) -> AuthRuntimeGeneration:
    """Stage, then commit OIDC runtime for the given effective overrides."""
    prospective = await prepare_auth_runtime_for_overrides(overrides)
    return commit_auth_runtime_generation(prospective)


def current_oauth_runtime_generation() -> AuthRuntimeGeneration:
    """Return the request-scoped generation, else the active store generation."""
    bound = _oauth_runtime_ctx.get()
    if bound is not None:
        return bound
    return auth_runtime_store.get_active()


@contextlib.asynccontextmanager
async def bind_oauth_runtime_generation(
    generation: AuthRuntimeGeneration,
) -> AsyncGenerator[AuthRuntimeGeneration]:
    """Bind one immutable runtime generation for the current async context."""
    token = _oauth_runtime_ctx.set(generation)
    try:
        yield generation
    finally:
        _oauth_runtime_ctx.reset(token)


@contextlib.asynccontextmanager
async def oauth_runtime_request_scope() -> AsyncGenerator[AuthRuntimeGeneration]:
    """Bind one immutable runtime generation for the current async context."""
    captured = auth_runtime_store.get_active()
    token = _oauth_runtime_ctx.set(captured)
    try:
        yield captured
    finally:
        _oauth_runtime_ctx.reset(token)


class OAuthRuntimeMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        async with oauth_runtime_request_scope():
            return await call_next(request)


class DynamicOAuthClient:
    """Stable OAuth boundary mounted once; delegates to the request generation."""

    name = OAUTH_ROUTE_NAME

    def _require_client(self) -> OpenID:
        generation = current_oauth_runtime_generation()
        if not generation.oidc_enabled or generation.client is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="OpenID Connect is not enabled",
            )
        return generation.client

    async def get_authorization_url(
        self,
        redirect_uri: str,
        state: str | None = None,
        scope: list[str] | None = None,
        code_challenge: str | None = None,
        code_challenge_method: Literal["plain", "S256"] | None = None,
        extras_params: dict[str, str] | None = None,
    ) -> str:
        return await self._require_client().get_authorization_url(
            redirect_uri,
            state,
            scope,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            extras_params=extras_params,
        )


def email_verified_from_profile(profile: dict[str, object]) -> bool:
    """Return True only when the provider positively asserts email_verified."""
    return profile.get("email_verified") is True


class OIDCIdentityError(Exception):
    """The userinfo response does not belong to the ID token's subject."""


@dataclass(frozen=True, slots=True)
class OIDCIdentity:
    subject: str
    email: str | None
    email_verified: bool
    # ID-token claims, with userinfo claims on top when the provider has userinfo.
    claims: dict[str, Any]


async def get_oauth_identity(
    client: OpenID,
    access_token: str,
    id_token_claims: dict[str, Any],
) -> OIDCIdentity:
    """Return the identity for a validated ID token.

    The subject comes from the ID token. Userinfo claims, when the provider
    has that endpoint, are used on top of the ID-token claims, but only if
    userinfo names the same subject (OIDC Core 5.3.2); else they could belong
    to another user.
    """
    subject = str(id_token_claims["sub"])
    claims: dict[str, Any] = dict(id_token_claims)
    if client.openid_configuration.get("userinfo_endpoint"):
        profile = await client.get_profile(access_token)
        if str(profile.get("sub")) != subject:
            msg = "userinfo subject does not match the ID token"
            raise OIDCIdentityError(msg)
        claims.update(profile)
    account_email = claims.get("email")
    if account_email is not None and not isinstance(account_email, str):
        account_email = str(account_email)
    return OIDCIdentity(
        subject=subject,
        email=account_email,
        email_verified=email_verified_from_profile(claims),
        claims=claims,
    )


dynamic_oauth_client = DynamicOAuthClient()


def reset_auth_runtime_for_tests() -> AuthRuntimeGeneration:
    """Restore disabled runtime generation (tests only)."""
    return auth_runtime_store.reset_for_tests()
