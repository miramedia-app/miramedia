"""Tests for the poster download: destination, limits, deadline, and file safety.

The tests replace only DNS and the TCP connect. Requests go over a real socket
pair, or over loopback for TLS, so they see the address that is dialed and the
bytes that are sent.
"""

import io
import os
import socket
import ssl
import threading
import time
from collections.abc import Callable, Generator, Iterable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
import urllib3.util.connection
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from PIL import Image

import miramedia.metadata.utils as utils
from miramedia.metadata.utils import (
    _MAX_POSTER_DOWNLOAD_BYTES,
    _MAX_POSTER_REDIRECTS,
    download_poster_image,
)

POSTER_UUID = UUID("11111111-1111-4111-8111-111111111111")
POSTER_FILES = {f"{POSTER_UUID}{suffix}" for suffix in (".jpg", ".avif", ".webp")}
_PUBLIC_IPV4 = "93.184.216.34"
_OTHER_PUBLIC_IPV4 = "93.184.216.35"

Reply = bytes | Iterable[bytes]


def _loopback_pair() -> tuple[socket.socket, socket.socket]:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        client = socket.socket()
        client.connect(listener.getsockname())
        return client, listener.accept()[0]


class FakeNetwork:
    """DNS table plus one HTTP server that answers for every address."""

    def __init__(self) -> None:
        self.dns: dict[str, Callable[[], list[str]]] = {
            "example.com": lambda: [_PUBLIC_IPV4]
        }
        self.pages: dict[str, Callable[[], Reply]] = {}
        self.unreachable: set[str] = set()
        self.dialed: list[str] = []
        self.requested: list[str] = []
        self.tls: ssl.SSLContext | None = None
        self._threads: list[threading.Thread] = []

    def getaddrinfo(self, host: str, port: object, *_args: object, **_kw: object):
        if host in self.dns:
            ips = self.dns[host]()
        elif host.replace(".", "").isdigit() or ":" in host:
            ips = [host]
        else:
            raise socket.gaierror("unknown host in test")  # noqa: TRY003, EM101
        return [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (ip, port or 0, 0, 0))
            if ":" in ip
            else (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))
            for ip in ips
        ]

    def connect(
        self, address: tuple[str, int], timeout: float | None = None, **_kw: object
    ) -> socket.socket:
        host, port = address
        ip = str(self.getaddrinfo(host, port)[0][4][0])
        self.dialed.append(ip)
        if ip in self.unreachable:
            raise OSError("network is unreachable")  # noqa: TRY003, EM101
        client, server = _loopback_pair() if self.tls else socket.socketpair()
        client.settimeout(timeout)
        thread = threading.Thread(target=self._serve, args=(server,), daemon=True)
        thread.start()
        self._threads.append(thread)
        return client

    def _serve(self, server: socket.socket) -> None:
        with suppress(OSError), server:
            if self.tls:
                with self.tls.wrap_socket(server, server_side=True) as secure:
                    self._answer(secure, "https")
            else:
                self._answer(server, "http")

    def _answer(self, server: socket.socket, scheme: str) -> None:
        head = b""
        while b"\r\n\r\n" not in head:
            data = server.recv(65536)
            if not data:
                return
            head += data
        lines = head.decode().split("\r\n")
        host = next(v[6:] for v in lines if v.lower().startswith("host: "))
        url = f"{scheme}://{host}{lines[0].split(' ')[1]}"
        self.requested.append(url)
        reply = self.pages[url]()
        for part in [reply] if isinstance(reply, bytes) else reply:
            server.sendall(part)
        server.shutdown(socket.SHUT_WR)
        while server.recv(65536):
            pass

    def assert_connections_closed(self) -> None:
        for thread in self._threads:
            thread.join(timeout=10)
            assert not thread.is_alive(), "the download left a connection open"


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Generator[FakeNetwork]:
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    fake = FakeNetwork()
    monkeypatch.setattr(socket, "getaddrinfo", fake.getaddrinfo)
    monkeypatch.setattr(urllib3.util.connection, "create_connection", fake.connect)
    yield fake
    fake.assert_connections_closed()


def _image_bytes(color: str = "red", size: int = 10) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (size, size), color=color).save(buf, format="JPEG")
    return buf.getvalue()


def _http(body: bytes = b"", status: str = "200 OK", **headers: str) -> bytes:
    head = "".join(f"{k.replace('_', '-')}: {v}\r\n" for k, v in headers.items())
    return f"HTTP/1.1 {status}\r\n{head}\r\n".encode() + body


def _redirect(location: str) -> bytes:
    return _http(status="302 Found", Location=location, Content_Length="0")


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_download_writes_all_formats(tmp_path: Path, network: FakeNetwork) -> None:
    body = _image_bytes()
    network.pages["http://example.com/poster.jpg"] = lambda: _http(body)

    assert download_poster_image(tmp_path, "http://example.com/poster.jpg", POSTER_UUID)

    files = _snapshot(tmp_path)
    assert files.keys() == POSTER_FILES
    assert files[f"{POSTER_UUID}.jpg"] == body
    for name in POSTER_FILES:
        with Image.open(tmp_path / name) as image:
            assert image.size == (10, 10)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/p.jpg",
        "",
        "https://",
        "http://unknown/p.jpg",
        f"http://{'a' * 70}.com/p.jpg",
        "http://127.0.0.1/p.jpg",
        "http://[::1]/p.jpg",
    ],
)
def test_unusable_url_opens_no_connection(
    tmp_path: Path, network: FakeNetwork, url: str
) -> None:
    assert download_poster_image(tmp_path, url, POSTER_UUID) is False
    assert network.dialed == []
    assert _snapshot(tmp_path) == {}


@pytest.mark.parametrize(
    "ips",
    [
        ("127.0.0.1",),
        ("10.0.0.5",),
        ("169.254.169.254",),
        ("100.64.0.1",),
        ("::1",),
        ("fd00::1",),
        ("fec0::1",),
        ("224.0.0.1",),
        ("ff0e::1",),
        ("::ffff:10.0.0.5",),
        ("64:ff9b::a00:5",),
        ("64:ff9b::7f00:1",),
        (_PUBLIC_IPV4, "10.0.0.5"),
    ],
)
def test_host_with_internal_address_is_refused(
    tmp_path: Path, network: FakeNetwork, ips: tuple[str, ...]
) -> None:
    network.dns["poster.test"] = lambda: list(ips)
    network.pages["http://poster.test/p.jpg"] = lambda: _http(_image_bytes())

    assert (
        download_poster_image(tmp_path, "http://poster.test/p.jpg", POSTER_UUID)
        is False
    )
    assert network.dialed == []


def test_changed_dns_answer_is_not_used(tmp_path: Path, network: FakeNetwork) -> None:
    answers = iter([[_PUBLIC_IPV4]])
    network.dns["rebind.test"] = lambda: next(answers, ["10.0.0.5"])
    network.pages["http://rebind.test/p.jpg"] = lambda: _http(_image_bytes())

    download_poster_image(tmp_path, "http://rebind.test/p.jpg", POSTER_UUID)

    assert network.dialed == [_PUBLIC_IPV4]


def test_next_checked_address_is_used_when_one_is_unreachable(
    tmp_path: Path, network: FakeNetwork
) -> None:
    network.dns["dual.test"] = lambda: ["2606:4700::1111", _OTHER_PUBLIC_IPV4]
    network.unreachable.add("2606:4700::1111")
    network.pages["http://dual.test:8080/p.jpg"] = lambda: _http(_image_bytes())

    assert download_poster_image(tmp_path, "http://dual.test:8080/p.jpg", POSTER_UUID)
    assert network.dialed == ["2606:4700::1111", _OTHER_PUBLIC_IPV4]


def test_unreachable_host_is_a_failed_download(
    tmp_path: Path, network: FakeNetwork
) -> None:
    network.unreachable.add(_PUBLIC_IPV4)

    assert (
        download_poster_image(tmp_path, "http://example.com/p.jpg", POSTER_UUID)
        is False
    )


def _trusted_tls_server(
    folder: Path, host: str, monkeypatch: pytest.MonkeyPatch
) -> ssl.SSLContext:
    """TLS server context with a certificate for ``host`` that the client trusts."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    cert_file = folder / "cert.pem"
    key_file = folder / "key.pem"
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(cert_file))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    return context


@pytest.mark.parametrize(
    ("certificate_host", "accepted"),
    [("example.com", True), ("other.test", False)],
)
def test_pinned_https_download_verifies_the_host_name(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    network: FakeNetwork,
    monkeypatch: pytest.MonkeyPatch,
    certificate_host: str,
    accepted: bool,
) -> None:
    network.tls = _trusted_tls_server(
        tmp_path_factory.mktemp("tls"), certificate_host, monkeypatch
    )
    body = _image_bytes()
    network.pages["https://example.com/p.jpg"] = lambda: _http(
        body, Content_Length=str(len(body))
    )

    result = download_poster_image(tmp_path, "https://example.com/p.jpg", POSTER_UUID)

    assert result is accepted
    assert network.dialed == [_PUBLIC_IPV4]
    assert network.requested == (["https://example.com/p.jpg"] if accepted else [])
    assert _snapshot(tmp_path).keys() == (POSTER_FILES if accepted else set())


@pytest.mark.parametrize("location", ["http://example.com/img/p.jpg", "/img/p.jpg"])
def test_safe_redirect_is_followed(
    tmp_path: Path, network: FakeNetwork, location: str
) -> None:
    network.pages["http://example.com/dir/p.jpg"] = lambda: _redirect(location)
    network.pages["http://example.com/img/p.jpg"] = lambda: _http(_image_bytes())

    assert download_poster_image(tmp_path, "http://example.com/dir/p.jpg", POSTER_UUID)
    assert network.requested == [
        "http://example.com/dir/p.jpg",
        "http://example.com/img/p.jpg",
    ]


def test_redirect_to_internal_address_is_refused(
    tmp_path: Path, network: FakeNetwork
) -> None:
    network.dns["internal.test"] = lambda: ["10.0.0.5"]
    network.pages["http://example.com/p.jpg"] = lambda: _redirect(
        "http://internal.test/p.jpg"
    )

    assert (
        download_poster_image(tmp_path, "http://example.com/p.jpg", POSTER_UUID)
        is False
    )
    assert network.dialed == [_PUBLIC_IPV4]
    assert _snapshot(tmp_path) == {}


def test_redirects_are_limited(tmp_path: Path, network: FakeNetwork) -> None:
    network.pages["http://example.com/p.jpg"] = lambda: _redirect("/p.jpg")

    assert (
        download_poster_image(tmp_path, "http://example.com/p.jpg", POSTER_UUID)
        is False
    )
    assert len(network.requested) == _MAX_POSTER_REDIRECTS + 1


def _drip(before: bytes, after: bytes) -> Generator[bytes]:
    """Send one byte at a time for about 2 seconds, then complete the answer."""
    yield before
    for _ in range(100):
        time.sleep(0.02)
        yield b"x"
    yield after


@pytest.mark.parametrize(
    "reply",
    [
        lambda: _drip(b"HTTP/1.1 200 OK\r\nX-Slow: ", b"\r\n\r\n" + _image_bytes()),
        lambda: _drip(_http(_image_bytes()), b""),
        lambda: _drip(_http(status="302 Found", Location="/final.jpg"), b""),
    ],
    ids=["slow headers", "slow body", "slow redirect body"],
)
def test_slow_server_cannot_pass_the_total_deadline(
    tmp_path: Path,
    network: FakeNetwork,
    monkeypatch: pytest.MonkeyPatch,
    reply: Callable[[], Reply],
) -> None:
    monkeypatch.setattr(utils, "_POSTER_DEADLINE_SECONDS", 0.5)
    # The redirect target never answers, so only a skipped redirect body reaches it.
    network.pages["http://example.com/p.jpg"] = reply
    network.pages["http://example.com/final.jpg"] = lambda: _drip(b"", b"")

    start = time.monotonic()
    result = download_poster_image(tmp_path, "http://example.com/p.jpg", POSTER_UUID)

    assert result is False
    assert time.monotonic() - start < 1.5
    assert _snapshot(tmp_path) == {}


def test_many_dead_addresses_cannot_pass_the_total_deadline(
    tmp_path: Path, network: FakeNetwork, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(utils, "_POSTER_DEADLINE_SECONDS", 0.3)
    addresses = [f"93.184.216.{i}" for i in range(1, 41)]
    network.dns["dead.test"] = lambda: addresses

    def slow_failure(address: tuple[str, int], *_args: object, **_kw: object) -> None:
        network.dialed.append(address[0])
        time.sleep(0.05)
        raise TimeoutError

    monkeypatch.setattr(urllib3.util.connection, "create_connection", slow_failure)

    assert (
        download_poster_image(tmp_path, "http://dead.test/p.jpg", POSTER_UUID) is False
    )
    assert 1 <= len(network.dialed) < len(addresses)


def _endless_body() -> Generator[bytes]:
    yield _http()
    for _ in range(60):
        yield b"x" * (1 << 20)


@pytest.mark.parametrize(
    "reply",
    [
        lambda: _http(_image_bytes("blue")[:-200], Content_Type="image/jpeg"),
        lambda: _http(os.urandom(1024)),
        lambda: _http(_image_bytes("blue"), Content_Length="99999"),
        lambda: _http(Content_Length=str(_MAX_POSTER_DOWNLOAD_BYTES + 1)),
        _endless_body,
        lambda: _http(status="404 Not Found", Content_Length="0"),
        lambda: _http(status="302 Found", Content_Length="0"),
    ],
    ids=[
        "truncated image",
        "not an image",
        "short body",
        "declared too large",
        "too large",
        "missing",
        "redirect without location",
    ],
)
def test_failed_download_keeps_the_old_poster(
    tmp_path: Path, network: FakeNetwork, reply: Callable[[], Reply]
) -> None:
    network.pages["http://example.com/good.jpg"] = lambda: _http(_image_bytes("red"))
    network.pages["http://example.com/bad.jpg"] = reply
    assert download_poster_image(tmp_path, "http://example.com/good.jpg", POSTER_UUID)
    old = _snapshot(tmp_path)

    assert (
        download_poster_image(tmp_path, "http://example.com/bad.jpg", POSTER_UUID)
        is False
    )

    assert _snapshot(tmp_path) == old


def test_new_poster_replaces_the_old_one(tmp_path: Path, network: FakeNetwork) -> None:
    new = _image_bytes("blue", size=20)
    network.pages["http://example.com/old.jpg"] = lambda: _http(_image_bytes("red"))
    network.pages["http://example.com/new.jpg"] = lambda: _http(new)
    assert download_poster_image(tmp_path, "http://example.com/old.jpg", POSTER_UUID)

    for _ in range(2):
        assert download_poster_image(
            tmp_path, "http://example.com/new.jpg", POSTER_UUID
        )
        files = _snapshot(tmp_path)
        assert files.keys() == POSTER_FILES
        assert files[f"{POSTER_UUID}.jpg"] == new
        for name in POSTER_FILES:
            with Image.open(tmp_path / name) as image:
                assert image.size == (20, 20)


def test_temporary_files_of_a_crashed_download_are_removed(
    tmp_path: Path, network: FakeNetwork
) -> None:
    network.pages["http://example.com/p.jpg"] = lambda: _http(_image_bytes())
    crashed = tmp_path / f".{POSTER_UUID}.crashed.jpg"
    running = tmp_path / f".{POSTER_UUID}.running.jpg"
    for path in (crashed, running):
        path.write_bytes(b"partial")
    day_ago = time.time() - 86400
    os.utime(crashed, (day_ago, day_ago))

    assert download_poster_image(tmp_path, "http://example.com/p.jpg", POSTER_UUID)

    assert _snapshot(tmp_path).keys() == POSTER_FILES | {running.name}
