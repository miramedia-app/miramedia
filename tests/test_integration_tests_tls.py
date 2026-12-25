"""TLS verification behavior for settings integration test handlers."""

from __future__ import annotations

import ssl
from typing import Any
from unittest.mock import MagicMock

import httpx2
import pytest
import requests

from miramedia.settings.integration_tests import (
    QbittorrentTestConfig,
    SabnzbdTestConfig,
    TransmissionTestConfig,
    test_qbittorrent,
    test_sabnzbd,
    test_transmission,
)


@pytest.mark.parametrize("extra", [{}, {"allow_self_signed": True}])
def test_qbittorrent_always_verifies_tls_as_the_client(
    monkeypatch: pytest.MonkeyPatch, extra: dict[str, bool]
) -> None:
    verified: list[object] = []

    def _send(
        _adapter: object, request: requests.PreparedRequest, **kwargs: object
    ) -> requests.Response:
        verified.append(kwargs["verify"])
        response = requests.Response()
        response.request = request
        response.url = str(request.url)
        response.raw = MagicMock()
        response._content = b"Ok."
        response.status_code = 200
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", _send)

    cfg = QbittorrentTestConfig.model_validate({"host": "https://qb.local", **extra})
    assert test_qbittorrent(cfg).ok is True
    assert verified
    assert False not in verified


def test_qbittorrent_ssl_error_returns_actionable_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _send(
        _adapter: object, request: requests.PreparedRequest, **_kwargs: object
    ) -> requests.Response:
        if str(request.url).startswith("https:"):
            raise requests.exceptions.SSLError
        raise requests.exceptions.ConnectionError

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", _send)

    result = test_qbittorrent(QbittorrentTestConfig(host="https://qb.local"))
    assert result.ok is False
    assert "trusted certificate" in result.message


@pytest.mark.parametrize("extra", [{}, {"allow_self_signed": True}])
def test_transmission_always_verifies_tls_as_the_client(
    monkeypatch: pytest.MonkeyPatch, extra: dict[str, bool]
) -> None:
    verified: list[object] = []

    def _send(
        _adapter: object, request: requests.PreparedRequest, **kwargs: object
    ) -> requests.Response:
        verified.append(kwargs["verify"])
        response = requests.Response()
        response.request = request
        response.url = str(request.url)
        response.raw = MagicMock()
        response._content = (
            b'{"result": "success",'
            b' "arguments": {"version": "4.0.6", "rpc-version": 17}}'
        )
        response.status_code = 200
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", _send)

    cfg = TransmissionTestConfig.model_validate({"https_enabled": True, **extra})
    result = test_transmission(cfg)
    assert result.ok is True
    assert "4.0.6" in result.message
    assert verified
    assert False not in verified


@pytest.mark.parametrize(
    ("status", "error", "expected"),
    [
        (0, requests.exceptions.SSLError(), "trusted certificate"),
        (0, requests.exceptions.ConnectionError(), "unreachable host"),
        (0, requests.exceptions.ReadTimeout(), "timeout"),
        (401, None, "Authentication failed"),
        (502, None, "HTTP 502"),
    ],
)
def test_transmission_reports_a_client_failure(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    error: Exception | None,
    expected: str,
) -> None:
    def _send(
        _adapter: object, request: requests.PreparedRequest, **_kwargs: object
    ) -> requests.Response:
        if error is not None:
            raise error
        response = requests.Response()
        response.request = request
        response.url = str(request.url)
        response.raw = MagicMock()
        response._content = b""
        response.status_code = status
        return response

    monkeypatch.setattr("requests.adapters.HTTPAdapter.send", _send)

    result = test_transmission(
        TransmissionTestConfig(username="admin", password="typed-secret")
    )
    assert result.ok is False
    assert expected in result.message
    assert "typed-secret" not in result.message


@pytest.mark.parametrize("verify_tls", [True, False])
def test_sabnzbd_uses_the_verify_tls_setting(
    monkeypatch: pytest.MonkeyPatch, verify_tls: bool
) -> None:
    contexts: list[Any] = []

    def _handle(
        transport: httpx2.HTTPTransport, request: httpx2.Request
    ) -> httpx2.Response:
        pool: Any = transport._pool
        contexts.append(pool._ssl_context)
        return httpx2.Response(200, json={"version": "4.2.0"}, request=request)

    monkeypatch.setattr("httpx2.HTTPTransport.handle_request", _handle)

    result = test_sabnzbd(
        SabnzbdTestConfig(host="https://sabnzbd", verify_tls=verify_tls)
    )

    assert result.ok is True
    expected = ssl.CERT_REQUIRED if verify_tls else ssl.CERT_NONE
    assert [context.verify_mode for context in contexts] == [expected]


def test_sabnzbd_certificate_error_names_the_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"
    monkeypatch.setattr(
        "httpx2.HTTPTransport.handle_request",
        MagicMock(side_effect=httpx2.ConnectError(message)),
    )

    result = test_sabnzbd(SabnzbdTestConfig(host="https://sabnzbd"))

    assert result.ok is False
    assert "verify_tls" in result.message
