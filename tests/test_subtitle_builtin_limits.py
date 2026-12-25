"""The limits of the providers that ship with subliminal."""

from __future__ import annotations

import gzip
import io
import socket
from typing import Any

import pytest
import requests
from requests.adapters import HTTPAdapter
from subliminal.providers import (
    addic7ed,
    gestdown,
    napiprojekt,
    opensubtitlescom,
    subtis,
    subtitulamos,
)
from urllib3 import HTTPResponse

import miramedia.subtitles.providers  # noqa: F401 - installs the limits
from miramedia.subtitles import builtin_limits
from miramedia.subtitles.bounded_decode import (
    MAX_SUBTITLE_MEMBER_BYTES,
    MAX_SUBTITLE_RESPONSE_BYTES,
    ProviderRequestRefusedError,
    ResponseReadLimitError,
)

URL = "https://provider.example/file"


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, dict, bytes]]:
    """Answer each request from this list, with one public address."""
    queue: list[tuple[int, dict, bytes]] = []

    def send(
        self: HTTPAdapter, request: requests.PreparedRequest, **_: object
    ) -> requests.Response:
        status, headers, body = queue.pop(0)
        raw = HTTPResponse(
            io.BytesIO(body), status=status, headers=headers, preload_content=False
        )
        return self.build_response(request, raw)

    def resolve(host: str, *_: object) -> list[Any]:
        address = "10.0.0.5" if host == "internal.example" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))]

    monkeypatch.setattr(HTTPAdapter, "send", send)
    monkeypatch.setattr(builtin_limits.socket, "getaddrinfo", resolve)
    return queue


@pytest.mark.parametrize(
    "module", [addic7ed, gestdown, napiprojekt, opensubtitlescom, subtis, subtitulamos]
)
def test_each_provider_has_the_session_with_limits(module: Any) -> None:
    assert module.Session is builtin_limits.BoundedSession


def test_a_normal_answer_is_complete(answers: list) -> None:
    answers += [
        (302, {"Location": "/other"}, b"moved"),
        (200, {"Content-Type": "application/json"}, b'{"a": 1}'),
    ]
    response = builtin_limits.BoundedSession().get(URL)
    assert response.json() == {"a": 1}
    assert response.url == "https://provider.example/other"


@pytest.mark.parametrize("status", [200, 302])
def test_a_large_body_is_refused(answers: list, status: int) -> None:
    body = bytes(MAX_SUBTITLE_RESPONSE_BYTES + 1)
    answers.append((status, {"Location": "/other"}, body))
    with pytest.raises(ResponseReadLimitError):
        builtin_limits.BoundedSession().get(URL)


@pytest.mark.parametrize(
    "target", ["https://internal.example/", "http://provider.example/"]
)
def test_a_redirect_to_an_internal_or_plain_address_is_refused(
    answers: list, target: str
) -> None:
    answers += [(302, {"Location": target}, b""), (200, {}, b"secret")]
    with pytest.raises(ProviderRequestRefusedError):
        builtin_limits.BoundedSession().get(URL)
    assert len(answers) == 1


def test_a_slow_answer_ends(answers: list, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(builtin_limits, "_MAX_SECONDS", -1.0)
    answers.append((200, {}, b"text"))
    with pytest.raises(ProviderRequestRefusedError):
        builtin_limits.BoundedSession().get(URL)


def test_the_gzip_reader_of_napiprojekt_has_a_limit() -> None:
    small = gzip.compress(b"text")
    large = gzip.compress(bytes(MAX_SUBTITLE_MEMBER_BYTES + 1))
    reader: Any = napiprojekt.GzipFile
    assert reader(fileobj=io.BytesIO(small)).read() == b"text"
    with pytest.raises(ResponseReadLimitError):
        reader(fileobj=io.BytesIO(large)).read()
