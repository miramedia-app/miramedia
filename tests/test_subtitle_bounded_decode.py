"""Bounded subtitle download decoding tests."""

from __future__ import annotations

import gzip
import io
import socket
import ssl
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import requests
import urllib3.util.connection
from babelfish import Language
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from curl_cffi import CurlOpt, ffi, lib
from curl_cffi import requests as curl_requests
from curl_cffi.requests import Headers
from requests.adapters import HTTPAdapter
from subliminal.video import Movie
from urllib3 import HTTPResponse

from miramedia.cloudflare import CloudflareSession
from miramedia.subtitles import bounded_decode
from miramedia.subtitles.bounded_decode import (
    MAX_SUBTITLE_MEMBER_BYTES,
    MAX_SUBTITLE_RESPONSE_BYTES,
    MAX_SUBTITLE_ZIP_ENTRIES,
    BoundedSubtitleContent,
    ProviderRequestRefusedError,
    ProviderSession,
    _zip_member_unsafe,
    bounded_get,
    decode_bounded_subtitle_content,
)
from miramedia.subtitles.providers.subdl import SubDLProvider, SubDLSubtitle
from miramedia.subtitles.providers.subsource import SubsourceProvider, SubsourceSubtitle
from miramedia.subtitles.providers.yifysubtitles import (
    YifySubtitle,
    YifySubtitlesProvider,
)

_RAW_SRT = b"1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\n\r\n"


# subliminal normalizes line endings before it stores the content.
_FIXED_SRT = _RAW_SRT.replace(b"\r\n", b"\n")


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, payload in entries.items():
            zf.writestr(name, payload)
    return buffer.getvalue()


def _zip_with_info(info: zipfile.ZipInfo, payload: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr(info, payload)
    return buffer.getvalue()


class TestDecodeBoundedSubtitleContent:
    def test_raw_text_within_limit(self) -> None:
        result = decode_bounded_subtitle_content(_RAW_SRT)

        assert result == BoundedSubtitleContent(content=_RAW_SRT, kind="raw")

    def test_normal_zip_selects_first_subtitle_member(self) -> None:
        archive = _zip_bytes(
            {
                "readme.txt": b"ignore",
                "movie.eng.srt": _RAW_SRT,
            }
        )

        result = decode_bounded_subtitle_content(archive)

        assert result.content == _RAW_SRT
        assert result.kind == "zip"

    def test_oversized_response_rejected(self) -> None:
        result = decode_bounded_subtitle_content(
            b"x" * (MAX_SUBTITLE_RESPONSE_BYTES + 1)
        )

        assert result == BoundedSubtitleContent()

    def test_excessive_zip_entries_rejected(self) -> None:
        entries = {f"file{i}.txt": b"x" for i in range(MAX_SUBTITLE_ZIP_ENTRIES + 1)}
        entries["movie.srt"] = _RAW_SRT

        result = decode_bounded_subtitle_content(_zip_bytes(entries))

        assert result == BoundedSubtitleContent(kind="zip", zip_failure="unsafe")

    def test_oversized_member_metadata_rejected(self) -> None:
        archive = _zip_bytes({"movie.srt": _RAW_SRT})

        with patch(
            "miramedia.subtitles.bounded_decode.MAX_SUBTITLE_MEMBER_BYTES",
            len(_RAW_SRT) - 1,
        ):
            result = decode_bounded_subtitle_content(archive)

        assert result == BoundedSubtitleContent(kind="zip", zip_failure="unsafe")

    def test_excessive_compression_ratio_rejected(self) -> None:
        info = zipfile.ZipInfo("movie.srt")
        info.file_size = 200
        info.compress_size = 1

        assert _zip_member_unsafe(info) is True

    def test_corrupt_zip_rejected(self) -> None:
        result = decode_bounded_subtitle_content(b"PK\x03\x04not-a-real-zip")

        assert result == BoundedSubtitleContent(kind="zip", zip_failure="bad")

    def test_zip_without_subtitle_member_rejected(self) -> None:
        archive = _zip_bytes({"readme.txt": b"notes"})

        result = decode_bounded_subtitle_content(archive)

        assert result == BoundedSubtitleContent(kind="zip", zip_failure="no_member")

    def test_metadata_lie_capped_at_runtime(self) -> None:
        info = zipfile.ZipInfo("movie.srt")
        info.compress_type = zipfile.ZIP_STORED
        info.file_size = 1
        archive = _zip_with_info(info, b"B" * (MAX_SUBTITLE_MEMBER_BYTES + 1))

        with patch(
            "miramedia.subtitles.bounded_decode.MAX_SUBTITLE_MEMBER_BYTES",
            32,
        ):
            result = decode_bounded_subtitle_content(archive)

        assert result == BoundedSubtitleContent(kind="zip", zip_failure="unsafe")

    @pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
    def test_member_without_bounded_decompression_rejected(self, method: int) -> None:
        # Not every Python 3.13 release bounds one read of these methods.
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", method) as zf:
            zf.writestr("movie.srt", _RAW_SRT)

        result = decode_bounded_subtitle_content(buffer.getvalue())

        assert result == BoundedSubtitleContent(kind="zip", zip_failure="unsafe")

    def test_encrypted_zip_member_rejected(self) -> None:
        info = zipfile.ZipInfo("movie.srt")
        info.flag_bits = 0x1

        assert _zip_member_unsafe(info) is True

    def test_directory_subtitle_name_skipped(self) -> None:
        archive = _zip_bytes({"subs.srt/": b"", "movie.srt": _RAW_SRT})

        result = decode_bounded_subtitle_content(archive)

        assert result.content == _RAW_SRT
        assert result.kind == "zip"


class _CountedBody(io.RawIOBase):
    """Serve ``size`` bytes and count how many the client really read."""

    def __init__(self, size: int) -> None:
        self.remaining = size
        self.bytes_read = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        count = min(len(buffer), self.remaining)
        buffer[:count] = b"x" * count
        self.remaining -= count
        self.bytes_read += count
        return count


_HUGE = 20 * MAX_SUBTITLE_RESPONSE_BYTES
# Room for transport buffers above the limit, far below ``_HUGE``.
_READ_CEILING = MAX_SUBTITLE_RESPONSE_BYTES + 1024 * 1024


@dataclass
class _Reply:
    body: bytes | io.RawIOBase = b""
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)


class _FakeNetwork(HTTPAdapter):
    """Answer at the transport level, so the real ``requests`` client logic runs."""

    def __init__(self, replies: dict[str, _Reply]) -> None:
        super().__init__()
        self.replies = replies
        self.requested: list[str] = []

    def send(self, request: Any, *_args: Any, **_kwargs: Any) -> requests.Response:
        self.requested.append(request.url)
        reply = self.replies[request.url]
        body = io.BytesIO(reply.body) if isinstance(reply.body, bytes) else reply.body
        raw = HTTPResponse(
            body=body,
            status=reply.status,
            headers=reply.headers,
            preload_content=False,
        )
        return self.build_response(request, raw)


class _AnyUrlReplies(dict[str, _Reply]):
    """Serve a subtitle at every other URL, so only a refusal gives no content."""

    def __missing__(self, _url: str) -> _Reply:
        return _Reply(_RAW_SRT)


_YIFY_PAGE = "https://yifysubtitles.ch/subtitles/test"
_YIFY_FILE = "https://yifysubtitles.ch/subtitle/test.zip"
_SUBDL_FILE = "https://dl.subdl.com/subtitle/abc.zip"
_SUBSOURCE_FILE = "https://api.subsource.net/api/v1/subtitles/42/download"


def _yify_page(href: str) -> _Reply:
    return _Reply(f'<a class="download-subtitle" href="{href}">dl</a>'.encode())


def _download_yify(
    replies: dict[str, _Reply], page_link: str = _YIFY_PAGE
) -> tuple[bytes | None, list[str]]:
    network = _FakeNetwork(replies)
    provider = YifySubtitlesProvider()
    provider.initialize()
    provider.session.mount("https://", network)
    provider.session.mount("http://", network)
    subtitle = YifySubtitle(
        Language("eng"), page_link, page_link=page_link, release="Test", rating=8
    )
    provider.download_subtitle(subtitle)
    provider.terminate()
    return subtitle.content, network.requested


def _download_subdl(
    replies: dict[str, _Reply], download_link: str = "/subtitle/abc.zip"
) -> tuple[bytes | None, list[str]]:
    network = _FakeNetwork(replies)
    provider = SubDLProvider(api_key="test-key")
    provider.initialize()
    provider.session.mount("https://", network)
    provider.session.mount("http://", network)
    subtitle = SubDLSubtitle(
        Language("eng"),
        "movie.srt",
        page_link="https://subdl.com/subtitle/1",
        download_link=download_link,
        release_names=["Test.Release"],
    )
    provider.download_subtitle(subtitle)
    provider.terminate()
    return subtitle.content, network.requested


class _CurlResponse:
    """The part of ``curl_cffi`` responses that a client can use."""

    def __init__(self, reply: _Reply, *, stream: bool) -> None:
        self.status_code = reply.status
        self.headers = Headers(reply.headers)
        self.is_redirect = "location" in self.headers and 300 <= reply.status < 400
        body = reply.body
        self._body = io.BytesIO(body) if isinstance(body, bytes) else body
        self.content = b"" if stream else self._body.read()

    def iter_content(self) -> Iterator[bytes]:
        while chunk := self._body.read(16 * 1024):
            yield chunk

    def close(self) -> None:
        pass


def _download_subsource(
    replies: dict[str, _Reply], monkeypatch: pytest.MonkeyPatch
) -> tuple[bytes | None, list[str]]:
    requested: list[str] = []

    def request(_self: object, _method: str, url: str, **kwargs: Any) -> _CurlResponse:
        while True:
            requested.append(url)
            response = _CurlResponse(replies[url], stream=kwargs.get("stream", False))
            if not (response.is_redirect and kwargs.get("allow_redirects", True)):
                return response
            url = response.headers["location"] or ""

    monkeypatch.setattr(curl_requests.Session, "request", request)
    provider = SubsourceProvider(api_key="test-key")
    provider.initialize()
    subtitle = SubsourceSubtitle(
        Language("eng"),
        subtitle_id=42,
        release_info=["Test.Release"],
        page_link="https://subsource.net/subtitle/42",
    )
    provider.download_subtitle(subtitle)
    provider.terminate()
    return subtitle.content, requested


class TestProviderDownloads:
    def test_subdl_download_decodes_zip(self) -> None:
        content, _ = _download_subdl(
            {_SUBDL_FILE: _Reply(_zip_bytes({"movie.srt": _RAW_SRT}))}
        )
        assert content == _FIXED_SRT

    def test_yify_download_follows_page_link(self) -> None:
        content, requested = _download_yify(
            {_YIFY_PAGE: _yify_page("/subtitle/test.zip"), _YIFY_FILE: _Reply(_RAW_SRT)}
        )
        assert content == _FIXED_SRT
        assert requested == [_YIFY_PAGE, _YIFY_FILE]

    def test_subsource_download_decodes_raw_text(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        content, _ = _download_subsource(
            {_SUBSOURCE_FILE: _Reply(_RAW_SRT)}, monkeypatch
        )
        assert content == _FIXED_SRT

    def test_subsource_download_logs_corrupt_zip(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("WARNING"):
            content, _ = _download_subsource(
                {_SUBSOURCE_FILE: _Reply(b"PK\x03\x04not-a-real-zip")}, monkeypatch
            )
        assert content is None
        assert "corrupted zip" in caplog.text

    def test_redirect_inside_provider_domain_is_followed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subdl_cdn = "https://cdn.subdl.com/abc.zip"
        content, _ = _download_subdl(
            {
                _SUBDL_FILE: _Reply(status=302, headers={"Location": subdl_cdn}),
                subdl_cdn: _Reply(_RAW_SRT),
            }
        )
        assert content == _FIXED_SRT

        subsource_cdn = "https://cdn.subsource.net/42.zip"
        content, _ = _download_subsource(
            {
                _SUBSOURCE_FILE: _Reply(
                    status=302, headers={"Location": subsource_cdn}
                ),
                subsource_cdn: _Reply(_RAW_SRT),
            },
            monkeypatch,
        )
        assert content == _FIXED_SRT


class TestProviderReadLimit:
    def test_subdl_stops_reading_at_limit(self) -> None:
        body = _CountedBody(_HUGE)
        content, _ = _download_subdl({_SUBDL_FILE: _Reply(body)})
        assert content is None
        assert body.bytes_read <= _READ_CEILING

    def test_yify_stops_reading_page_and_file_at_limit(self) -> None:
        page = _CountedBody(_HUGE)
        content, _ = _download_yify({_YIFY_PAGE: _Reply(page)})
        assert content is None
        assert page.bytes_read <= _READ_CEILING

        file = _CountedBody(_HUGE)
        content, _ = _download_yify(
            {_YIFY_PAGE: _yify_page("/subtitle/test.zip"), _YIFY_FILE: _Reply(file)}
        )
        assert content is None
        assert file.bytes_read <= _READ_CEILING

    def test_subsource_stops_reading_at_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        body = _CountedBody(_HUGE)
        content, _ = _download_subsource({_SUBSOURCE_FILE: _Reply(body)}, monkeypatch)
        assert content is None
        assert body.bytes_read <= _READ_CEILING

    def test_redirect_body_is_not_loaded(self) -> None:
        # ``requests`` reads this body even with ``allow_redirects=False``.
        body = _CountedBody(_HUGE)
        target = "https://dl.subdl.com/other.zip"
        content, _ = _download_subdl(
            {
                _SUBDL_FILE: _Reply(body, status=302, headers={"Location": target}),
                target: _Reply(_RAW_SRT),
            }
        )
        assert content == _FIXED_SRT
        assert body.bytes_read <= _READ_CEILING

    def test_limit_counts_bytes_after_content_encoding(self) -> None:
        bomb = gzip.compress(b"\n" * (MAX_SUBTITLE_RESPONSE_BYTES + 1))
        content, _ = _download_subdl(
            {_SUBDL_FILE: _Reply(bomb, headers={"Content-Encoding": "gzip"})}
        )
        assert content is None

    def test_search_answer_stops_reading_at_limit(self) -> None:
        body = _CountedBody(_HUGE)
        provider = YifySubtitlesProvider()
        provider.initialize()
        provider.session.mount(
            "https://",
            _FakeNetwork({"https://yifysubtitles.ch/movie-imdb/tt1": _Reply(body)}),
        )
        assert provider.query({Language("eng")}, "tt1") == []
        assert body.bytes_read <= _READ_CEILING


_FOREIGN_URLS = [
    "http://127.0.0.1/admin",
    "https://127.0.0.1/admin",
    "https://example.com/x.zip",
    "//127.0.0.1/x.zip",
    "https://user@{host}/x.zip",
    "https://{host}@127.0.0.1/x.zip",
    "https://127.0.0.1\\.{host}/x.zip",
    "https://{host}.example.com/x.zip",
    "https://evil{domain}/x.zip",
    "https://{host}:8443/x.zip",
    "http://{host}/x.zip",
    "file:///etc/passwd",
    "https://[::1/x.zip",
]


class TestProviderHostPolicy:
    @pytest.mark.parametrize("url", _FOREIGN_URLS)
    def test_yify_refuses_foreign_download_link(self, url: str) -> None:
        link = url.format(host="yifysubtitles.ch", domain="yifysubtitles.ch")
        replies = _AnyUrlReplies({_YIFY_PAGE: _yify_page(link)})
        content, requested = _download_yify(replies)
        assert content is None
        assert requested == [_YIFY_PAGE]

    @pytest.mark.parametrize("url", _FOREIGN_URLS)
    def test_yify_refuses_foreign_page_link(self, url: str) -> None:
        link = url.format(host="yifysubtitles.ch", domain="yifysubtitles.ch")
        _, requested = _download_yify(_AnyUrlReplies(), page_link=link)
        assert requested == []

    @pytest.mark.parametrize("url", _FOREIGN_URLS)
    def test_subdl_refuses_foreign_redirect(self, url: str) -> None:
        location = url.format(host="dl.subdl.com", domain="subdl.com")
        replies = _AnyUrlReplies(
            {_SUBDL_FILE: _Reply(status=302, headers={"Location": location})}
        )
        content, requested = _download_subdl(replies)
        assert content is None
        assert requested == [_SUBDL_FILE]

    @pytest.mark.parametrize("link", ["@127.0.0.1/x.zip", ".example.com/x.zip"])
    def test_subdl_refuses_link_that_changes_the_host(self, link: str) -> None:
        content, requested = _download_subdl(_AnyUrlReplies(), download_link=link)
        assert content is None
        assert requested == []

    @pytest.mark.parametrize("url", _FOREIGN_URLS)
    def test_subsource_refuses_foreign_redirect(
        self, url: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        location = url.format(host="api.subsource.net", domain="subsource.net")
        replies = _AnyUrlReplies(
            {_SUBSOURCE_FILE: _Reply(status=302, headers={"Location": location})}
        )
        content, requested = _download_subsource(replies, monkeypatch)
        assert content is None
        assert requested == [_SUBSOURCE_FILE]

    def test_redirect_loop_ends(self) -> None:
        content, requested = _download_subdl(
            {_SUBDL_FILE: _Reply(status=302, headers={"Location": _SUBDL_FILE})}
        )
        assert content is None
        assert len(requested) <= 10


_LIMIT = 0.5
# Far under the time that every slow answer below needs without a total limit.
_LATEST_END = 2.0
_SLOW_ANSWER_SECONDS = 5.0


def _write_certificate(path: Path) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "subtitle test")])
    hosts = ("yifysubtitles.ch", "*.subdl.com", "*.subsource.net")
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host) for host in hosts]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )


class _SlowServer:
    """A TLS server on a real socket that answers by path prefix."""

    def __init__(self, certificate: Path) -> None:
        self.certificate = str(certificate)
        self.answers: dict[str, Callable[[ssl.SSLSocket], None]] = {}
        self.open_connections = 0
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.load_cert_chain(certificate)
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        self._stopped = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._stopped.set()
        self._listener.close()

    def _accept(self) -> None:
        while True:
            try:
                raw, _ = self._listener.accept()
            except OSError:
                return
            self.open_connections += 1
            threading.Thread(target=self._serve, args=(raw,), daemon=True).start()

    def _serve(self, raw: socket.socket) -> None:
        try:
            with self._context.wrap_socket(raw, server_side=True) as connection:
                while request := self._read_request(connection):
                    path = request.split(b" ")[1].decode()
                    prefix = max(
                        (p for p in self.answers if path.startswith(p)), key=len
                    )
                    self.answers[prefix](connection)
        except OSError:
            pass
        finally:
            self.open_connections -= 1

    @staticmethod
    def _read_request(connection: ssl.SSLSocket) -> bytes:
        request = b""
        while b"\r\n\r\n" not in request:
            chunk = connection.recv(4096)
            if not chunk:
                return b""
            request += chunk
        return request

    def _drip(self, connection: ssl.SSLSocket) -> None:
        end = time.monotonic() + _SLOW_ANSWER_SECONDS
        while time.monotonic() < end and not self._stopped.wait(0.05):
            connection.sendall(b"a")
        connection.close()

    def slow_headers(self, connection: ssl.SSLSocket) -> None:
        connection.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
        self._drip(connection)

    def slow_body(self, connection: ssl.SSLSocket) -> None:
        # Without a length, a cut connection looks like a normal end of the body.
        connection.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n")
        self._drip(connection)

    def slow_redirect(self, connection: ssl.SSLSocket) -> None:
        # Each hop is fast enough. Only the sum of the hops is too slow.
        self._stopped.wait(_LIMIT * 0.8)
        connection.sendall(
            b"HTTP/1.1 302 Found\r\nLocation: /next\r\nContent-Length: 0\r\n\r\n"
        )

    @staticmethod
    def answer(body: bytes) -> Callable[[ssl.SSLSocket], None]:
        head = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n"
        return lambda connection: connection.sendall(head.encode() + body)

    def attach(self, session: ProviderSession | CloudflareSession) -> None:
        """Trust the certificate, and send every host of the session here."""
        session.verify = self.certificate
        if isinstance(session, CloudflareSession):
            target = f"::127.0.0.1:{self.port}".encode()
            session.curl_options = {
                CurlOpt.CONNECT_TO: lib.curl_slist_append(ffi.NULL, target)
            }


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_SlowServer]:
    certificate = tmp_path / "server.pem"
    _write_certificate(certificate)
    slow_server = _SlowServer(certificate)
    connect = urllib3.util.connection.create_connection

    def connect_to_server(_address: object, *args: Any, **kwargs: Any) -> socket.socket:
        return connect(("127.0.0.1", slow_server.port), *args, **kwargs)

    monkeypatch.setattr(urllib3.util.connection, "create_connection", connect_to_server)
    yield slow_server
    slow_server.close()


def _search_yify(provider: Any) -> object:
    return provider.query({Language("eng")}, "tt1")


def _search_subdl(provider: Any) -> object:
    movie = Movie("Test.mkv", title="Test", year=2020)
    return provider.query({Language("eng")}, movie)


def _search_subsource(provider: Any) -> object:
    movie = Movie("Test.mkv", title="Test", year=2020)
    return provider.query(movie, {Language("eng")})


def _fetch_yify(provider: Any) -> object:
    subtitle = YifySubtitle(
        Language("eng"), _YIFY_PAGE, page_link=_YIFY_PAGE, release="Test", rating=8
    )
    provider.download_subtitle(subtitle)
    return subtitle.content


def _fetch_subdl(provider: Any) -> object:
    subtitle = SubDLSubtitle(
        Language("eng"),
        "movie.srt",
        page_link="https://subdl.com/subtitle/1",
        download_link="/subtitle/abc.zip",
        release_names=["Test"],
    )
    provider.download_subtitle(subtitle)
    return subtitle.content


def _fetch_subsource(provider: Any) -> object:
    subtitle = SubsourceSubtitle(
        Language("eng"), subtitle_id=42, release_info=["Test"], page_link=""
    )
    provider.download_subtitle(subtitle)
    return subtitle.content


def _wait_until(condition: Callable[[], bool]) -> bool:
    end = time.monotonic() + 3
    while not condition() and time.monotonic() < end:
        time.sleep(0.02)
    return condition()


class TestProviderTotalTimeLimit:
    @pytest.fixture(autouse=True)
    def _short_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(bounded_decode, "_MAX_PROVIDER_GET_SECONDS", _LIMIT)

    @pytest.mark.parametrize("slow_part", ["headers", "body", "redirect"])
    @pytest.mark.parametrize(
        ("session_class", "url", "domain"),
        [
            (ProviderSession, _SUBDL_FILE, "subdl.com"),
            (CloudflareSession, _SUBSOURCE_FILE, "subsource.net"),
        ],
    )
    def test_slow_server_is_cut_at_the_limit(
        self,
        server: _SlowServer,
        slow_part: str,
        session_class: type[ProviderSession | CloudflareSession],
        url: str,
        domain: str,
    ) -> None:
        server.answers = {"/": getattr(server, f"slow_{slow_part}")}
        with session_class() as session:
            server.attach(session)
            start = time.monotonic()
            with pytest.raises(
                (ProviderRequestRefusedError, OSError, curl_requests.RequestsError)
            ):
                # The read timeout alone never ends these answers.
                bounded_get(session, url, domain=domain, timeout=1)
            elapsed = time.monotonic() - start
        assert _LIMIT * 0.9 <= elapsed < _LATEST_END

    @pytest.mark.parametrize(
        ("provider", "call", "slow_path"),
        [
            (YifySubtitlesProvider(), _search_yify, "/movie-imdb/"),
            (YifySubtitlesProvider(), _fetch_yify, "/subtitles/"),
            (YifySubtitlesProvider(), _fetch_yify, "/subtitle/"),
            (SubDLProvider("key"), _search_subdl, "/api/"),
            (SubDLProvider("key"), _fetch_subdl, "/subtitle/"),
            (SubsourceProvider("key"), _search_subsource, "/api/"),
            (SubsourceProvider("key"), _fetch_subsource, "/api/"),
        ],
        ids=[
            "yify-search",
            "yify-page",
            "yify-file",
            "subdl-search",
            "subdl-file",
            "subsource-search",
            "subsource-file",
        ],
    )
    def test_every_provider_request_has_the_limit(
        self,
        server: _SlowServer,
        provider: Any,
        call: Callable[[Any], object],
        slow_path: str,
    ) -> None:
        page = b'<a class="download-subtitle" href="/subtitle/test.zip">dl</a>'
        server.answers = {
            "/subtitles/": server.answer(page),
            slow_path: server.slow_body,
        }
        provider.initialize()
        server.attach(provider.session)
        start = time.monotonic()
        assert not call(provider)
        elapsed = time.monotonic() - start
        provider.terminate()
        assert _LIMIT * 0.9 <= elapsed < _LATEST_END

    @pytest.mark.parametrize("slow", [False, True], ids=["normal", "cut"])
    def test_no_timer_or_socket_stays(self, server: _SlowServer, slow: bool) -> None:
        server.answers = {"/": server.slow_body if slow else server.answer(_RAW_SRT)}
        provider = SubDLProvider("key")
        provider.initialize()
        server.attach(provider.session)
        content = _fetch_subdl(provider)
        assert content == (None if slow else _FIXED_SRT)
        assert not [t for t in threading.enumerate() if isinstance(t, threading.Timer)]
        assert server.open_connections <= 1
        provider.terminate()
        assert _wait_until(lambda: server.open_connections == 0)

    def test_session_works_after_a_cut_and_past_an_old_limit(
        self, server: _SlowServer
    ) -> None:
        server.answers = {
            "/slow": server.slow_body,
            "/subtitle/": server.answer(_RAW_SRT),
        }
        with ProviderSession() as session:
            server.attach(session)
            for _ in range(2):
                answer = bounded_get(
                    session, _SUBDL_FILE, domain="subdl.com", timeout=1
                )
                assert answer.content == _RAW_SRT
                time.sleep(_LIMIT * 1.2)
            with pytest.raises((ProviderRequestRefusedError, OSError)):
                bounded_get(
                    session, "https://dl.subdl.com/slow", domain="subdl.com", timeout=1
                )
            answer = bounded_get(session, _SUBDL_FILE, domain="subdl.com", timeout=1)
            assert answer.content == _RAW_SRT
