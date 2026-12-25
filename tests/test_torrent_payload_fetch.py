"""Tests for guarded torrent payload HTTP retrieval."""

from __future__ import annotations

import io
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests
from requests.adapters import HTTPAdapter
from urllib3 import HTTPResponse

from miramedia.indexers.config import IndexerConfig, ProwlarrConfig
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents import fetch, inspection
from miramedia.torrents.backends.qbittorrent import QbittorrentDownloadClient
from miramedia.torrents.backends.transmission import TransmissionDownloadClient
from miramedia.torrents.config import TorrentConfig
from miramedia.torrents.fetch import (
    _MAX_TORRENT_PAYLOAD_BYTES,
    _guarded_fetch_torrent,
)
from miramedia.torrents.inspection import (
    TorrentInspection,
    inspect_torrent,
    load_torrent,
)
from tests.test_torrent_parsing_bencode import (
    SINGLE_EXPECTED_HASH,
    SINGLE_TORRENT_BYTES,
)

_PUBLIC_IPV4 = "93.184.216.34"
_PASSKEY = "SECRET_PASSKEY_TOKEN"


def _addrinfo_for_ips(*ips: str):
    def fake_getaddrinfo(_host: str, port: object, *_args: object, **_kwargs: object):
        del port
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))
            if ":" not in ip
            else (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (ip, 0, 0, 0))
            for ip in ips
        ]

    return fake_getaddrinfo


@pytest.fixture(autouse=True)
def _public_example_com_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host: str, port: object, *_args: object, **_kwargs: object):
        del port
        if host == "example.com":
            return [
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    6,
                    "",
                    (_PUBLIC_IPV4, 0),
                )
            ]
        msg = "unexpected host in test: " + host
        raise socket.gaierror(msg)

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


@pytest.fixture(autouse=True)
def indexers(monkeypatch: pytest.MonkeyPatch) -> IndexerConfig:
    config = IndexerConfig()
    for module in (fetch, inspection):
        monkeypatch.setattr(
            module, "MiraMediaConfig", lambda: SimpleNamespace(indexers=config)
        )
    return config


class FakeResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        chunks: list[bytes] | None = None,
    ) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = chunks or []
        self.closed = False

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            response = requests.Response()
            response.status_code = self.status_code
            raise requests.HTTPError(response=response)

    def iter_content(self, chunk_size: int = 0):
        del chunk_size
        yield from self._chunks

    def close(self) -> None:
        self.closed = True


def _indexer(title: str, download_url: str) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url=download_url,
        flags=[],
        size=1,
        usenet=False,
        age=0,
        indexer="test",
    )


def test_guarded_fetch_public_destination_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b"d4:teste"
    seen: dict[str, object] = {}

    def fake_get(url: str, **kwargs: object) -> FakeResponse:
        seen.update(kwargs, url=url)
        return FakeResponse(chunks=[payload])

    monkeypatch.setattr(fetch.requests, "get", fake_get)

    assert (
        _guarded_fetch_torrent(
            f"https://example.com/files/safe.torrent?passkey={_PASSKEY}",
            timeout=5,
        )
        == payload
    )
    assert seen["stream"] is True
    assert seen["timeout"] == 5
    assert seen["allow_redirects"] is False


@pytest.mark.parametrize(
    ("url", "ips"),
    [
        ("http://127.0.0.1/a.torrent", ("127.0.0.1",)),
        ("http://localhost/a.torrent", ("127.0.0.1",)),
        ("http://[::1]/a.torrent", ("::1",)),
        ("http://10.0.0.1/a.torrent", ("10.0.0.1",)),
        ("http://169.254.0.1/a.torrent", ("169.254.0.1",)),
        ("http://224.0.0.1/a.torrent", ("224.0.0.1",)),
        ("http://0.0.0.0/a.torrent", ("0.0.0.0",)),  # noqa: S104
        ("http://example.com/a.torrent", ("fe80::1",)),
        ("http://example.com/a.torrent", ("fc00::1",)),
        ("http://example.com/a.torrent", ("fec0::1",)),
        ("http://example.com/a.torrent", ("feff::1",)),
        ("http://example.com/a.torrent", ("::ffff:127.0.0.1",)),
        ("http://example.com/a.torrent", ("::ffff:10.0.0.1",)),
        ("http://example.com/a.torrent", ("::ffff:169.254.169.254",)),
        ("http://example.com/a.torrent", ("::127.0.0.1",)),
        ("http://example.com/a.torrent", ("64:ff9b::127.0.0.1",)),
        ("http://example.com/a.torrent", ("64:ff9b::10.0.0.1",)),
        ("http://example.com/a.torrent", ("64:ff9b:1::7f00:1",)),
        ("http://example.com/a.torrent", ("2002:7f00:1::1",)),
    ],
)
def test_guarded_fetch_rejects_blocked_addresses(
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    ips: tuple[str, ...],
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _addrinfo_for_ips(*ips))
    with pytest.raises(ValueError, match="Blocked resolved address"):
        _guarded_fetch_torrent(url, timeout=5)


def test_guarded_fetch_rejects_mixed_dns_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _addrinfo_for_ips(_PUBLIC_IPV4, "10.0.0.1"),
    )
    with pytest.raises(ValueError, match="Blocked resolved address"):
        _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/a.torrent",
        "file:///etc/passwd",
        f"http://user:{_PASSKEY}@example.com/a.torrent",
        "http://",
    ],
)
def test_guarded_fetch_rejects_invalid_schemes_and_userinfo(url: str) -> None:
    with pytest.raises(ValueError, match=r"."):
        _guarded_fetch_torrent(url, timeout=5)


def test_guarded_fetch_rejects_redirect_to_private_destination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"count": 0}

    def fake_get(_url: str, **_kwargs: object) -> FakeResponse:
        calls["count"] += 1
        if calls["count"] == 1:
            return FakeResponse(
                status_code=302,
                headers={"Location": "http://127.0.0.1/evil.torrent"},
            )
        return FakeResponse(chunks=[b"x"])

    monkeypatch.setattr(fetch.requests, "get", fake_get)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *_a, **_k: _addrinfo_for_ips(
            "127.0.0.1" if host in {"127.0.0.1", "localhost"} else _PUBLIC_IPV4
        )(host, None),
    )

    with pytest.raises(ValueError, match="Blocked resolved address"):
        _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5)


def test_guarded_fetch_rejects_redirect_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_get(_url: str, **_kwargs: object) -> FakeResponse:
        return FakeResponse(
            status_code=302,
            headers={"Location": "/loop.torrent"},
        )

    monkeypatch.setattr(fetch.requests, "get", fake_get)

    with pytest.raises(
        ValueError, match="Exceeded maximum number of torrent payload redirects"
    ):
        _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5)


def test_guarded_fetch_follows_relative_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"count": 0}
    payload = b"d4:done"

    def fake_get(url: str, **_kwargs: object) -> FakeResponse:
        calls["count"] += 1
        if calls["count"] == 1:
            return FakeResponse(status_code=302, headers={"Location": "/final.torrent"})
        assert url == "http://example.com/final.torrent"
        return FakeResponse(chunks=[payload])

    monkeypatch.setattr(fetch.requests, "get", fake_get)

    assert _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5) == payload


class CountingBody(io.BytesIO):
    bytes_read = 0

    def read(self, size: int | None = -1, /) -> bytes:
        data = super().read(size)
        self.bytes_read += len(data)
        return data


def test_redirect_answer_body_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redirect_body = CountingBody(b"x" * (1 << 20))

    def send(
        adapter: HTTPAdapter, request: requests.PreparedRequest, **_kwargs: object
    ) -> requests.Response:
        if request.path_url == "/a.torrent":
            raw = HTTPResponse(
                redirect_body,
                headers={"Location": "/final.torrent"},
                status=302,
                preload_content=False,
            )
        else:
            raw = HTTPResponse(
                io.BytesIO(b"d4:done"), status=200, preload_content=False
            )
        return adapter.build_response(request, raw)

    monkeypatch.setattr(HTTPAdapter, "send", send)

    assert (
        _guarded_fetch_torrent("http://example.com/a.torrent", timeout=1) == b"d4:done"
    )
    assert redirect_body.bytes_read == 0


def test_guarded_fetch_rejects_oversized_content_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        fetch.requests,
        "get",
        lambda *_a, **_k: FakeResponse(
            headers={"Content-Length": str(_MAX_TORRENT_PAYLOAD_BYTES + 1)}
        ),
    )

    with pytest.raises(ValueError, match="Content-Length"):
        _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5)


def test_guarded_fetch_rejects_oversized_streamed_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunk = b"x" * (1 << 16)
    chunks = [chunk] * ((_MAX_TORRENT_PAYLOAD_BYTES // len(chunk)) + 2)

    monkeypatch.setattr(
        fetch.requests,
        "get",
        lambda *_a, **_k: FakeResponse(chunks=chunks),
    )

    with pytest.raises(ValueError, match="streamed body exceeds"):
        _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5)


def test_guarded_fetch_accepts_boundary_size_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b"x" * _MAX_TORRENT_PAYLOAD_BYTES
    response = FakeResponse(chunks=[payload])

    monkeypatch.setattr(fetch.requests, "get", lambda *_a, **_k: response)

    assert _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5) == payload
    assert response.closed is True


def test_guarded_fetch_closes_response_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = FakeResponse(status_code=500)

    monkeypatch.setattr(fetch.requests, "get", lambda *_a, **_k: response)

    with pytest.raises(requests.HTTPError):
        _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5)
    assert response.closed is True


def test_inspect_torrent_returns_none_when_fetch_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        inspection,
        "_guarded_fetch_torrent",
        MagicMock(side_effect=ValueError("blocked")),
    )

    result = inspect_torrent(
        _indexer("Safe.Title", f"http://example.com/a.torrent?passkey={_PASSKEY}")
    )
    assert result == TorrentInspection(info_hash=None, files=None)


_HASH = "0123456789abcdef0123456789abcdef01234567"
_MAGNET = f"magnet:?xt=urn:btih:{_HASH}"
_PROWLARR_FILE = "http://prowlarr:9696/1/download?apikey=key&link=abc"


@pytest.mark.parametrize("ip", ["100.64.0.1", "100.127.255.254"])
def test_guarded_fetch_rejects_carrier_grade_nat(
    monkeypatch: pytest.MonkeyPatch, ip: str
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _addrinfo_for_ips(ip))
    with pytest.raises(ValueError, match="Blocked resolved address"):
        _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5)


def test_guarded_fetch_accepts_a_public_address_behind_nat64(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _addrinfo_for_ips("64:ff9b::8.8.8.8"))
    monkeypatch.setattr(
        fetch.requests, "get", lambda *_a, **_k: FakeResponse(chunks=[b"file"])
    )
    assert _guarded_fetch_torrent("http://example.com/a.torrent", timeout=5) == b"file"


@pytest.fixture
def private_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _addrinfo_for_ips("172.18.0.5"))
    monkeypatch.setattr(
        fetch.requests, "get", lambda *_a, **_k: FakeResponse(chunks=[b"file"])
    )


@pytest.mark.usefixtures("private_dns")
def test_private_prowlarr_address_serves_its_own_files(
    indexers: IndexerConfig,
) -> None:
    indexers.prowlarr = ProwlarrConfig(enabled=True, url="http://prowlarr:9696")
    assert _guarded_fetch_torrent(_PROWLARR_FILE, timeout=5) == b"file"


@pytest.mark.usefixtures("private_dns")
@pytest.mark.parametrize(
    ("changes", "url"),
    [
        ({"allow_private_network": False}, _PROWLARR_FILE),
        ({"enabled": False}, _PROWLARR_FILE),
        ({}, "http://prowlarr:5432/a.torrent"),
        ({}, "http://prowlarr/a.torrent"),
        ({}, "http://database:9696/a.torrent"),
    ],
)
def test_prowlarr_switch_covers_only_its_own_address(
    indexers: IndexerConfig, changes: dict[str, bool], url: str
) -> None:
    indexers.prowlarr = ProwlarrConfig(
        **{"enabled": True, "url": "http://prowlarr:9696", **changes}
    )
    with pytest.raises(ValueError, match="Blocked resolved address"):
        _guarded_fetch_torrent(url, timeout=5)


def test_private_prowlarr_address_never_permits_metadata_addresses(
    monkeypatch: pytest.MonkeyPatch, indexers: IndexerConfig
) -> None:
    indexers.prowlarr = ProwlarrConfig(enabled=True, url="http://prowlarr:9696")
    monkeypatch.setattr(socket, "getaddrinfo", _addrinfo_for_ips("169.254.169.254"))
    with pytest.raises(ValueError, match="Blocked resolved address"):
        _guarded_fetch_torrent(_PROWLARR_FILE, timeout=5)


@pytest.mark.usefixtures("private_dns")
def test_native_switch_permits_private_tracker_files(indexers: IndexerConfig) -> None:
    indexers.native.allow_private_network = True
    assert _guarded_fetch_torrent("http://tracker.lan/a", timeout=5) == b"file"


def test_load_torrent_accepts_a_redirect_to_a_magnet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        fetch.requests,
        "get",
        lambda *_a, **_k: FakeResponse(status_code=302, headers={"Location": _MAGNET}),
    )
    source = load_torrent(_indexer("Safe.Title", "http://example.com/a.torrent"))
    assert source == (_HASH, None, _MAGNET)


def test_load_torrent_returns_the_checked_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        fetch.requests,
        "get",
        lambda *_a, **_k: FakeResponse(chunks=[SINGLE_TORRENT_BYTES]),
    )
    source = load_torrent(_indexer("Safe.Title", "http://example.com/a.torrent"))
    assert source.content == SINGLE_TORRENT_BYTES
    assert source.magnet is None
    assert source.info_hash == SINGLE_EXPECTED_HASH


def test_load_torrent_rejects_a_file_that_is_no_torrent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        fetch.requests, "get", lambda *_a, **_k: FakeResponse(chunks=[b"<html>"])
    )
    with pytest.raises(RuntimeError, match="Failed to decode torrent file"):
        load_torrent(_indexer("Safe.Title", "http://example.com/a.torrent"))


@pytest.mark.parametrize(
    ("client_type", "api_client", "add_method", "file_argument"),
    [
        (
            QbittorrentDownloadClient,
            "qbittorrent.qbittorrentapi.Client",
            "torrents_add",
            "torrent_files",
        ),
        (
            TransmissionDownloadClient,
            "transmission.transmission_rpc.Client",
            "add_torrent",
            "torrent",
        ),
    ],
)
def test_client_gets_the_checked_file_and_never_the_url(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    client_type: type[QbittorrentDownloadClient | TransmissionDownloadClient],
    api_client: str,
    add_method: str,
    file_argument: str,
) -> None:
    api = MagicMock()
    api.torrents_add.return_value = "Ok."
    api.torrents_info.return_value = []
    api.get_torrent.side_effect = KeyError
    backends = "miramedia.torrents.backends"
    monkeypatch.setattr(f"{backends}.{api_client}", lambda **_k: api)
    monkeypatch.setattr(
        f"{client_type.__module__}.MiraMediaConfig",
        lambda: SimpleNamespace(
            torrents=TorrentConfig(),
            misc=SimpleNamespace(effective_completed_path=tmp_path),
        ),
    )
    monkeypatch.setattr(
        fetch.requests,
        "get",
        lambda *_a, **_k: FakeResponse(chunks=[SINGLE_TORRENT_BYTES]),
    )
    url = f"http://example.com/a.torrent?passkey={_PASSKEY}"
    client = client_type()

    client.download_torrent(_indexer("Safe.Title", url))

    add_call = getattr(api, add_method).call_args
    assert add_call.kwargs[file_argument] == SINGLE_TORRENT_BYTES
    assert _PASSKEY not in str(add_call)


def test_a_slow_answer_does_not_hold_the_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def send(
        self: HTTPAdapter, request: requests.PreparedRequest, **_: object
    ) -> requests.Response:
        raw = HTTPResponse(io.BytesIO(b"d4:info"), status=200, preload_content=False)
        return self.build_response(request, raw)

    monkeypatch.setattr(HTTPAdapter, "send", send)
    monkeypatch.setattr(fetch, "_MAX_TORRENT_PAYLOAD_SECONDS", -1.0)
    with pytest.raises(ValueError, match="too long"):
        _guarded_fetch_torrent("https://example.com/a.torrent", timeout=5)
