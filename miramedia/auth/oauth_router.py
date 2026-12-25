"""Custom OAuth router with request-scoped generation settings."""

# Mirrors fastapi-users oauth router patterns; keep lint parity with upstream.
# ruff: noqa: FAST002, B008, S105, S107

from __future__ import annotations

import inspect
import logging
import secrets
from collections.abc import Callable
from typing import Any, Literal

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse

from miramedia.auth.errors import ErrorCode, ErrorModel
from miramedia.auth.exceptions import SetupRequiredError, UserAlreadyExistsError
from miramedia.auth.oauth_provider import (
    OAuthProviderConflictError,
    OAuthProviderReconciliationError,
    reconcile_legacy_oauth_account,
)
from miramedia.auth.oauth_state import (
    OAUTH_SNAPSHOT_COOKIE_NAME,
    OAuthAuthorizeSnapshotError,
    auth_runtime_generation_from_snapshot,
    decrypt_oauth_authorize_snapshot,
    encrypt_oauth_authorize_snapshot,
    snapshot_from_generation,
)
from miramedia.auth.oidc_client import (
    GetAccessTokenError,
    GetProfileError,
    IDTokenError,
    generate_nonce,
    generate_pkce_pair,
)
from miramedia.auth.oidc_roles import (
    is_admin_group_member,
    sync_superuser_from_groups,
)
from miramedia.auth.runtime import (
    OAUTH_ROUTE_NAME,
    AuthRuntimeGeneration,
    OIDCIdentityError,
    bind_oauth_runtime_generation,
    current_oauth_runtime_generation,
    dynamic_oauth_client,
    get_live_auth_config,
    get_oauth_identity,
    join_frontend_path,
)
from miramedia.auth.tokens import OAUTH_STATE_TOKEN_AUDIENCE, decode_jwt, encode_jwt
from miramedia.auth.transports import AuthenticationBackend
from miramedia.auth.users import UserManager
from miramedia.core.schemas import ResponseModel
from miramedia.exceptions import ServiceUnavailableError

log = logging.getLogger(__name__)

# Names kept from fastapi-users: a login started before an upgrade still completes.
CSRF_TOKEN_KEY = "csrftoken"
CSRF_TOKEN_COOKIE_NAME = "fastapiusersoauthcsrf"
_STATE_TOKEN_LIFETIME_SECONDS = 3600


class OAuth2AuthorizeResponse(ResponseModel):
    authorization_url: str


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def generate_state_token(data: dict[str, str], secret: str) -> str:
    claims = {**data, "aud": OAUTH_STATE_TOKEN_AUDIENCE}
    return encode_jwt(claims, secret, _STATE_TOKEN_LIFETIME_SECONDS)


async def _resolve_backend_strategy(backend: AuthenticationBackend) -> Any:  # noqa: ANN401 -- strategy objects share no base class
    result = backend.get_strategy()
    if inspect.isawaitable(result):
        return await result
    return result


def get_dynamic_oauth_router(  # noqa: C901
    backend: AuthenticationBackend,
    get_user_manager: Callable[..., Any],
    state_secret: str,
    redirect_url: str | None = None,
    associate_by_email: bool = False,
    is_verified_by_default: bool = False,
    *,
    csrf_token_cookie_name: str = CSRF_TOKEN_COOKIE_NAME,
    csrf_token_cookie_path: str = "/",
    csrf_token_cookie_domain: str | None = None,
    csrf_token_cookie_httponly: bool = True,
    csrf_token_cookie_samesite: Literal["lax", "strict", "none"] = "lax",
    oauth_snapshot_cookie_name: str = OAUTH_SNAPSHOT_COOKIE_NAME,
) -> APIRouter:
    """OAuth routes with stable mount names and generation-scoped CSRF/provider identity."""
    router = APIRouter()
    callback_route_name = f"oauth:{OAUTH_ROUTE_NAME}.{backend.name}.callback"

    def _provider_redirect_url(
        request: Request, generation: AuthRuntimeGeneration
    ) -> str:
        """The address registered with the provider; never the request's Host."""
        if redirect_url is not None:
            return redirect_url
        return join_frontend_path(
            generation.frontend_url, request.app.url_path_for(callback_route_name)
        )

    def _clear_oauth_snapshot_cookie(response: Response) -> None:
        response.delete_cookie(
            oauth_snapshot_cookie_name,
            path=csrf_token_cookie_path,
            domain=csrf_token_cookie_domain,
        )

    @router.get(
        "/authorize",
        name=f"oauth:{OAUTH_ROUTE_NAME}.{backend.name}.authorize",
        response_model=OAuth2AuthorizeResponse,
    )
    async def authorize(
        request: Request, response: Response, scopes: list[str] = Query(None)
    ) -> OAuth2AuthorizeResponse:
        generation = current_oauth_runtime_generation()

        csrf_token = generate_csrf_token()
        code_verifier, code_challenge = generate_pkce_pair()
        nonce = generate_nonce()
        try:
            snapshot_token = encrypt_oauth_authorize_snapshot(
                snapshot_from_generation(
                    generation, code_verifier=code_verifier, nonce=nonce
                ),
                state_secret,
            )
        except OAuthAuthorizeSnapshotError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="OpenID Connect is not enabled",
            ) from exc

        state_data: dict[str, str] = {CSRF_TOKEN_KEY: csrf_token}
        state = generate_state_token(state_data, state_secret)
        authorization_url = await dynamic_oauth_client.get_authorization_url(
            _provider_redirect_url(request, generation),
            state,
            scopes,
            code_challenge=code_challenge,
            code_challenge_method="S256",
            extras_params={"nonce": nonce},
        )

        response.set_cookie(
            csrf_token_cookie_name,
            csrf_token,
            max_age=3600,
            path=csrf_token_cookie_path,
            domain=csrf_token_cookie_domain,
            secure=generation.cookie_secure,
            httponly=csrf_token_cookie_httponly,
            samesite=csrf_token_cookie_samesite,
        )
        response.set_cookie(
            oauth_snapshot_cookie_name,
            snapshot_token,
            max_age=3600,
            path=csrf_token_cookie_path,
            domain=csrf_token_cookie_domain,
            secure=generation.cookie_secure,
            httponly=csrf_token_cookie_httponly,
            samesite=csrf_token_cookie_samesite,
        )

        return OAuth2AuthorizeResponse(authorization_url=authorization_url)

    @router.get(
        "/callback",
        name=callback_route_name,
        description="The response varies based on the authentication backend used.",
        responses={
            status.HTTP_400_BAD_REQUEST: {
                "model": ErrorModel,
                "content": {
                    "application/json": {
                        "examples": {
                            "INVALID_STATE_TOKEN": {
                                "summary": "Invalid state token.",
                                "value": None,
                            },
                            ErrorCode.LOGIN_BAD_CREDENTIALS: {
                                "summary": "User is inactive.",
                                "value": {"detail": ErrorCode.LOGIN_BAD_CREDENTIALS},
                            },
                        }
                    }
                },
            },
        },
    )
    async def callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
        user_manager: UserManager = Depends(get_user_manager, scope="function"),
    ) -> Response:
        async def _run_callback() -> Response:
            if code is None or error is not None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=error
                    if error is not None
                    else ErrorCode.OAUTH_INVALID_STATE,
                )
            if state is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ErrorCode.OAUTH_INVALID_STATE,
                )

            try:
                state_data = decode_jwt(
                    state, state_secret, [OAUTH_STATE_TOKEN_AUDIENCE]
                )
            except jwt.ExpiredSignatureError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ErrorCode.ACCESS_TOKEN_ALREADY_EXPIRED,
                ) from None
            except jwt.PyJWTError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ErrorCode.ACCESS_TOKEN_DECODE_ERROR,
                ) from None

            snapshot_token = request.cookies.get(oauth_snapshot_cookie_name)
            if not snapshot_token:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ErrorCode.OAUTH_INVALID_STATE,
                )

            try:
                authorize_snapshot = decrypt_oauth_authorize_snapshot(
                    snapshot_token,
                    state_secret,
                )
                generation = await auth_runtime_generation_from_snapshot(
                    authorize_snapshot
                )
            except OAuthAuthorizeSnapshotError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ErrorCode.OAUTH_INVALID_STATE,
                ) from exc

            async with bind_oauth_runtime_generation(generation):
                cookie_csrf_token = request.cookies.get(csrf_token_cookie_name)
                state_csrf_token = state_data.get(CSRF_TOKEN_KEY)
                if (
                    not cookie_csrf_token
                    or not state_csrf_token
                    or not secrets.compare_digest(cookie_csrf_token, state_csrf_token)
                ):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=ErrorCode.OAUTH_INVALID_STATE,
                    )

                if generation.client is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=ErrorCode.OAUTH_INVALID_STATE,
                    )

                try:
                    token = await generation.client.get_access_token(
                        code,
                        _provider_redirect_url(request, generation),
                        authorize_snapshot.code_verifier,
                    )
                except GetAccessTokenError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail=ErrorCode.OAUTH_INVALID_STATE,
                    ) from exc

                # Identity comes only from a validated ID token for this login
                # attempt (signature, issuer, audience, expiry, nonce).
                id_token = token.get("id_token")
                try:
                    if not isinstance(id_token, str):
                        msg = "token response has no id_token"
                        raise IDTokenError(msg)  # noqa: TRY301
                    id_token_claims = await generation.client.validate_id_token(
                        id_token, nonce=authorize_snapshot.nonce
                    )
                    identity = await get_oauth_identity(
                        generation.client,
                        token["access_token"],
                        id_token_claims,
                    )
                except (IDTokenError, GetProfileError, OIDCIdentityError) as exc:
                    log.warning("OIDC login rejected: %s", exc)
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=ErrorCode.OAUTH_INVALID_STATE,
                    ) from exc

                account_id = identity.subject
                account_email = identity.email
                email_verified = identity.email_verified
                if account_email is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=ErrorCode.OAUTH_NOT_AVAILABLE_EMAIL,
                    )

                effective_associate_by_email = associate_by_email and email_verified
                effective_is_verified_by_default = (
                    is_verified_by_default and email_verified
                )

                try:
                    await reconcile_legacy_oauth_account(
                        user_manager.user_db,
                        account_id=str(account_id),
                        display_name=generation.provider_name,
                        provider_key=generation.account_provider_name,
                    )
                except (
                    OAuthProviderConflictError,
                    OAuthProviderReconciliationError,
                ) as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=ErrorCode.OAUTH_INVALID_STATE,
                    ) from exc

                provider_name = generation.account_provider_name
                oidc_config = get_live_auth_config().openid_connect
                try:
                    user = await user_manager.oauth_callback(
                        str(provider_name),
                        account_id,
                        account_email,
                        associate_by_email=effective_associate_by_email,
                        is_verified_by_default=effective_is_verified_by_default,
                        is_admin=is_admin_group_member(identity.claims, oidc_config),
                    )
                except SetupRequiredError:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=ErrorCode.SETUP_REQUIRED,
                    ) from None
                except UserAlreadyExistsError:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=ErrorCode.OAUTH_USER_ALREADY_EXISTS,
                    ) from None

                if not user.is_active:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=ErrorCode.LOGIN_BAD_CREDENTIALS,
                    )

                user = await sync_superuser_from_groups(
                    user_manager,
                    user,
                    identity.claims,
                    oidc_config,
                )

                strategy = await _resolve_backend_strategy(backend)
                login_response = await backend.login(
                    strategy, user, user_manager, request.headers.get("user-agent")
                )
                await user_manager.on_after_login(user)
                return login_response

        try:
            response = await _run_callback()
        except HTTPException as exc:
            response = JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
            )
        except ServiceUnavailableError as exc:
            response = JSONResponse(status_code=503, content={"detail": exc.message})
        _clear_oauth_snapshot_cookie(response)
        return response

    return router
