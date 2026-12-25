"""Fail-closed downloads and decoding for project-owned subtitle providers."""

from __future__ import annotations

import io
import re
import socket
import threading
import time
import zipfile
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import IO, TYPE_CHECKING, Any, Literal, override
from urllib.parse import urljoin, urlsplit
from weakref import WeakSet

import requests
from curl_cffi import CurlOpt
from requests.adapters import HTTPAdapter
from urllib3 import HTTPSConnectionPool
from urllib3.connection import HTTPSConnection

if TYPE_CHECKING:
    from miramedia.cloudflare import CloudflareSession

# Real subtitle files are almost always under a few hundred KiB. Ten MiB leaves
# headroom for unusually large ASS/SSA tracks while bounding memory per request.
MAX_SUBTITLE_RESPONSE_BYTES = 10 * 1024 * 1024

# Provider ZIPs normally contain one subtitle file. Allow a modest directory of
# alternates but reject archives used as entry-count sprays.
MAX_SUBTITLE_ZIP_ENTRIES = 64

# Cap uncompressed bytes for the selected subtitle member (in-memory decode only).
MAX_SUBTITLE_MEMBER_BYTES = 5 * 1024 * 1024

# Reject members whose declared uncompressed/compressed ratio exceeds this value.
# Typical subtitle text compresses roughly 3-10x; 100x catches zip bombs while
# tolerating highly compressible but legitimate text.
MAX_SUBTITLE_COMPRESSION_RATIO = 100

_SUBTITLE_EXTENSIONS = (".srt", ".sub", ".ass", ".ssa", ".vtt")
_READ_CHUNK_SIZE = 16 * 1024
_MAX_PROVIDER_REDIRECTS = 5
# One total for the connection, the headers, each redirect, and the body.
_MAX_PROVIDER_GET_SECONDS = 120.0
# Without userinfo or odd characters, all URL parsers agree on the host.
_PLAIN_NETLOC = re.compile(r"([a-z0-9.-]+)(?::443)?", re.IGNORECASE)


class ResponseReadLimitError(Exception):
    """Raised when an HTTP or file read exceeds subtitle response limits."""


class _ResponseReadLimitError(ResponseReadLimitError):
    pass


class ProviderRequestRefusedError(Exception):
    """Raised when a provider link or answer breaks the download rules."""


class _MemberReadLimitError(Exception):
    pass


ZipFailure = Literal["bad", "unsafe", "no_member"]
ContentKind = Literal["raw", "zip"]


@dataclass(frozen=True, slots=True)
class BoundedSubtitleContent:
    """Result of decoding a bounded subtitle download response."""

    content: bytes | None = None
    kind: ContentKind | None = None
    zip_failure: ZipFailure | None = None
    member_name: str | None = None


class _DeadlineAdapter(HTTPAdapter):
    """Know the open sockets, so that another thread can end a transfer."""

    def __init__(self) -> None:
        self.deadline = float("inf")
        self._sockets: WeakSet[socket.socket] = WeakSet()
        self._lock = threading.Lock()
        super().__init__()

    def abort(self) -> None:
        # A socket timeout restarts with each byte. Only a shutdown stops a slow server.
        with self._lock:
            for sock in self._sockets:
                with suppress(OSError):
                    # ``SSLSocket.shutdown`` also drops the TLS state under the reader.
                    socket.socket.shutdown(sock, socket.SHUT_RDWR)

    def _watch(self, sock: socket.socket) -> None:
        with self._lock:
            self._sockets.add(sock)
        if time.monotonic() >= self.deadline:
            raise TimeoutError

    @override
    def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
        super().init_poolmanager(*args, **kwargs)
        adapter = self

        class WatchedConnection(HTTPSConnection):
            @override
            def connect(self) -> None:
                super().connect()
                if isinstance(self.sock, socket.socket):
                    adapter._watch(self.sock)

        class WatchedPool(HTTPSConnectionPool):
            ConnectionCls: Any = WatchedConnection

        pool_classes: Any = {"https": WatchedPool}
        self.poolmanager.pool_classes_by_scheme = pool_classes


class ProviderSession(requests.Session):
    """A ``requests`` session for :func:`bounded_get`.

    It leaves redirects to the caller, and :meth:`time_limit` can end a transfer.
    One thread at a time can use it.
    """

    def __init__(self) -> None:
        super().__init__()
        self._deadline_adapter = _DeadlineAdapter()
        self.mount("https://", self._deadline_adapter)

    @contextmanager
    def time_limit(self, deadline: float) -> Generator[None]:
        """Cut every connection of the session at ``deadline``."""
        adapter = self._deadline_adapter
        adapter.deadline = deadline
        watchdog = threading.Timer(deadline - time.monotonic(), adapter.abort)
        watchdog.daemon = True
        watchdog.start()
        try:
            yield
        finally:
            watchdog.cancel()
            # A late abort must not reach the next request of the session.
            watchdog.join()

    @override
    def get_redirect_target(self, resp: requests.Response) -> str | None:
        # Even with ``allow_redirects=False``, requests loads the whole body of a
        # redirect answer when this returns a target.
        return None


@dataclass(frozen=True, slots=True)
class ProviderResponse:
    status_code: int
    content: bytes


def _provider_url(url: str, domain: str) -> str:
    """Return ``url`` normalized, or refuse it when it leaves ``domain``.

    HTTPS keeps an internal host out of reach even when the provider points its
    own DNS there: that host has no certificate for the domain.
    """
    parts = urlsplit(url)
    netloc = _PLAIN_NETLOC.fullmatch(parts.netloc)
    host = netloc.group(1).lower() if netloc else ""
    if parts.scheme != "https" or not (host == domain or host.endswith(f".{domain}")):
        msg = f"Link leaves the provider domain {domain} (host {parts.hostname!r})"
        raise ProviderRequestRefusedError(msg)
    return parts.geturl()


def _remaining_seconds(deadline: float, domain: str) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        msg = f"Answer of {domain} took too long"
        raise ProviderRequestRefusedError(msg)
    return remaining


def bounded_get(
    session: ProviderSession | CloudflareSession,
    url: str,
    *,
    domain: str,
    timeout: float,
    params: dict[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> ProviderResponse:
    """GET ``url`` with a byte and a time limit, only from ``domain`` or below it."""
    deadline = time.monotonic() + _MAX_PROVIDER_GET_SECONDS
    if isinstance(session, ProviderSession):
        with session.time_limit(deadline):
            return _get(session, url, domain, timeout, params, headers, deadline)
    return _get(session, url, domain, timeout, params, headers, deadline)


def _get(
    session: ProviderSession | CloudflareSession,
    url: str,
    domain: str,
    timeout: float,
    params: dict[str, Any] | None,
    headers: Mapping[str, str] | None,
    deadline: float,
) -> ProviderResponse:
    for _ in range(_MAX_PROVIDER_REDIRECTS + 1):
        url = _provider_url(url, domain)
        remaining = _remaining_seconds(deadline, domain)
        if not isinstance(session, ProviderSession):
            # curl_cffi sets no total timeout for a streamed request.
            session.curl_options = {
                **session.curl_options,
                CurlOpt.TIMEOUT_MS: max(1, int(remaining * 1000)),
            }
        response = session.get(
            url,
            params=params,
            headers=headers,
            timeout=min(timeout, remaining),
            allow_redirects=False,
            stream=True,
        )
        try:
            location = response.headers.get("location")
            if response.is_redirect and location:
                url = urljoin(url, location)
                params = None
                continue
            # curl_cffi picks its own chunk size and warns when it gets one.
            chunks = (
                response.iter_content(_READ_CHUNK_SIZE)
                if isinstance(response, requests.Response)
                else response.iter_content()
            )
            body = bytearray()
            for chunk in chunks:
                body += chunk
                if len(body) > MAX_SUBTITLE_RESPONSE_BYTES:
                    msg = f"Answer of {domain} is over the size limit"
                    raise _ResponseReadLimitError(msg)
            # A connection cut at the deadline can look like a normal end of the body.
            _remaining_seconds(deadline, domain)
            return ProviderResponse(response.status_code, bytes(body))
        finally:
            response.close()
    msg = f"Too many redirects from {domain}"
    raise ProviderRequestRefusedError(msg)


_ZIP_MAGIC = b"PK"


def decode_bounded_subtitle_content(data: bytes) -> BoundedSubtitleContent:
    """Decode raw or ZIP subtitle bytes with response, entry, member, and ratio limits."""
    if len(data) > MAX_SUBTITLE_RESPONSE_BYTES:
        return BoundedSubtitleContent()

    if _looks_like_zip(data):
        return _decode_zip(data)
    return BoundedSubtitleContent(content=data, kind="raw")


def _looks_like_zip(data: bytes) -> bool:
    return len(data) >= 2 and data.startswith(_ZIP_MAGIC)


def _decode_zip(data: bytes) -> BoundedSubtitleContent:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_SUBTITLE_ZIP_ENTRIES:
                return BoundedSubtitleContent(kind="zip", zip_failure="unsafe")

            for info in infos:
                if not _is_subtitle_member_name(info.filename):
                    continue
                if _zip_member_unsafe(info):
                    return BoundedSubtitleContent(kind="zip", zip_failure="unsafe")
                try:
                    member_bytes = _read_zip_member_bounded(zf, info)
                except zipfile.BadZipFile:
                    return BoundedSubtitleContent(kind="zip", zip_failure="bad")
                except _MemberReadLimitError:
                    return BoundedSubtitleContent(kind="zip", zip_failure="unsafe")
                except RuntimeError as exc:
                    if "encrypted" in str(exc).lower():
                        return BoundedSubtitleContent(kind="zip", zip_failure="unsafe")
                    raise
                return BoundedSubtitleContent(
                    content=member_bytes,
                    kind="zip",
                    member_name=info.filename,
                )

            return BoundedSubtitleContent(kind="zip", zip_failure="no_member")
    except zipfile.BadZipFile:
        return BoundedSubtitleContent(kind="zip", zip_failure="bad")


def read_bounded_stream(
    stream: IO[bytes],
    max_bytes: int = MAX_SUBTITLE_RESPONSE_BYTES,
) -> bytes:
    """Read an HTTP (or file) stream up to ``max_bytes``."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(_READ_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise _ResponseReadLimitError
        chunks.append(chunk)
    return b"".join(chunks)


def decode_bounded_zip_with_selector(
    data: bytes,
    select_member: Callable[[list[str], object], str],
    payload: object = None,
) -> BoundedSubtitleContent:
    """Decode one ZIP member chosen by a provider-specific selector."""
    if len(data) > MAX_SUBTITLE_RESPONSE_BYTES:
        return BoundedSubtitleContent()

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_SUBTITLE_ZIP_ENTRIES:
                return BoundedSubtitleContent(kind="zip", zip_failure="unsafe")

            for info in infos:
                if not info.is_dir() and _zip_member_unsafe(info):
                    return BoundedSubtitleContent(kind="zip", zip_failure="unsafe")

            names = [info.filename for info in infos]
            try:
                selected = select_member(names, payload or {})
            except ValueError:
                return BoundedSubtitleContent(kind="zip", zip_failure="no_member")

            info = next((item for item in infos if item.filename == selected), None)
            if info is None or info.is_dir():
                return BoundedSubtitleContent(kind="zip", zip_failure="no_member")
            if _zip_member_unsafe(info):
                return BoundedSubtitleContent(kind="zip", zip_failure="unsafe")

            try:
                member_bytes = _read_zip_member_bounded(zf, info)
            except zipfile.BadZipFile:
                return BoundedSubtitleContent(kind="zip", zip_failure="bad")
            except _MemberReadLimitError:
                return BoundedSubtitleContent(kind="zip", zip_failure="unsafe")
            except RuntimeError as exc:
                if "encrypted" in str(exc).lower():
                    return BoundedSubtitleContent(kind="zip", zip_failure="unsafe")
                raise

            return BoundedSubtitleContent(
                content=member_bytes,
                kind="zip",
                member_name=info.filename,
            )
    except zipfile.BadZipFile:
        return BoundedSubtitleContent(kind="zip", zip_failure="bad")


def _is_subtitle_member_name(name: str) -> bool:
    lowered = name.lower()
    return lowered.endswith(_SUBTITLE_EXTENSIONS)


def _zip_member_unsafe(info: zipfile.ZipInfo) -> bool:
    if info.is_dir():
        return True
    if info.flag_bits & 0x1:
        return True
    # Older Python releases decompress one read of the other methods without a limit.
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        return True
    if info.file_size > MAX_SUBTITLE_MEMBER_BYTES:
        return True
    if info.compress_size > 0:
        ratio = info.file_size / info.compress_size
        if ratio > MAX_SUBTITLE_COMPRESSION_RATIO:
            return True
    return False


def _read_zip_member_bounded(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as member:
        while True:
            chunk = member.read(_READ_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_SUBTITLE_MEMBER_BYTES:
                raise _MemberReadLimitError
            chunks.append(chunk)
    return b"".join(chunks)
