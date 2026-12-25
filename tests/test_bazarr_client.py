"""Unit tests for miramedia.subtitles.bazarr_client."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from requests.adapters import HTTPAdapter
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import Timeout

from miramedia.subtitles.bazarr_client import BazarrClient


@pytest.fixture
def client() -> BazarrClient:
    return BazarrClient(url="http://bazarr:6767", api_key="secret-key")


def test_notify_episode_files_imported_payload(client: BazarrClient) -> None:
    with patch.object(client.session, "post", return_value=_ok_response()) as post:
        ok = client.notify_episode_files_imported([42], [7])

    assert ok is True
    post.assert_called_once_with(
        "http://bazarr:6767/api/webhooks/sonarr",
        json={
            "eventType": "Download",
            "episodeFiles": [{"id": 42}],
            "episodes": [{"id": 7}],
        },
        timeout=30,
        allow_redirects=False,
    )


def test_notify_movie_file_imported_payload(client: BazarrClient) -> None:
    with patch.object(client.session, "post", return_value=_ok_response()) as post:
        ok = client.notify_movie_file_imported(99, 3)

    assert ok is True
    post.assert_called_once_with(
        "http://bazarr:6767/api/webhooks/radarr",
        json={
            "eventType": "Download",
            "movieFile": {"id": 99},
            "movie": {"id": 3},
        },
        timeout=30,
        allow_redirects=False,
    )


def test_client_sets_x_api_key_header() -> None:
    client = BazarrClient(url="http://bazarr:6767", api_key="secret-key")
    assert client.session.headers["X-API-KEY"] == "secret-key"


def test_post_connection_error_returns_false(client: BazarrClient) -> None:
    with patch.object(
        client.session,
        "post",
        side_effect=RequestsConnectionError("down"),
    ):
        assert client.notify_episode_files_imported([1], [2]) is False


def test_post_timeout_returns_false(client: BazarrClient) -> None:
    with patch.object(client.session, "post", side_effect=Timeout("slow")):
        assert client.notify_movie_file_imported(1, 2) is False


def test_post_http_error_returns_false(client: BazarrClient) -> None:
    response = MagicMock(status_code=500)
    response.raise_for_status.side_effect = requests.HTTPError("500")
    with patch.object(client.session, "post", return_value=response):
        assert client.notify_episode_files_imported([1], [2]) is False


def test_test_connection_success(client: BazarrClient) -> None:
    with patch.object(client.session, "get", return_value=_ok_response({"ok": True})):
        assert client.test_connection() is True


@pytest.mark.parametrize("status_code", [302, 307])
@pytest.mark.parametrize(
    "call",
    [
        lambda client: client.test_connection(),
        lambda client: client.notify_movie_file_imported(1, 2),
    ],
    ids=["get", "post"],
)
def test_redirect_fails_without_a_request_to_the_new_host(
    monkeypatch: pytest.MonkeyPatch,
    client: BazarrClient,
    call: Callable[[BazarrClient], bool],
    status_code: int,
) -> None:
    urls: list[str | None] = []

    def fake_send(
        _self: HTTPAdapter, request: requests.PreparedRequest, **_kwargs: Any
    ) -> requests.Response:
        urls.append(request.url)
        response = requests.Response()
        response.request = request
        response.url = request.url or ""
        response._content = b"{}"
        response.status_code = 200
        if len(urls) == 1:
            response.status_code = status_code
            response.headers["Location"] = "https://other.example.test/steal"
        return response

    monkeypatch.setattr(HTTPAdapter, "send", fake_send)

    assert call(client) is False
    assert len(urls) == 1
    assert str(urls[0]).startswith("http://bazarr:6767/api/")


def _ok_response(json_data: dict | None = None) -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = json_data or {}
    return response
