import logging
import socket
import threading
from collections.abc import Callable
from contextlib import suppress
from datetime import date, datetime, time
from functools import wraps
from pathlib import Path
from time import monotonic
from time import time as unix_time
from typing import Any, override
from urllib.parse import urljoin, urlsplit
from uuid import UUID, uuid4

import requests
from PIL import Image
from requests.adapters import HTTPAdapter

from miramedia.config import configured_timezone
from miramedia.exceptions import MetadataProviderUnavailableError
from miramedia.notifications.destination_policy import validate_resolved_address

log = logging.getLogger(__name__)

_MAX_POSTER_DOWNLOAD_BYTES = 50 * 1024 * 1024
_MAX_POSTER_REDIRECTS = 5
_POSTER_DEADLINE_SECONDS = 120.0
_POSTER_CONNECT_TIMEOUT_SECONDS = 10.0
_STALE_POSTER_TEMP_SECONDS = 3600

# Refuse decompression-bomb posters (PIL default is ~178M pixels but can be
# disabled globally elsewhere; pin an explicit ceiling for this decode path).
_MAX_POSTER_PIXELS = 64_000_000
Image.MAX_IMAGE_PIXELS = _MAX_POSTER_PIXELS

# Providers list a title per country, most of them translations. Release names
# are English, so only these countries (plus the show's own) give usable ones.
ALTERNATIVE_TITLE_COUNTRIES = frozenset({"US", "GB"})


def get_year_from_date(first_air_date: str | None) -> int | None:
    if first_air_date:
        return int(first_air_date.split("-")[0])
    return None


def parse_iso_date(value: str | None) -> date | None:
    """Lenient ISO-date parser for provider responses.

    Returns ``None`` on missing / malformed input rather than raising — these
    fields are advisory display only, so a bad row shouldn't break the import.
    """
    if not value:
        return None
    try:
        # Full datetime (Cinemeta 'released' is UTC, e.g. "2026-08-10T01:00:00.000Z"):
        # convert to the server's local zone before taking the calendar date, so an
        # evening-US air time isn't rolled forward to the next UTC day. This matches
        # the server-local semantics of the upcoming window (see upcoming.local_today).
        # Date-only strings (TMDB/TVDB/TVMaze) pass straight through.
        if "T" in value:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo is not None:
                dt = dt.astimezone(configured_timezone())
            return dt.date()
        return date.fromisoformat(value[:10])
    except (ValueError, TypeError, OverflowError):
        return None


def parse_iso_time(value: str | None) -> time | None:
    """Local air time-of-day from a provider datetime, or ``None``.

    Returns ``None`` for date-only values (no time to show) and for missing /
    malformed input. Datetimes are converted to the configured server zone first
    so the time agrees with the calendar day derived by ``parse_iso_date``.
    """
    if not value or "T" not in value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is not None:
            dt = dt.astimezone(configured_timezone())
    except (ValueError, TypeError, OverflowError):
        return None
    return dt.time()


def is_provider_unreachable(exc: BaseException) -> bool:
    """True if ``exc`` is a transient network/DNS/connection failure while
    reaching an external metadata provider (vs a real code/data bug).

    Lets callers log a one-line WARNING ("provider unreachable") instead of a
    full multi-frame ERROR traceback when e.g. DNS can't resolve
    ``cinemeta-v3.strem.io`` or the host is briefly down — noise that is not
    actionable and buries genuine errors.
    """
    if isinstance(exc, MetadataProviderUnavailableError):
        return True
    # requests.exceptions.ConnectionError/Timeout subclass RequestException;
    # socket.gaierror subclasses OSError.
    if isinstance(exc, (requests.exceptions.RequestException, OSError, TimeoutError)):
        return True
    # httpx2 transport errors — match by name so this module need not import httpx2.
    return type(exc).__module__.split(".", 1)[0] == "httpx2" and type(exc).__name__ in {
        "ConnectError",
        "ConnectTimeout",
        "ReadTimeout",
        "TimeoutException",
        "RemoteProtocolError",
        "NetworkError",
        "ProxyError",
    }


def reraise_provider_unreachable[T](fn: Callable[..., T]) -> Callable[..., T]:
    """Decorator: translate a transient network/DNS/connection failure raised
    inside a provider method into :class:`MetadataProviderUnavailableError`
    (HTTP 503) so the API surfaces "provider unreachable" with a retry
    affordance instead of a bare 500. Genuine code/data bugs re-raise
    unchanged. Already-translated 503s pass straight through."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> T:  # noqa: ANN401 — wraps arbitrary provider methods
        try:
            return fn(*args, **kwargs)
        except MetadataProviderUnavailableError:
            raise
        except Exception as exc:
            if is_provider_unreachable(exc):
                log.warning(
                    "%s: provider unreachable: %s",
                    fn.__name__,
                    type(exc).__name__,
                )
                raise MetadataProviderUnavailableError from None
            raise

    return wrapper


def poster_exists(storage_path: Path, uuid: UUID) -> bool:
    return storage_path.joinpath(str(uuid)).with_suffix(".jpg").exists()


def _public_addresses(url: str) -> list[str]:
    """Return the addresses of ``url``, or none if the URL is not safe to fetch.

    Provider-supplied URLs must not reach the internal network, so one refused
    address refuses the host.
    """
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return []
        infos = socket.getaddrinfo(parsed.hostname, None, type=socket.SOCK_STREAM)
    except (OSError, ValueError):
        return []
    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not all(
        validate_resolved_address(address, allow_private_network=False).allowed
        for address in addresses
    ):
        return []
    return addresses


class _PosterSession(requests.Session):
    @override
    def get_redirect_target(self, resp: requests.Response) -> str | None:
        # Otherwise requests reads the complete body of each redirect answer.
        return None


class _PosterAdapter(HTTPAdapter):
    """Connect to ``address`` only, and end every transfer at the deadline.

    The URL carries the address, so an outbound proxy cannot resolve the name
    again. TLS still verifies the certificate against the original host.
    """

    def __init__(self, deadline: float) -> None:
        super().__init__()
        self.address = ""
        self._deadline = deadline
        self._sockets: list[socket.socket] = []

    def abort(self) -> None:
        # A socket timeout restarts with each byte. Only a shutdown stops a slow server.
        for sock in self._sockets:
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    @override
    def send(
        self, request: requests.PreparedRequest, *args: Any, **kwargs: Any
    ) -> requests.Response:
        if monotonic() >= self._deadline:
            raise requests.Timeout
        parts = urlsplit(str(request.url))
        netloc = f"[{self.address}]" if ":" in self.address else self.address
        if parts.port is not None:
            netloc += f":{parts.port}"
        pinned = request.copy()
        pinned.headers["Host"] = parts.netloc.rpartition("@")[2]
        pinned.url = parts._replace(netloc=netloc).geturl()
        return super().send(pinned, *args, **kwargs)

    @override
    def build_connection_pool_key_attributes(
        self, request: requests.PreparedRequest, *args: Any, **kwargs: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        host_params, pool_kwargs = super().build_connection_pool_key_attributes(
            request, *args, **kwargs
        )
        pool_kwargs["server_hostname"] = urlsplit(
            f"//{request.headers['Host']}"
        ).hostname
        return host_params, pool_kwargs

    @override
    def get_connection_with_tls_context(self, *args: Any, **kwargs: Any) -> Any:
        pool = super().get_connection_with_tls_context(*args, **kwargs)
        connection_class: Any = type(pool).ConnectionCls
        adapter = self

        class WatchedConnection(connection_class):
            def connect(self) -> None:
                super().connect()
                adapter._sockets.append(self.sock)
                if monotonic() >= adapter._deadline:
                    raise TimeoutError

        pool.ConnectionCls = WatchedConnection
        return pool


def _open_poster(
    session: requests.Session, adapter: _PosterAdapter, url: str, uuid: UUID
) -> requests.Response | None:
    """Follow redirects by hand, because every hop needs its own address check."""
    for _ in range(_MAX_POSTER_REDIRECTS + 1):
        addresses = _public_addresses(url)
        if not addresses:
            log.warning("Skipping poster download for %s: unsafe URL", uuid)
            return None
        res: requests.Response | None = None
        for index, address in enumerate(addresses, start=1):
            adapter.address = address
            try:
                res = session.get(
                    url,
                    stream=True,
                    timeout=(_POSTER_CONNECT_TIMEOUT_SECONDS, 60),
                    allow_redirects=False,
                )
                break
            except requests.ConnectionError:
                if index == len(addresses):
                    raise
        if res is None or not res.is_redirect:
            return res
        res.close()
        url = urljoin(url, res.headers["Location"])
    log.warning("Too many poster redirects for %s", uuid)
    return None


def _fetch_poster(poster_url: str, target: Path, uuid: UUID) -> bool:
    """Write the body of ``poster_url`` to ``target``. False if it is not complete."""
    deadline = monotonic() + _POSTER_DEADLINE_SECONDS
    adapter = _PosterAdapter(deadline)
    watchdog = threading.Timer(_POSTER_DEADLINE_SECONDS, adapter.abort)
    watchdog.daemon = True
    watchdog.start()
    try:
        with _PosterSession() as session:
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            res = _open_poster(session, adapter, poster_url, uuid)
            if res is None:
                return False
            with res, target.open("wb") as f:
                if res.status_code != 200:
                    return False
                declared = res.headers.get("Content-Length", "")
                if declared.isdecimal() and int(declared) > _MAX_POSTER_DOWNLOAD_BYTES:
                    log.warning("Skipping poster for %s: larger than 50 MiB", uuid)
                    return False
                for chunk in res.iter_content(chunk_size=1 << 20):
                    if f.tell() + len(chunk) > _MAX_POSTER_DOWNLOAD_BYTES:
                        log.warning("Skipping poster for %s: larger than 50 MiB", uuid)
                        return False
                    f.write(chunk)
    except requests.RequestException as exc:
        # The type only: the text can contain the URL.
        log.warning("Poster download failed for %s: %s", uuid, type(exc).__name__)
        return False
    finally:
        watchdog.cancel()
    # A socket that the watchdog closed can look like a normal end of the body.
    if monotonic() >= deadline:
        log.warning("Poster download for %s passed the time limit", uuid)
        return False
    return True


def download_poster_image(storage_path: Path, poster_url: str, uuid: UUID) -> bool:
    """Download a poster and replace the stored one only when all formats are ready."""
    for leftover in storage_path.glob(f".{uuid}.*"):
        with suppress(OSError):
            if unix_time() - leftover.stat().st_mtime > _STALE_POSTER_TEMP_SECONDS:
                leftover.unlink()

    # The .jpg is last, because poster_exists() checks it.
    suffixes = (".avif", ".webp", ".jpg")
    token = uuid4().hex
    temporary = {s: storage_path / f".{uuid}.{token}{s}" for s in suffixes}
    try:
        if not _fetch_poster(poster_url, temporary[".jpg"], uuid):
            return False
        with Image.open(temporary[".jpg"]) as original_image:
            original_image.save(temporary[".avif"], quality=50)
            original_image.save(temporary[".webp"], quality=50)
        for suffix, path in temporary.items():
            path.replace(storage_path / f"{uuid}{suffix}")
    except (Image.DecompressionBombError, OSError) as exc:
        log.warning("Skipping poster for %s: %s", uuid, exc)
        return False
    finally:
        for path in temporary.values():
            path.unlink(missing_ok=True)
    return True
