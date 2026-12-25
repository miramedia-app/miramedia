import logging
import socket
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from urllib.parse import ParseResult, urljoin, urlparse

import libtorrent
import requests

from miramedia.config import MiraMediaConfig
from miramedia.notifications.destination_policy import validate_resolved_address

log = logging.getLogger(__name__)

_MAX_TORRENT_PAYLOAD_BYTES = 32 * 1024 * 1024
_MAX_TORRENT_PAYLOAD_REDIRECTS = 5
_MAX_TORRENT_PAYLOAD_SECONDS = 120.0
_TORRENT_URL_REDACTED = "<redacted>"
_MAGNET_URL_REDACTED = "magnet:<redacted>"

_dns_pins = threading.local()
_real_getaddrinfo = socket.getaddrinfo


def _redact_torrent_url(url: str) -> str:
    """Return a log-safe view of a torrent or magnet URL.

    HTTP(S) URLs keep scheme, host, and optional non-default port only. Private
    trackers also put the passkey in the path.
    Magnet URIs keep a validated info-hash fingerprint when parseable.
    Malformed input never echoes the original string.
    """
    if not url:
        return _TORRENT_URL_REDACTED
    if url.startswith("magnet:"):
        try:
            info_hash = str(libtorrent.parse_magnet_uri(url).info_hash).lower()
        except Exception:  # noqa: BLE001
            return _MAGNET_URL_REDACTED
        return f"magnet:?xt=urn:btih:{info_hash}"
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return _TORRENT_URL_REDACTED
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return _TORRENT_URL_REDACTED
    host = parsed.hostname
    if port is not None and port not in (80, 443):
        host = f"{host}:{port}"
    return f"{parsed.scheme}://{host}/{_TORRENT_URL_REDACTED}"


def _private_network_allowed(hostname: str, port: int) -> bool:
    """True when an administrator permits private addresses for this server.

    Prowlarr and Jackett serve torrent files from their own address, usually on a
    private network. The switch covers that address only, not other hosts in a result.
    """
    config = MiraMediaConfig().indexers
    if config.native.allow_private_network:
        return True
    for provider in (config.prowlarr, config.jackett):
        if provider.enabled and provider.allow_private_network:
            parsed = urlparse(provider.url)
            if (parsed.hostname, _port_of(parsed)) == (hostname, port):
                return True
    return False


def _port_of(parsed: ParseResult) -> int:
    return parsed.port or (443 if parsed.scheme == "https" else 80)


def _resolve_and_validate_torrent_host(hostname: str, port: int) -> str:
    """Resolve *hostname* and return the first validated IP to pin for the fetch."""
    try:
        infos = socket.getaddrinfo(hostname, None)
    except OSError as exc:
        msg = f"Could not resolve torrent host {hostname!r}"
        raise ValueError(msg) from exc
    allow_private_network = _private_network_allowed(hostname, port)
    pinned_ip: str | None = None
    for info in infos:
        decision = validate_resolved_address(
            str(info[4][0]), allow_private_network=allow_private_network
        )
        if not decision.allowed:
            msg = f"Blocked resolved address for torrent host {hostname!r}"
            raise ValueError(msg)
        if pinned_ip is None:
            pinned_ip = str(info[4][0])
    if pinned_ip is None:
        msg = f"No addresses resolved for torrent host {hostname!r}"
        raise ValueError(msg)
    return pinned_ip


def _validate_torrent_http_url(url: str) -> tuple[str, str]:
    """Validate an HTTP(S) torrent URL and return ``(hostname, pinned_ip)``."""
    try:
        parsed = urlparse(url)
    except ValueError:
        msg = "Malformed torrent URL"
        raise ValueError(msg) from None
    if parsed.scheme not in ("http", "https"):
        msg = f"Unsupported torrent URL scheme: {parsed.scheme!r}"
        raise ValueError(msg)
    if parsed.username or parsed.password:
        msg = "Torrent URL userinfo is not allowed"
        raise ValueError(msg)
    # requests can read another host than urlparse from the same text, for
    # example at a backslash. Check the host that it connects to.
    prepared = urlparse(requests.Request("GET", url).prepare().url or "")
    hostname = prepared.hostname
    if not hostname:
        msg = "Torrent URL is missing a hostname"
        raise ValueError(msg)
    pinned_ip = _resolve_and_validate_torrent_host(hostname, _port_of(prepared))
    return hostname, pinned_ip


def _getaddrinfo_with_pins(
    host: object, port: object, *args: object, **kwargs: object
) -> list[tuple]:
    pins = getattr(_dns_pins, "ip_by_host", {})
    return _real_getaddrinfo(pins.get(host, host), port, *args, **kwargs)


# Installed once: a swap for each download would undo the pin of a parallel one.
socket.getaddrinfo = _getaddrinfo_with_pins  # ty: ignore[invalid-assignment]


@contextmanager
def _dns_pin(hostname: str, pinned_ip: str) -> Generator[None]:
    """Pin DNS resolution for *hostname* to *pinned_ip* in the current thread."""
    outer_pins = getattr(_dns_pins, "ip_by_host", {})
    _dns_pins.ip_by_host = {**outer_pins, hostname: pinned_ip}
    try:
        yield
    finally:
        _dns_pins.ip_by_host = outer_pins


def _close_redirect(response: requests.Response, **_kwargs: object) -> None:
    """Close a redirect answer, because ``requests`` reads its body without a limit.

    It does so before it returns, also with ``allow_redirects=False``.
    """
    if response.is_redirect:
        response.close()


def _read_bounded_response_body(
    response: requests.Response, *, deadline: float
) -> bytes:
    content_length = response.headers.get("Content-Length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            declared = None
        else:
            if declared > _MAX_TORRENT_PAYLOAD_BYTES:
                msg = (
                    f"Torrent payload Content-Length {declared} exceeds "
                    f"{_MAX_TORRENT_PAYLOAD_BYTES} bytes"
                )
                raise ValueError(msg)

    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_content(chunk_size=1 << 16):
        if not chunk:
            continue
        # The timeout of ``requests`` starts again with each part.
        if time.monotonic() > deadline:
            msg = "Torrent payload took too long"
            raise ValueError(msg)
        total += len(chunk)
        if total > _MAX_TORRENT_PAYLOAD_BYTES:
            msg = (
                f"Torrent payload streamed body exceeds "
                f"{_MAX_TORRENT_PAYLOAD_BYTES} bytes"
            )
            raise ValueError(msg)
        chunks.append(chunk)
    return b"".join(chunks)


def _guarded_fetch_torrent(url: str, *, timeout: float) -> bytes | str:
    """Fetch a ``.torrent`` payload over HTTP(S) with SSRF and size guards.

    Return the magnet link as text when the server redirects to one.
    """
    try:
        return _fetch_following_redirects(url, timeout=timeout)
    except requests.RequestException as exc:
        # The original text and traceback hold the URL, and callers log both.
        msg = "Torrent payload request failed"
        if exc.response is not None:
            msg = f"{msg} with status {exc.response.status_code}"
        raise type(exc)(msg, response=exc.response) from None


def _fetch_following_redirects(url: str, *, timeout: float) -> bytes | str:
    current_url = url
    deadline = time.monotonic() + _MAX_TORRENT_PAYLOAD_SECONDS
    for _ in range(_MAX_TORRENT_PAYLOAD_REDIRECTS + 1):
        hostname, pinned_ip = _validate_torrent_http_url(current_url)
        with _dns_pin(hostname, pinned_ip):
            response = requests.get(
                current_url,
                stream=True,
                timeout=timeout,
                allow_redirects=False,
                hooks={"response": _close_redirect},
            )
        try:
            if 300 <= response.status_code < 400:
                location = response.headers.get("Location")
                if not location:
                    msg = "Torrent payload redirect without Location header"
                    raise ValueError(msg)
                current_url = urljoin(current_url, location)
                if current_url.startswith("magnet:"):
                    return current_url
                continue
            response.raise_for_status()
            if not 200 <= response.status_code < 300:
                msg = f"Unexpected torrent payload status code: {response.status_code}"
                raise ValueError(msg)
            return _read_bounded_response_body(response, deadline=deadline)
        finally:
            response.close()
    msg = "Exceeded maximum number of torrent payload redirects"
    raise ValueError(msg)
