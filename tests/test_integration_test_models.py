"""Typed config validation for settings integration test handlers."""

from __future__ import annotations

import json
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import httpx2
import pytest
import qbittorrentapi
import requests
from fastapi.testclient import TestClient
from pydantic import ValidationError

from miramedia.config import MiraMediaConfig
from miramedia.settings.integration_tests import (
    HANDLERS,
    IntegrationTestResult,
    QbittorrentTestConfig,
    SabnzbdTestConfig,
    TransmissionTestConfig,
    test_sabnzbd,
)
from miramedia.settings.validation import SECRET_MASK
from miramedia.torrents.backends.qbittorrent import QbittorrentDownloadClient
from miramedia.torrents.backends.transmission import TransmissionDownloadClient
from miramedia.torrents.config import QbittorrentConfig, TransmissionConfig


@contextmanager
def integration_client() -> Generator[TestClient]:
    from miramedia.auth.users import current_superuser
    from miramedia.main import app

    async def _superuser() -> Any:
        user = MagicMock()
        user.id = uuid.uuid4()
        user.is_superuser = True
        return user

    prior = dict(app.dependency_overrides)
    app.dependency_overrides[current_superuser] = _superuser
    client = TestClient(app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)


def test_valid_qbittorrent_payload_reaches_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[QbittorrentTestConfig] = []

    def _handler(cfg: QbittorrentTestConfig) -> object:
        called.append(cfg)
        from miramedia.settings.integration_tests import IntegrationTestResult

        return IntegrationTestResult(ok=True, message="ok")

    monkeypatch.setitem(HANDLERS, "qbittorrent", (QbittorrentTestConfig, _handler))

    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/qbittorrent/test",
            json={"config": {"host": "qb.local", "port": 8080}},
        )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert called
    assert called[0].host == "qb.local"
    assert called[0].port == 8080


def test_extra_section_keys_ignored_by_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[QbittorrentTestConfig] = []

    def _handler(cfg: QbittorrentTestConfig) -> object:
        called.append(cfg)
        from miramedia.settings.integration_tests import IntegrationTestResult

        return IntegrationTestResult(ok=True, message="ok")

    monkeypatch.setitem(HANDLERS, "qbittorrent", (QbittorrentTestConfig, _handler))

    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/qbittorrent/test",
            json={
                "config": {
                    "host": "qb.local",
                    "port": 8080,
                    "enabled": True,
                    "category_name": "movies",
                    "category_save_path": "/downloads",
                    "bogus_field": True,
                }
            },
        )

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is True
    assert called
    assert called[0].host == "qb.local"
    assert "extra" not in body["message"].lower()
    assert "unexpected" not in body["message"].lower()


def test_full_smtp_section_payload_not_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.settings.integration_tests import (
        IntegrationTestResult,
        SmtpTestConfig,
    )

    monkeypatch.setitem(
        HANDLERS,
        "smtp",
        (
            SmtpTestConfig,
            lambda _cfg: IntegrationTestResult(ok=False, message="smtp unreachable"),
        ),
    )

    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/smtp/test",
            json={
                "config": {
                    "smtp_host": "mail.example.com",
                    "smtp_port": 587,
                    "smtp_user": "user",
                    "smtp_password": "secret",
                    "use_tls": True,
                    "enabled": False,
                }
            },
        )

    body = response.json()
    assert response.status_code == 200
    assert "extra" not in body["message"].lower()
    assert "unexpected" not in body["message"].lower()


def test_full_gotify_section_payload_not_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.settings.integration_tests import (
        IntegrationTestResult,
        UrlTestConfig,
    )

    monkeypatch.setitem(
        HANDLERS,
        "gotify",
        (
            UrlTestConfig,
            lambda _cfg: IntegrationTestResult(ok=False, message="gotify unreachable"),
        ),
    )

    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/gotify/test",
            json={
                "config": {
                    "url": "http://gotify.local",
                    "api_key": "key",
                    "enabled": True,
                    "priority": 5,
                }
            },
        )

    body = response.json()
    assert response.status_code == 200
    assert "extra" not in body["message"].lower()
    assert "unexpected" not in body["message"].lower()


def test_masked_secret_substituted_from_effective_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.settings.integration_tests import IntegrationTestResult
    from miramedia.settings.validation import SECRET_MASK

    called: list[QbittorrentTestConfig] = []

    def _handler(cfg: QbittorrentTestConfig) -> object:
        called.append(cfg)
        return IntegrationTestResult(ok=True, message="ok")

    monkeypatch.setitem(HANDLERS, "qbittorrent", (QbittorrentTestConfig, _handler))
    monkeypatch.setattr(
        "miramedia.settings.router._integration_effective_section",
        lambda _integration: {
            "host": "qb.local",
            "password": "stored-qb-pass",
        },
    )

    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/qbittorrent/test",
            json={"config": {"host": "qb.local", "password": SECRET_MASK}},
        )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert called
    assert called[0].password == "stored-qb-pass"


def test_masked_secret_without_stored_value_resolves_to_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.settings.integration_tests import IntegrationTestResult
    from miramedia.settings.validation import SECRET_MASK

    called: list[QbittorrentTestConfig] = []

    def _handler(cfg: QbittorrentTestConfig) -> object:
        called.append(cfg)
        return IntegrationTestResult(ok=True, message="ok")

    monkeypatch.setitem(HANDLERS, "qbittorrent", (QbittorrentTestConfig, _handler))
    monkeypatch.setattr(
        "miramedia.settings.router._integration_effective_section",
        lambda _integration: {"host": "qb.local"},
    )

    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/qbittorrent/test",
            json={"config": {"host": "qb.local", "password": SECRET_MASK}},
        )

    assert response.status_code == 200
    assert called
    assert called[0].password == ""


def test_invalid_host_with_slash_rejected() -> None:
    with pytest.raises(ValidationError):
        TransmissionTestConfig(host="evil.com/path")


def test_port_out_of_range_rejected() -> None:
    with pytest.raises(ValidationError):
        QbittorrentTestConfig(port=70000)


@pytest.mark.parametrize("integration", sorted(HANDLERS))
def test_every_handler_has_validatable_model(integration: str) -> None:
    model_cls, _handler = HANDLERS[integration]
    model_cls.model_validate({})


def test_defaults_match_legacy_fallbacks() -> None:
    assert QbittorrentTestConfig().port == 8080
    assert TransmissionTestConfig().port == 9091
    assert TransmissionTestConfig().path == "/transmission/rpc"
    assert SabnzbdTestConfig().port == 8080


def test_masked_credential_changed_host_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_mock = MagicMock()
    monkeypatch.setattr(
        "miramedia.settings.integration_tests.requests.get", request_mock
    )
    monkeypatch.setattr(
        "miramedia.settings.integration_tests.requests.post", request_mock
    )
    monkeypatch.setattr(
        "miramedia.settings.router._integration_effective_section",
        lambda _integration: {
            "host": "stored.host",
            "port": 8080,
            "password": "stored-qb-pass",
        },
    )

    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/qbittorrent/test",
            json={
                "config": {
                    "host": "evil.host",
                    "port": 8080,
                    "password": SECRET_MASK,
                }
            },
        )

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is False
    assert "re-enter the credential" in body["message"]
    request_mock.assert_not_called()


def test_masked_credential_matching_target_resolves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[QbittorrentTestConfig] = []

    def _handler(cfg: QbittorrentTestConfig) -> object:
        called.append(cfg)
        return IntegrationTestResult(ok=True, message="ok")

    monkeypatch.setitem(HANDLERS, "qbittorrent", (QbittorrentTestConfig, _handler))
    monkeypatch.setattr(
        "miramedia.settings.router._integration_effective_section",
        lambda _integration: {
            "host": "qb.local",
            "port": 8080,
            "password": "stored-qb-pass",
        },
    )

    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/qbittorrent/test",
            json={
                "config": {
                    "host": "qb.local",
                    "port": 8080,
                    "password": SECRET_MASK,
                }
            },
        )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert called
    assert called[0].password == "stored-qb-pass"


_STORED_SMTP = {
    "smtp_host": "mail.example.com",
    "smtp_port": 587,
    "smtp_user": "mailer",
    "smtp_password": "stored-smtp-pass",
    "use_tls": True,
    "allow_self_signed": False,
}
_OMITTED = object()


def _run_smtp_test(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, object]
) -> tuple[dict[str, Any], MagicMock]:
    """Send the SMTP test with *changes*; return the body and the mail server."""
    server = MagicMock()
    monkeypatch.setattr(
        "miramedia.settings.integration_tests.open_smtp",
        MagicMock(return_value=server),
    )
    monkeypatch.setattr(
        "miramedia.settings.router._integration_effective_section",
        lambda _integration: dict(_STORED_SMTP),
    )
    config = {**_STORED_SMTP, "smtp_password": SECRET_MASK, **changes}
    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/smtp/test",
            json={"config": {k: v for k, v in config.items() if v is not _OMITTED}},
        )
    assert response.status_code == 200
    return response.json(), server


@pytest.mark.parametrize(
    "changes",
    [
        {"smtp_host": "evil.example.com"},
        {"smtp_port": 2525},
        {"use_tls": False},
        {"use_tls": "false"},
        {"use_tls": _OMITTED},
        {"allow_self_signed": True},
        {"allow_self_signed": "true"},
    ],
)
def test_masked_smtp_password_refused_for_changed_or_weaker_target(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, object]
) -> None:
    body, server = _run_smtp_test(monkeypatch, changes)

    assert body["ok"] is False
    assert "re-enter the credential" in body["message"]
    server.login.assert_not_called()


@pytest.mark.parametrize("changes", [{}, {"allow_self_signed": _OMITTED}])
def test_masked_smtp_password_resolves_for_unchanged_target(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, object]
) -> None:
    body, server = _run_smtp_test(monkeypatch, changes)

    assert body["ok"] is True
    server.login.assert_called_once_with("mailer", "stored-smtp-pass")


def test_typed_smtp_password_is_tested_against_a_changed_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body, server = _run_smtp_test(
        monkeypatch,
        {
            "smtp_host": "new.example.com",
            "use_tls": False,
            "smtp_password": "typed-pass",
        },
    )

    assert body["ok"] is True
    server.login.assert_called_once_with("mailer", "typed-pass")


def test_masked_torrent_password_refused_without_a_certificate_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = MagicMock(return_value=IntegrationTestResult(ok=True, message="ok"))
    monkeypatch.setitem(HANDLERS, "qbittorrent", (QbittorrentTestConfig, handler))
    monkeypatch.setattr(
        "miramedia.settings.router._integration_effective_section",
        lambda _integration: QbittorrentConfig(
            host="qb.local", password="stored-qb-pass"
        ).model_dump(mode="json"),
    )

    with integration_client() as client:
        response = client.post(
            "/api/v1/system/settings/integrations/qbittorrent/test",
            json={
                "config": {
                    "host": "qb.local",
                    "password": SECRET_MASK,
                    "allow_self_signed": True,
                }
            },
        )

    assert response.json()["ok"] is False
    assert "re-enter the credential" in response.json()["message"]
    handler.assert_not_called()


def test_sabnzbd_connection_error_does_not_echo_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "super-secret-api-key"
    exc = httpx2.ConnectError(f"Failed - apikey={secret}")
    monkeypatch.setattr(
        "httpx2.HTTPTransport.handle_request", MagicMock(side_effect=exc)
    )

    result = test_sabnzbd(
        SabnzbdTestConfig(host="http://localhost", port=8080, api_key=secret)
    )

    assert result.ok is False
    assert secret not in result.message


@contextmanager
def indexer_client(
    repo: object,
) -> Generator[TestClient]:
    from miramedia.auth.users import current_superuser
    from miramedia.database import get_session
    from miramedia.indexers.dependencies import get_indexer_repository
    from miramedia.main import app

    async def _stub_session() -> Any:
        yield None

    async def _superuser() -> Any:
        user = MagicMock()
        user.id = uuid.uuid4()
        user.is_superuser = True
        return user

    def _repo_dep() -> object:
        return repo

    prior = dict(app.dependency_overrides)
    app.dependency_overrides[get_session] = _stub_session
    app.dependency_overrides[current_superuser] = _superuser
    app.dependency_overrides[get_indexer_repository] = _repo_dep
    client = TestClient(app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)


def test_indexer_create_strips_mask_sentinel() -> None:
    from miramedia.indexers.schemas import (
        IndexerSiteCreate,
        IndexerSiteId,
        IndexerSiteRead,
    )

    captured: list[IndexerSiteCreate] = []
    now = datetime.now(UTC)

    class FakeIndexerRepository:
        async def create_site(self, data: IndexerSiteCreate) -> IndexerSiteRead:
            captured.append(data)
            return IndexerSiteRead(
                id=IndexerSiteId(uuid.uuid4()),
                name=data.name,
                site_type=data.site_type,
                url=data.url,
                available_urls=data.available_urls,
                api_key=data.api_key,
                supports_tv=data.supports_tv,
                supports_movies=data.supports_movies,
                categories_tv=data.categories_tv,
                categories_movies=data.categories_movies,
                cloudflare_protected=data.cloudflare_protected,
                enabled=data.enabled,
                is_preloaded=False,
                priority=data.priority,
                created_at=now,
                updated_at=now,
            )

    with indexer_client(FakeIndexerRepository()) as client:
        response = client.post(
            "/api/v1/indexers/sites",
            json={
                "name": "test-site",
                "url": "https://indexer.example/torznab",
                "api_key": SECRET_MASK,
            },
        )

    assert response.status_code == 201
    assert captured
    assert captured[0].api_key == ""
    assert captured[0].api_key != SECRET_MASK


def _run_test(integration: str, config: dict[str, object]) -> dict[str, Any]:
    with integration_client() as client:
        response = client.post(
            f"/api/v1/system/settings/integrations/{integration}/test",
            json={"config": config},
        )
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("status", [301, 302, 307, 308])
@pytest.mark.parametrize("integration", ["bazarr", "seerr", "gotify", "ntfy"])
def test_url_connection_test_fails_on_a_redirect(
    monkeypatch: pytest.MonkeyPatch, integration: str, status: int
) -> None:
    sent: list[requests.PreparedRequest] = []

    def _send(
        _adapter: object, request: requests.PreparedRequest, **_kwargs: object
    ) -> requests.Response:
        sent.append(request)
        response = requests.Response()
        response.request = request
        response.url = str(request.url)
        response.raw = MagicMock()
        response._content = b"{}"
        response.status_code = 200
        if len(sent) == 1:
            response.status_code = status
            response.headers["Location"] = "https://other.example/"
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", _send)

    body = _run_test(
        integration, {"url": "https://old.example/base", "api_key": "real-key"}
    )

    assert body["ok"] is False
    assert "final address" in body["message"]
    assert len(sent) == 1


_DISCOVERY_URL = "https://idp.example/.well-known/openid-configuration"
_DISCOVERY = {
    "issuer": "https://idp.example",
    "authorization_endpoint": "https://idp.example/authorize",
    "token_endpoint": "https://idp.example/token",
    "jwks_uri": "https://idp.example/jwks",
}


def _serve(
    monkeypatch: pytest.MonkeyPatch, status: int, payload: object, **headers: str
) -> list[str]:
    """Answer each httpx2 request; return the requested URLs."""
    sent: list[str] = []

    def _handle(_transport: object, request: httpx2.Request) -> httpx2.Response:
        sent.append(str(request.url))
        return httpx2.Response(status, json=payload, headers=headers, request=request)

    async def _handle_async(
        transport: object, request: httpx2.Request
    ) -> httpx2.Response:
        return _handle(transport, request)

    monkeypatch.setattr("httpx2.HTTPTransport.handle_request", _handle)
    monkeypatch.setattr("httpx2.AsyncHTTPTransport.handle_async_request", _handle_async)
    return sent


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"token_endpoint": "http://idp.example/token"}, "token_endpoint"),
        ({"userinfo_endpoint": "http://idp.example/me"}, "userinfo_endpoint"),
        ({"jwks_uri": None}, "jwks_uri"),
        ({"issuer": "http://idp.example"}, "issuer"),
        (
            {"token_endpoint_auth_methods_supported": ["private_key_jwt"]},
            "client_secret",
        ),
    ],
)
def test_oidc_connection_test_refuses_a_provider_that_the_save_refuses(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, object], expected: str
) -> None:
    _serve(monkeypatch, 200, {**_DISCOVERY, **changes})

    body = _run_test("oidc", {"configuration_endpoint": _DISCOVERY_URL})

    assert body["ok"] is False
    assert expected in body["message"]


def test_oidc_connection_test_accepts_a_valid_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _serve(monkeypatch, 200, _DISCOVERY)

    body = _run_test("oidc", {"configuration_endpoint": _DISCOVERY_URL})

    assert body["ok"] is True
    assert "https://idp.example" in body["message"]
    assert sent == [_DISCOVERY_URL]


@pytest.mark.parametrize("status", [302, 404])
def test_oidc_connection_test_shows_the_discovery_status(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    sent = _serve(monkeypatch, status, {}, Location="https://other.example/")

    body = _run_test("oidc", {"configuration_endpoint": _DISCOVERY_URL})

    assert body["ok"] is False
    assert str(status) in body["message"]
    assert sent == [_DISCOVERY_URL]


def test_sabnzbd_connection_test_calls_the_documented_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _serve(monkeypatch, 200, {"version": "4.5.0"})

    body = _run_test(
        "sabnzbd",
        {
            "host": "http://sabnzbd",
            "port": 8080,
            "api_key": "typed-key",
            "base_path": "/api",
            "verify_tls": True,
        },
    )

    assert body["ok"] is True
    assert "4.5.0" in body["message"]
    assert [url.partition("?")[0] for url in sent] == ["http://sabnzbd:8080/api"]


def test_sabnzbd_connection_test_refuses_a_host_without_a_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _serve(monkeypatch, 200, {"version": "4.5.0"})

    body = _run_test("sabnzbd", {"host": "sabnzbd", "port": 8080})

    assert body["ok"] is False
    assert "must include a scheme" in body["message"]
    assert sent == []


@pytest.mark.parametrize(
    ("status", "payload", "expected"),
    [
        (302, {}, "redirect"),
        (200, {"status": False, "error": "bad key typed-key"}, "bad key ***"),
    ],
)
def test_sabnzbd_connection_test_reports_a_client_failure(
    monkeypatch: pytest.MonkeyPatch, status: int, payload: object, expected: str
) -> None:
    sent = _serve(monkeypatch, status, payload, Location="https://other.example/")

    body = _run_test("sabnzbd", {"host": "http://sabnzbd", "api_key": "typed-key"})

    assert body["ok"] is False
    assert expected in body["message"]
    assert "typed-key" not in body["message"]
    assert len(sent) == 1


def _redirect_posts(
    monkeypatch: pytest.MonkeyPatch, host: str, status: int
) -> list[requests.PreparedRequest]:
    """Redirect each POST for *host* to another host; return all requests."""
    sent: list[requests.PreparedRequest] = []

    def _send(
        _adapter: object, request: requests.PreparedRequest, **_kwargs: object
    ) -> requests.Response:
        sent.append(request)
        response = requests.Response()
        response.request = request
        response.url = str(request.url)
        response.raw = MagicMock()
        response._content = b""
        response.status_code = 200
        if request.method == "POST" and urlsplit(response.url).hostname == host:
            response.status_code = status
            response.headers["Location"] = "https://other.example/login"
        elif request.method == "POST":
            response._content = json.dumps(
                {
                    "result": "success",
                    "arguments": {"version": "4.0.6", "rpc-version": 17},
                }
            ).encode()
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", _send)
    return sent


@pytest.mark.parametrize("status", [302, 307, 308])
def test_qbittorrent_connection_test_keeps_the_login_form_on_a_redirect(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    sent = _redirect_posts(monkeypatch, "qb.local", status)

    body = _run_test(
        "qbittorrent", {"host": "qb.local", "username": "u", "password": "secret"}
    )

    assert body["ok"] is False
    assert "final address" in body["message"]
    logins = [request.url for request in sent if "secret" in str(request.body)]
    assert logins == ["http://qb.local:8080/api/v2/auth/login"]
    assert all("other.example" not in str(request.url) for request in sent)


@pytest.mark.parametrize("status", [302, 307, 308])
def test_qbittorrent_client_keeps_the_login_form_on_a_redirect(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    monkeypatch.setattr(
        MiraMediaConfig().torrents,
        "qbittorrent",
        QbittorrentConfig(host="qb.local", port=8080, username="u", password="secret"),
    )
    sent = _redirect_posts(monkeypatch, "qb.local", status)

    with pytest.raises(qbittorrentapi.APIConnectionError, match="redirect"):
        QbittorrentDownloadClient().check_connection()

    logins = [request.url for request in sent if "secret" in str(request.body)]
    assert logins == ["http://qb.local:8080/api/v2/auth/login"]
    assert all("other.example" not in str(request.url) for request in sent)


def test_qbittorrent_client_still_logs_in_after_a_scheme_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The library finds HTTPS with a HEAD request, which has no credential."""
    monkeypatch.setattr(
        MiraMediaConfig().torrents,
        "qbittorrent",
        QbittorrentConfig(host="qb.local", port=8443, username="u", password="secret"),
    )
    sent: list[requests.PreparedRequest] = []

    def _send(
        _adapter: object, request: requests.PreparedRequest, **_kwargs: object
    ) -> requests.Response:
        sent.append(request)
        response = requests.Response()
        response.request = request
        response.url = str(request.url)
        response.raw = MagicMock()
        response._content = b"Ok."
        response.status_code = 200
        if response.url.startswith("http:"):
            response.status_code = 301
            response.headers["Location"] = "https://qb.local:8443/"
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", _send)

    QbittorrentDownloadClient().check_connection()

    logins = [request.url for request in sent if "secret" in str(request.body)]
    assert logins == ["https://qb.local:8443/api/v2/auth/login"]


def _answer_only_plain_http(
    monkeypatch: pytest.MonkeyPatch,
) -> list[requests.PreparedRequest]:
    sent: list[requests.PreparedRequest] = []

    def _send(
        _adapter: object, request: requests.PreparedRequest, **_kwargs: object
    ) -> requests.Response:
        sent.append(request)
        if str(request.url).startswith("https:"):
            raise requests.ConnectionError
        response = requests.Response()
        response.request = request
        response.url = str(request.url)
        response.raw = MagicMock()
        response._content = b"Ok."
        response.status_code = 200
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", _send)
    return sent


def test_qbittorrent_client_keeps_the_protocol_of_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        MiraMediaConfig().torrents,
        "qbittorrent",
        QbittorrentConfig(
            host="https://qb.local", port=8443, username="u", password="secret"
        ),
    )
    sent = _answer_only_plain_http(monkeypatch)

    with pytest.raises(qbittorrentapi.APIConnectionError):
        QbittorrentDownloadClient().check_connection()

    assert sent
    assert all(str(request.url).startswith("https:") for request in sent)


def test_qbittorrent_connection_test_keeps_the_protocol_of_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _answer_only_plain_http(monkeypatch)

    body = _run_test(
        "qbittorrent",
        {"host": "https://qb.local", "port": 8443, "username": "u", "password": "s"},
    )

    assert body["ok"] is False
    assert sent
    assert all(str(request.url).startswith("https:") for request in sent)


@pytest.mark.parametrize("status", [307, 308])
@pytest.mark.parametrize("real_client", [True, False])
def test_transmission_password_stays_on_its_host_after_a_redirect(
    monkeypatch: pytest.MonkeyPatch, status: int, real_client: bool
) -> None:
    config = TransmissionConfig(
        host="tr.local",
        port=9091,
        https_enabled=False,
        path="/transmission/rpc",
        username="u",
        password="secret",
    )
    monkeypatch.setattr(MiraMediaConfig().torrents, "transmission", config)
    sent = _redirect_posts(monkeypatch, "tr.local", status)

    if real_client:
        TransmissionDownloadClient()
    else:
        _run_test("transmission", config.model_dump(mode="json"))

    credentials = {
        urlsplit(str(request.url)).hostname: "Authorization" in request.headers
        or "secret" in str(request.url)
        for request in sent
    }
    assert credentials == {"tr.local": True, "other.example": False}


def test_ntfy_connection_test_uses_the_exact_delivery_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Delivery posts to the configured URL with no change."""
    sent = _redirect_posts(monkeypatch, "unused", 307)

    _run_test("ntfy", {"url": "https://ntfy.example/topic/"})

    assert [request.url for request in sent] == ["https://ntfy.example/topic/"]


def _answer_all(
    monkeypatch: pytest.MonkeyPatch, status: int, text: str
) -> list[requests.PreparedRequest]:
    """Answer each request with the same response; return all requests."""
    sent: list[requests.PreparedRequest] = []

    def _send(
        _adapter: object, request: requests.PreparedRequest, **_kwargs: object
    ) -> requests.Response:
        sent.append(request)
        response = requests.Response()
        response.request = request
        response.url = str(request.url)
        response.raw = MagicMock()
        response._content = text.encode()
        response.status_code = status
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", _send)
    return sent


@pytest.mark.parametrize(
    ("host", "base"),
    [
        ("http://qbittorrent", "http://qbittorrent:8080"),
        ("https://qbittorrent", "https://qbittorrent:8080"),
        ("qbittorrent", "http://qbittorrent:8080"),
        ("http://qbittorrent:9000", "http://qbittorrent:9000"),
        ("http://proxy.example/qbt", "http://proxy.example:8080/qbt"),
    ],
)
def test_qbittorrent_connection_test_uses_the_address_of_the_client(
    monkeypatch: pytest.MonkeyPatch, host: str, base: str
) -> None:
    config = QbittorrentConfig(host=host, port=8080, username="u", password="secret")
    monkeypatch.setattr(MiraMediaConfig().torrents, "qbittorrent", config)
    sent = _answer_all(monkeypatch, 200, "Ok.")

    body = _run_test("qbittorrent", config.model_dump(mode="json"))
    tested = [request.url for request in sent if "secret" in str(request.body)]
    sent.clear()
    QbittorrentDownloadClient().check_connection()
    used = [request.url for request in sent if "secret" in str(request.body)]

    assert body["ok"] is True
    assert tested == used == [f"{base}/api/v2/auth/login"]


@pytest.mark.parametrize(
    ("status", "text", "ok"),
    [(200, "Ok.", True), (200, "", True), (200, "Fails.", False), (401, "", False)],
)
def test_qbittorrent_connection_test_reads_the_login_answer_as_the_client(
    monkeypatch: pytest.MonkeyPatch, status: int, text: str, ok: bool
) -> None:
    _answer_all(monkeypatch, status, text)

    body = _run_test(
        "qbittorrent",
        {"host": "http://qbittorrent", "username": "u", "password": "secret"},
    )

    assert body["ok"] is ok
    assert ok or "Login failed" in body["message"]


def test_qbittorrent_connection_test_reports_an_unreachable_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "requests.adapters.HTTPAdapter.send",
        MagicMock(side_effect=requests.exceptions.ConnectionError("refused")),
    )

    body = _run_test(
        "qbittorrent", {"host": "http://qbittorrent", "password": "secret"}
    )

    assert body["ok"] is False
    assert "timeout or unreachable host" in body["message"]


def test_transmission_connection_test_accepts_the_documented_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = TransmissionConfig(
        host="localhost",
        port=9091,
        path="/transmission/rpc",
        https_enabled=True,
        username="admin",
        password="admin",
    )
    monkeypatch.setattr(MiraMediaConfig().torrents, "transmission", config)
    sent = _redirect_posts(monkeypatch, "unused", 307)

    body = _run_test("transmission", config.model_dump(mode="json"))
    tested = {urlsplit(str(request.url)) for request in sent}
    sent.clear()
    TransmissionDownloadClient()
    used = {urlsplit(str(request.url)) for request in sent}

    assert body["ok"] is True
    for urls in (tested, used):
        assert {(u.scheme, u.hostname, u.port, u.path) for u in urls} == {
            ("https", "localhost", 9091, "/transmission/rpc")
        }
