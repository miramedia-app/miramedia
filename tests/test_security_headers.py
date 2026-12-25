"""Baseline security response header coverage for the API app."""

from __future__ import annotations

import base64
import gzip
import hashlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from miramedia.core.live_middleware import LiveCORSMiddleware
from miramedia.core.security_headers import SecurityHeadersMiddleware
from miramedia.settings.service import apply_live_config_from_overrides

pytestmark = pytest.mark.usefixtures("health_engine")

_BASELINE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
_HSTS_HEADER = "Strict-Transport-Security"
_HSTS_VALUE = "max-age=31536000; includeSubDomains"
_CSP_REPORT_ONLY_HEADER = "Content-Security-Policy-Report-Only"
_CSP_HEADER = "Content-Security-Policy"
_CSP_PREFIX = "default-src 'self'"


def _health_client() -> TestClient:
    from miramedia.database import get_session
    from miramedia.main import app

    async def _stub_session() -> Any:
        yield None

    app.dependency_overrides[get_session] = _stub_session
    return TestClient(app, raise_server_exceptions=False)


def _clear_overrides() -> None:
    from miramedia.main import app

    app.dependency_overrides.clear()


def test_baseline_security_headers_on_json_response() -> None:
    client = _health_client()
    try:
        response = client.get("/api/v1/health")
        assert response.status_code == 200, response.text
        for name, value in _BASELINE_HEADERS.items():
            assert response.headers.get(name) == value
        assert _HSTS_HEADER not in response.headers
    finally:
        _clear_overrides()


@pytest.mark.parametrize(
    ("overrides", "expect_hsts"),
    [
        ({"misc": {"frontend_url": "http://localhost:8000/"}}, False),
        ({"misc": {"frontend_url": "https://media.example.com/"}}, True),
        (
            {
                "misc": {"frontend_url": "http://localhost:8000/"},
                "auth": {"cookie_secure": True},
            },
            True,
        ),
    ],
)
def test_hsts_gated_on_secure_cookie_logic(
    overrides: dict[str, Any],
    expect_hsts: bool,
) -> None:
    apply_live_config_from_overrides(overrides)
    client = _health_client()
    try:
        response = client.get("/api/v1/health")
        assert response.status_code == 200, response.text
        for name, value in _BASELINE_HEADERS.items():
            assert response.headers.get(name) == value
        if expect_hsts:
            assert response.headers.get(_HSTS_HEADER) == _HSTS_VALUE
        else:
            assert _HSTS_HEADER not in response.headers
    finally:
        _clear_overrides()


def test_correlation_id_still_present_with_security_headers() -> None:
    client = _health_client()
    try:
        response = client.get("/api/v1/health")
        assert response.status_code == 200, response.text
        assert response.headers.get("X-Correlation-ID")
        for name, value in _BASELINE_HEADERS.items():
            assert response.headers.get(name) == value
    finally:
        _clear_overrides()


def test_cors_exposes_the_paging_headers() -> None:
    from miramedia.main import app

    for middleware in app.user_middleware:
        if middleware.cls is LiveCORSMiddleware:
            expose_headers = middleware.kwargs.get("expose_headers", [])
            assert set(expose_headers) == {"X-Total-Count", "X-Next-Cursor"}
            return
    pytest.fail("LiveCORSMiddleware not registered")


def test_csp_is_enforced_by_default() -> None:
    client = _health_client()
    try:
        headers = client.get("/api/v1/health").headers
        policy = headers[_CSP_HEADER]
        assert policy.startswith(_CSP_PREFIX)
        assert "script-src 'self';" in policy
        assert "report-uri /api/v1/analytics/csp" in policy
        assert _CSP_REPORT_ONLY_HEADER not in headers
    finally:
        _clear_overrides()


def test_csp_report_only_toggle() -> None:
    apply_live_config_from_overrides({"misc": {"csp_enforce": False}})
    client = _health_client()
    try:
        headers = client.get("/api/v1/health").headers
        assert headers[_CSP_REPORT_ONLY_HEADER].startswith(_CSP_PREFIX)
        assert _CSP_HEADER not in headers
    finally:
        _clear_overrides()


@pytest.mark.parametrize("encoding", ["identity", "gzip"])
def test_page_policy_has_the_hash_of_each_inline_script(
    tmp_path: Path, encoding: str
) -> None:
    from miramedia.main import CachedStaticFiles

    inline = "self.__next_f.push([1])"
    html = f'<script src="/a.js" async=""></script><script id="x">{inline}</script>'
    (tmp_path / "index.html").write_text(html)
    (tmp_path / "page.html").write_text(html)
    (tmp_path / "page.html.gz").write_bytes(gzip.compress(html.encode()))
    app = SecurityHeadersMiddleware(CachedStaticFiles(directory=tmp_path, html=True))
    client = TestClient(app)
    digest = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()

    for url in ("/", "/page.html"):
        response = client.get(url, headers={"Accept-Encoding": encoding})
        assert response.text == html
        policy = response.headers[_CSP_HEADER]
        assert f"script-src 'self' 'sha256-{digest}';" in policy

    # A new policy on a 304 would replace the hashes that the browser stored.
    etag = client.get("/").headers["ETag"]
    unchanged = client.get("/", headers={"If-None-Match": etag})
    assert unchanged.status_code == 304
    assert _CSP_HEADER not in unchanged.headers


def test_csp_report_logs_only_the_origin_one_time(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from miramedia.observability import router

    router._logged_violations.clear()
    client = _health_client()
    report = {
        "csp-report": {
            "violated-directive": "script-src-elem",
            "blocked-uri": "https://cdn.example/private/path.js?token=abc",
        }
    }
    try:
        for _ in range(2):
            response = client.post("/api/v1/analytics/csp", json=report)
            assert response.status_code == 204
        lines = [m for m in caplog.messages if "The browser blocked" in m]
        assert lines == [
            "The browser blocked a resource: script-src-elem from https://cdn.example"
        ]
        assert client.post("/api/v1/analytics/csp", content=b"{}").status_code == 422
        big = client.post("/api/v1/analytics/csp", content=b"x" * 20_000)
        assert big.status_code == 413
    finally:
        _clear_overrides()


def test_csp_disabled_toggle() -> None:
    apply_live_config_from_overrides({"misc": {"csp_enabled": False}})
    client = _health_client()
    try:
        response = client.get("/api/v1/health")
        assert response.status_code == 200, response.text
        assert _CSP_HEADER not in response.headers
        assert _CSP_REPORT_ONLY_HEADER not in response.headers
    finally:
        _clear_overrides()


def test_new_baseline_headers_present() -> None:
    client = _health_client()
    try:
        response = client.get("/api/v1/health")
        assert response.status_code == 200, response.text
        assert response.headers.get("Permissions-Policy") == (
            "camera=(), microphone=(), geolocation=()"
        )
        assert response.headers.get("Cross-Origin-Opener-Policy") == "same-origin"
    finally:
        _clear_overrides()


def test_preflight_gets_security_headers() -> None:
    origin = "http://cors-test.example"
    client = _health_client()
    try:
        apply_live_config_from_overrides({"misc": {"cors_urls": [origin]}})
        response = client.options(
            "/api/v1/health",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert response.status_code == 200, response.text
        assert response.headers.get("X-Content-Type-Options") == "nosniff"
        assert response.headers["Access-Control-Allow-Origin"] == origin
    finally:
        _clear_overrides()


def test_cors_follows_the_settings_without_a_restart() -> None:
    client = _health_client()
    origin = "http://late.example"

    def allowed_origin() -> str | None:
        response = client.get("/api/v1/health", headers={"Origin": origin})
        return response.headers.get("Access-Control-Allow-Origin")

    try:
        assert allowed_origin() is None
        apply_live_config_from_overrides({"misc": {"cors_urls": [origin]}})
        assert allowed_origin() == origin
        apply_live_config_from_overrides({"misc": {"cors_urls": []}})
        assert allowed_origin() is None
    finally:
        _clear_overrides()


def test_unhandled_error_gets_security_headers(override_dependency: Any) -> None:
    from miramedia.auth.users import current_superuser
    from miramedia.main import app

    async def _broken_dependency() -> None:
        msg = "private failure detail"
        raise RuntimeError(msg)

    apply_live_config_from_overrides(
        {"misc": {"frontend_url": "https://media.example.com/"}}
    )
    override_dependency(current_superuser, _broken_dependency)

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/v1/health/details")

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    for name, value in _BASELINE_HEADERS.items():
        assert response.headers.get(name) == value
    assert response.headers.get(_HSTS_HEADER) == _HSTS_VALUE
    assert response.headers[_CSP_HEADER].startswith(_CSP_PREFIX)


def test_security_headers_middleware_is_pure_asgi() -> None:
    assert not issubclass(SecurityHeadersMiddleware, BaseHTTPMiddleware)
