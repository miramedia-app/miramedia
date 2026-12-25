"""OpenID Connect client for the login flow.

Discovery, the authorization URL (with PKCE and a nonce), the code exchange,
ID-token validation and the userinfo request. The ID token is checked against
the provider's published keys before any identity claim is used:
signature (asymmetric algorithms only), ``iss``, ``aud``/``azp``, ``exp``,
``iat`` and ``nonce``.
"""

import asyncio
import base64
import contextlib
import hashlib
import secrets
import time
from typing import Any, Literal
from urllib.parse import urlencode

import httpx2
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

from miramedia.notifications.destination_policy import check_integration_target

# Asymmetric only: an HS* token would be signed with the client secret, and
# "none" is not signed at all.
ID_TOKEN_ALGORITHMS = (
    "RS256",
    "RS384",
    "RS512",
    "PS256",
    "PS384",
    "PS512",
    "ES256",
    "ES384",
    "ES512",
    "EdDSA",
)
CLOCK_LEEWAY_SECONDS = 60
_JWKS_MAX_AGE_SECONDS = 3600
# A failed signature check refetches the keys at most this often.
_JWKS_MIN_REFRESH_SECONDS = 60
_HTTP_TIMEOUT_SECONDS = 10.0
# The timeout above applies to each read. This one limits the complete discovery.
_DISCOVERY_DEADLINE_SECONDS = 10.0
_DEFAULT_SCOPES = ["openid", "email"]
_ENDPOINT_KEYS = (
    "authorization_endpoint",
    "token_endpoint",
    "userinfo_endpoint",
    "jwks_uri",
)
_CLIENT_AUTH_METHODS = ("client_secret_basic", "client_secret_post")

ClientAuthMethod = Literal["client_secret_basic", "client_secret_post"]


class OIDCError(Exception):
    """An OpenID Connect request or check failed."""


class OIDCConfigurationError(OIDCError):
    """The discovery document is missing or incomplete."""


class GetAccessTokenError(OIDCError):
    """The token endpoint refused the code or answered with an error."""


class GetProfileError(OIDCError):
    """The userinfo endpoint refused the access token."""


class IDTokenError(OIDCError):
    """The ID token is missing, badly signed, or has invalid claims."""


def generate_pkce_pair() -> tuple[str, str]:
    """Return ``(code_verifier, code_challenge)`` for PKCE with S256 (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def generate_nonce() -> str:
    return secrets.token_urlsafe(32)


async def _fetch_discovery(url: str) -> httpx2.Response:
    await asyncio.to_thread(check_integration_target, url)
    async with (
        asyncio.timeout(_DISCOVERY_DEADLINE_SECONDS),
        httpx2.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client,
    ):
        return await client.get(url)


class OpenID:
    """Client for one OpenID Connect provider, built from its discovery URL.

    The constructor fetches the discovery document synchronously; build the
    client off the event loop.
    """

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        openid_configuration_endpoint: str,
        name: str = "openid",
        base_scopes: list[str] | None = None,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.name = name
        self.base_scopes = base_scopes or list(_DEFAULT_SCOPES)
        try:
            # Not asyncio.run: it would also wait for a name lookup that hangs.
            with contextlib.closing(asyncio.new_event_loop()) as loop:
                response = loop.run_until_complete(
                    _fetch_discovery(openid_configuration_endpoint)
                )
            response.raise_for_status()
            self.openid_configuration: dict[str, Any] = response.json()
        except (httpx2.HTTPError, TimeoutError, ValueError) as exc:
            msg = "OpenID discovery document could not be loaded"
            raise OIDCConfigurationError(msg) from exc
        for key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not isinstance(self.openid_configuration.get(key), str):
                msg = f"OpenID discovery document has no {key}"
                raise OIDCConfigurationError(msg)
        # An http discovery URL is the operator's choice, for example on localhost.
        if response.url.scheme == "https":
            for key in _ENDPOINT_KEYS:
                endpoint = self.openid_configuration.get(key)
                if isinstance(endpoint, str) and not endpoint.lower().startswith(
                    "https://"
                ):
                    msg = f"OpenID discovery document has no https address for {key}"
                    raise OIDCConfigurationError(msg)
        supported = self.openid_configuration.get(
            "token_endpoint_auth_methods_supported", ["client_secret_basic"]
        )
        methods = [m for m in supported if m in _CLIENT_AUTH_METHODS]
        if not methods:
            msg = "OpenID provider supports no client_secret authentication method"
            raise OIDCConfigurationError(msg)
        self.token_endpoint_auth_method: ClientAuthMethod = methods[0]
        self._jwks: KeySet | None = None
        self._jwks_loaded_at = 0.0

    async def get_authorization_url(
        self,
        redirect_uri: str,
        state: str | None = None,
        scope: list[str] | None = None,
        code_challenge: str | None = None,
        code_challenge_method: Literal["plain", "S256"] | None = None,
        extras_params: dict[str, str] | None = None,
    ) -> str:
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "scope": " ".join(scope or self.base_scopes),
        }
        if state is not None:
            params["state"] = state
        if code_challenge is not None:
            params["code_challenge"] = code_challenge
        if code_challenge_method is not None:
            params["code_challenge_method"] = code_challenge_method
        if extras_params:
            params.update(extras_params)
        return (
            f"{self.openid_configuration['authorization_endpoint']}?{urlencode(params)}"
        )

    async def get_access_token(
        self, code: str, redirect_uri: str, code_verifier: str | None = None
    ) -> dict[str, Any]:
        """Exchange the authorization code; return the token response.

        Adds ``expires_at`` (epoch seconds) when the provider sends ``expires_in``.
        """
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
        }
        if code_verifier:
            data["code_verifier"] = code_verifier
        basic = self.token_endpoint_auth_method == "client_secret_basic"  # noqa: S105
        auth = (
            httpx2.BasicAuth(self.client_id, self.client_secret)
            if basic
            else httpx2.USE_CLIENT_DEFAULT
        )
        if not basic:
            data["client_id"] = self.client_id
            data["client_secret"] = self.client_secret
        try:
            async with httpx2.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client:
                response = await client.post(
                    self.openid_configuration["token_endpoint"],
                    data=data,
                    auth=auth,
                    headers={"Accept": "application/json"},
                )
            response.raise_for_status()
            token: dict[str, Any] = response.json()
        except (httpx2.HTTPError, ValueError) as exc:
            msg = "token request failed"
            raise GetAccessTokenError(msg) from exc
        if not isinstance(token, dict) or not isinstance(
            token.get("access_token"), str
        ):
            msg = "token response has no access_token"
            raise GetAccessTokenError(msg)
        if "expires_at" in token:
            token["expires_at"] = int(token["expires_at"])
        elif "expires_in" in token:
            token["expires_at"] = int(time.time()) + int(token["expires_in"])
        return token

    async def get_profile(self, token: str) -> dict[str, Any]:
        """Return the userinfo claims for an access token."""
        endpoint = self.openid_configuration.get("userinfo_endpoint")
        if not isinstance(endpoint, str):
            msg = "provider has no userinfo endpoint"
            raise GetProfileError(msg)
        try:
            async with httpx2.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client:
                response = await client.get(
                    endpoint,
                    headers={
                        "Accept": "application/json",
                        "Authorization": f"Bearer {token}",
                    },
                )
            response.raise_for_status()
            profile: dict[str, Any] = response.json()
        except (httpx2.HTTPError, ValueError) as exc:
            msg = "userinfo request failed"
            raise GetProfileError(msg) from exc
        if not isinstance(profile, dict):
            msg = "userinfo response is not an object"
            raise GetProfileError(msg)
        return profile

    async def validate_id_token(self, id_token: str, *, nonce: str) -> dict[str, Any]:
        """Verify the ID token and return its claims (OIDC Core 3.1.3.7)."""
        try:
            token = jwt.decode(
                id_token, await self._signing_keys(), algorithms=self._algorithms()
            )
        except (JoseError, ValueError):
            # The provider may have rotated its keys since the last fetch.
            try:
                token = jwt.decode(
                    id_token,
                    await self._signing_keys(refresh=True),
                    algorithms=self._algorithms(),
                )
            except (JoseError, ValueError) as exc:
                msg = "ID token signature is invalid"
                raise IDTokenError(msg) from exc
        claims = dict(token.claims)
        registry = jwt.JWTClaimsRegistry(
            leeway=CLOCK_LEEWAY_SECONDS,
            iss={"essential": True, "value": self.openid_configuration["issuer"]},
            aud={"essential": True, "value": self.client_id},
            sub={"essential": True},
            exp={"essential": True},
            iat={"essential": True},
            nonce={"essential": True, "value": nonce},
        )
        try:
            registry.validate(claims)
        except JoseError as exc:
            msg = "ID token claims are invalid"
            raise IDTokenError(msg) from exc
        audience = claims["aud"]
        if isinstance(audience, list) and len(audience) > 1:
            if claims.get("azp") != self.client_id:
                msg = "ID token azp does not name this client"
                raise IDTokenError(msg)
        return claims

    def _algorithms(self) -> list[str]:
        advertised = self.openid_configuration.get(
            "id_token_signing_alg_values_supported", ["RS256"]
        )
        allowed = [alg for alg in advertised if alg in ID_TOKEN_ALGORITHMS]
        return allowed or ["RS256"]

    async def _signing_keys(self, *, refresh: bool = False) -> KeySet:
        age = time.monotonic() - self._jwks_loaded_at
        if self._jwks is not None:
            if not refresh and age < _JWKS_MAX_AGE_SECONDS:
                return self._jwks
            if refresh and age < _JWKS_MIN_REFRESH_SECONDS:
                return self._jwks
        try:
            async with httpx2.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client:
                response = await client.get(
                    self.openid_configuration["jwks_uri"],
                    headers={"Accept": "application/json"},
                )
            response.raise_for_status()
            self._jwks = KeySet.import_key_set(response.json())
        except (httpx2.HTTPError, ValueError, JoseError) as exc:
            msg = "provider signing keys could not be loaded"
            raise IDTokenError(msg) from exc
        self._jwks_loaded_at = time.monotonic()
        return self._jwks
