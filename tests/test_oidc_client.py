"""OpenID Connect client: PKCE, token exchange and ID-token validation.

Tokens are signed with real keys; HTTP goes through ``httpx2.MockTransport``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import time
from collections.abc import AsyncIterator, Callable
from typing import Any
from urllib.parse import parse_qs

import httpx2
import pytest
from joserfc import jwt
from joserfc.jwk import OctKey, RSAKey

from miramedia.auth import oidc_client
from miramedia.auth.oidc_client import (
    GetAccessTokenError,
    GetProfileError,
    IDTokenError,
    OIDCConfigurationError,
    OpenID,
    generate_nonce,
    generate_pkce_pair,
)
from miramedia.auth.runtime import OIDCIdentityError, get_oauth_identity

ISSUER = "https://idp.example"
CLIENT_ID = "miramedia"
CLIENT_SECRET = "client-secret-value"
NONCE = "nonce-value"
DISCOVERY = {
    "issuer": ISSUER,
    "authorization_endpoint": f"{ISSUER}/authorize",
    "token_endpoint": f"{ISSUER}/token",
    "userinfo_endpoint": f"{ISSUER}/userinfo",
    "jwks_uri": f"{ISSUER}/jwks",
    "id_token_signing_alg_values_supported": ["RS256"],
    "token_endpoint_auth_methods_supported": ["client_secret_basic"],
}


def _rsa_key(kid: str) -> RSAKey:
    return RSAKey.generate_key(2048, parameters={"kid": kid, "use": "sig"})


class _Provider:
    """Fake provider: discovery, JWKS (with optional rotation) and token endpoint."""

    def __init__(self, keys: list[RSAKey]) -> None:
        self.keys = keys
        self.jwks_calls = 0
        self.token_requests: list[httpx2.Request] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx2.Response(200, json=DISCOVERY)
        if path == "/jwks":
            self.jwks_calls += 1
            return httpx2.Response(
                200, json={"keys": [k.as_dict(private=False) for k in self.keys]}
            )
        if path == "/token":
            self.token_requests.append(request)
            return httpx2.Response(
                200,
                json={
                    "access_token": "access",
                    "token_type": "bearer",
                    "expires_in": 300,
                    "id_token": "id",
                },
            )
        return httpx2.Response(404)


def _answer_with(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx2.Request], httpx2.Response],
) -> None:
    transport = httpx2.MockTransport(handler)
    real_async_client = httpx2.AsyncClient

    def _async_client(**kwargs: Any) -> httpx2.AsyncClient:
        return real_async_client(transport=transport, **kwargs)

    monkeypatch.setattr(oidc_client.httpx2, "AsyncClient", _async_client)


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> _Provider:
    fake = _Provider([_rsa_key("key-1")])
    _answer_with(monkeypatch, fake.handler)
    return fake


def _client() -> OpenID:
    return OpenID(
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        openid_configuration_endpoint=f"{ISSUER}/.well-known/openid-configuration",
    )


def _claims(**overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "subject-1",
        "iat": now,
        "exp": now + 300,
        "nonce": NONCE,
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


def _sign(claims: dict[str, Any], key: RSAKey, alg: str = "RS256") -> str:
    return jwt.encode({"alg": alg, "kid": key.kid}, claims, key)


def _validate(client: OpenID, token: str, nonce: str = NONCE) -> dict[str, Any]:
    return asyncio.run(client.validate_id_token(token, nonce=nonce))


def test_pkce_pair_uses_s256() -> None:
    verifier, challenge = generate_pkce_pair()
    assert 43 <= len(verifier) <= 128
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    assert challenge == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    assert generate_pkce_pair()[0] != verifier
    assert generate_nonce() != generate_nonce()


def test_valid_id_token_returns_claims(provider: _Provider) -> None:
    claims = _validate(_client(), _sign(_claims(), provider.keys[0]))
    assert claims["sub"] == "subject-1"


@pytest.mark.parametrize(
    "claims",
    [
        pytest.param(_claims(nonce="other-nonce"), id="wrong-nonce"),
        pytest.param(_claims(nonce=None), id="missing-nonce"),
        pytest.param(_claims(iss="https://evil.example"), id="wrong-issuer"),
        pytest.param(_claims(aud="other-client"), id="wrong-audience"),
        pytest.param(
            _claims(exp=int(time.time()) - 3600, iat=int(time.time()) - 7200),
            id="expired",
        ),
        pytest.param(_claims(sub=None), id="missing-subject"),
        pytest.param(_claims(aud=[CLIENT_ID, "other"]), id="multi-audience-no-azp"),
    ],
)
def test_invalid_claims_are_rejected(
    provider: _Provider, claims: dict[str, Any]
) -> None:
    with pytest.raises(IDTokenError):
        _validate(_client(), _sign(claims, provider.keys[0]))


def test_multi_audience_with_matching_azp_is_accepted(provider: _Provider) -> None:
    token = _sign(_claims(aud=[CLIENT_ID, "other"], azp=CLIENT_ID), provider.keys[0])
    assert _validate(_client(), token)["azp"] == CLIENT_ID


@pytest.mark.usefixtures("provider")
def test_token_signed_by_unknown_key_is_rejected() -> None:
    with pytest.raises(IDTokenError):
        _validate(_client(), _sign(_claims(), _rsa_key("attacker")))


@pytest.mark.usefixtures("provider")
def test_hs256_token_signed_with_client_secret_is_rejected() -> None:
    secret_key = OctKey.import_key(CLIENT_SECRET.encode())
    token = jwt.encode({"alg": "HS256"}, _claims(), secret_key)
    with pytest.raises(IDTokenError):
        _validate(_client(), token)


@pytest.mark.usefixtures("provider")
def test_unsigned_token_is_rejected() -> None:
    def _b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    header = _b64(b'{"alg":"none"}')
    payload = _b64(
        b'{"iss":"https://idp.example","aud":"miramedia","sub":"x","nonce":"nonce-value"}'
    )
    with pytest.raises(IDTokenError):
        _validate(_client(), f"{header}.{payload}.")


def test_rotated_key_is_fetched_once(provider: _Provider) -> None:
    client = _client()
    _validate(client, _sign(_claims(), provider.keys[0]))
    assert provider.jwks_calls == 1

    new_key = _rsa_key("key-2")
    provider.keys = [new_key]
    client._jwks_loaded_at -= 120  # past the minimum refresh interval

    assert _validate(client, _sign(_claims(), new_key))["sub"] == "subject-1"
    assert provider.jwks_calls == 2


def test_failed_signature_does_not_refetch_keys_within_a_minute(
    provider: _Provider,
) -> None:
    client = _client()
    _validate(client, _sign(_claims(), provider.keys[0]))
    for _ in range(3):
        with pytest.raises(IDTokenError):
            _validate(client, _sign(_claims(), _rsa_key("attacker")))
    assert provider.jwks_calls == 1


def test_code_exchange_sends_verifier_and_basic_auth(provider: _Provider) -> None:
    token = asyncio.run(
        _client().get_access_token("auth-code", "https://app/callback", "verifier-1")
    )

    request = provider.token_requests[0]
    form = parse_qs(request.content.decode())
    assert form["grant_type"] == ["authorization_code"]
    assert form["code_verifier"] == ["verifier-1"]
    assert "client_secret" not in form
    expected = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    assert request.headers["authorization"] == f"Basic {expected}"
    assert token["expires_at"] >= int(time.time()) + 299


@pytest.mark.usefixtures("provider")
def test_authorization_url_carries_pkce_and_nonce() -> None:
    url = asyncio.run(
        _client().get_authorization_url(
            "https://app/callback",
            "state-1",
            code_challenge="challenge-1",
            code_challenge_method="S256",
            extras_params={"nonce": NONCE},
        )
    )
    query = parse_qs(url.split("?", 1)[1])
    assert url.startswith(f"{ISSUER}/authorize?")
    assert query["code_challenge"] == ["challenge-1"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["nonce"] == [NONCE]
    assert query["scope"] == ["openid email"]


def _client_for_discovery(
    monkeypatch: pytest.MonkeyPatch, base_url: str, document: dict[str, Any]
) -> OpenID:
    _answer_with(monkeypatch, lambda _request: httpx2.Response(200, json=document))
    return OpenID(
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        openid_configuration_endpoint=f"{base_url}/.well-known/openid-configuration",
    )


@pytest.mark.parametrize(
    "key", ["authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri"]
)
@pytest.mark.parametrize("scheme", ["http", "HTTP"])
def test_https_discovery_refuses_a_plain_http_endpoint(
    monkeypatch: pytest.MonkeyPatch, key: str, scheme: str
) -> None:
    document = DISCOVERY | {key: f"{scheme}://idp.example/changed"}
    with pytest.raises(OIDCConfigurationError, match=key):
        _client_for_discovery(monkeypatch, ISSUER, document)


def test_discovery_that_never_ends_stops_at_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Drip(httpx2.AsyncByteStream):
        """Each read is fast, so a timeout for each read never ends this body."""

        async def __aiter__(self) -> AsyncIterator[bytes]:
            while True:
                await asyncio.sleep(0.001)
                yield b" "

    _answer_with(monkeypatch, lambda _request: httpx2.Response(200, stream=_Drip()))
    monkeypatch.setattr(oidc_client, "_REQUEST_DEADLINE_SECONDS", 0.05)
    with pytest.raises(OIDCConfigurationError):
        _client()


def test_https_discovery_accepts_a_provider_without_userinfo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = {k: v for k, v in DISCOVERY.items() if k != "userinfo_endpoint"}
    client = _client_for_discovery(monkeypatch, ISSUER, document)
    assert client.openid_configuration == document


def test_http_discovery_accepts_http_endpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_url = "http://localhost:8080"
    document = DISCOVERY | {
        "issuer": base_url,
        "authorization_endpoint": f"{base_url}/authorize",
        "token_endpoint": f"{base_url}/token",
        "userinfo_endpoint": f"{base_url}/userinfo",
        "jwks_uri": f"{base_url}/jwks",
    }
    client = _client_for_discovery(monkeypatch, base_url, document)
    url = asyncio.run(client.get_authorization_url("http://localhost:8000/callback"))
    assert url.startswith(f"{base_url}/authorize?")


class _FakeClient:
    def __init__(self, profile: dict[str, Any], *, userinfo: bool = True) -> None:
        self.openid_configuration = (
            {"userinfo_endpoint": f"{ISSUER}/userinfo"} if userinfo else {}
        )
        self._profile = profile

    async def get_profile(self, _token: str) -> dict[str, Any]:
        return self._profile


def test_identity_uses_userinfo_for_the_same_subject() -> None:
    client = _FakeClient(
        {"sub": "s1", "email": "a@b.c", "email_verified": True, "groups": ["admins"]}
    )
    identity = asyncio.run(get_oauth_identity(client, "t", {"sub": "s1", "nonce": "n"}))  # type: ignore[arg-type]
    assert (identity.subject, identity.email, identity.email_verified) == (
        "s1",
        "a@b.c",
        True,
    )
    # Userinfo claims sit on top of the ID-token claims.
    assert identity.claims["groups"] == ["admins"]
    assert identity.claims["nonce"] == "n"


def test_identity_rejects_userinfo_for_another_subject() -> None:
    client = _FakeClient({"sub": "s2", "email": "victim@b.c", "email_verified": True})
    with pytest.raises(OIDCIdentityError):
        asyncio.run(get_oauth_identity(client, "t", {"sub": "s1"}))  # type: ignore[arg-type]


def test_identity_falls_back_to_id_token_claims_without_userinfo() -> None:
    client = _FakeClient({}, userinfo=False)
    claims = {"sub": "s1", "email": "a@b.c"}
    identity = asyncio.run(get_oauth_identity(client, "t", claims))  # type: ignore[arg-type]
    assert (identity.subject, identity.email, identity.email_verified) == (
        "s1",
        "a@b.c",
        False,
    )


def test_a_slow_provider_answer_has_a_total_time_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _slow(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/.well-known/openid-configuration":
            return httpx2.Response(200, json=DISCOVERY)
        await asyncio.sleep(30)
        return httpx2.Response(200, json={})

    _answer_with(monkeypatch, _slow)
    client = _client()
    client.openid_configuration["userinfo_endpoint"] = f"{ISSUER}/userinfo"
    monkeypatch.setattr(oidc_client, "_REQUEST_DEADLINE_SECONDS", 0.05)
    with pytest.raises(GetAccessTokenError):
        asyncio.run(client.get_access_token("code", "https://app.example/callback"))
    with pytest.raises(GetProfileError):
        asyncio.run(client.get_profile("token"))


def test_a_link_local_endpoint_of_the_provider_is_refused(provider: _Provider) -> None:
    client = _client()
    client.openid_configuration["token_endpoint"] = "https://169.254.169.254/token"
    with pytest.raises(GetAccessTokenError):
        asyncio.run(client.get_access_token("code", "https://app.example/callback"))
    assert provider.token_requests == []
