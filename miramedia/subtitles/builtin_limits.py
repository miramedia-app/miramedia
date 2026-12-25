"""Limits for the providers that ship with subliminal.

Their code uses ``requests`` without a limit for the size, the time, or the
address. This module gives them another session and another gzip reader.
"""

import socket
import time
from gzip import GzipFile
from typing import Any, override
from urllib.parse import urlsplit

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

from miramedia.notifications.destination_policy import validate_resolved_address
from miramedia.subtitles.bounded_decode import (
    MAX_SUBTITLE_MEMBER_BYTES,
    MAX_SUBTITLE_RESPONSE_BYTES,
    ProviderRequestRefusedError,
    ResponseReadLimitError,
)

_MAX_SECONDS = 120.0


def require_public_https(url: str) -> None:
    """Refuse an internal address.

    The name is not pinned after the check. An internal server has no certificate
    for the name of a provider, so HTTPS stops a changed DNS answer.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        msg = "A subtitle provider must use https"
        raise ProviderRequestRefusedError(msg)
    for info in socket.getaddrinfo(parts.hostname, None):
        decision = validate_resolved_address(
            str(info[4][0]), allow_private_network=False
        )
        if not decision.allowed:
            msg = f"The subtitle host {parts.hostname!r} has a private address"
            raise ProviderRequestRefusedError(msg)


class _BoundedAdapter(HTTPAdapter):
    """Read each answer completely here, also the body of a redirect."""

    @override
    def send(
        self,
        request: requests.PreparedRequest,
        stream: bool = False,
        timeout: float | tuple[float, float] | tuple[float, None] | None = None,
        verify: bool | str = True,
        cert: str | tuple[str, str] | None = None,
        proxies: dict[str, str] | None = None,
    ) -> requests.Response:
        require_public_https(request.url or "")
        deadline = time.monotonic() + _MAX_SECONDS
        response = super().send(
            request,
            stream=True,
            timeout=timeout,
            verify=verify,
            cert=cert,
            proxies=proxies,
        )
        body = bytearray()
        try:
            for chunk in response.iter_content(16 * 1024):
                body += chunk
                if len(body) > MAX_SUBTITLE_RESPONSE_BYTES:
                    msg = "The answer of a subtitle provider is over the size limit"
                    raise ResponseReadLimitError(msg)
                if time.monotonic() > deadline:
                    msg = "The answer of a subtitle provider took too long"
                    raise ProviderRequestRefusedError(msg)
        finally:
            response.close()
        # ``content`` and ``json()`` use the stored body and read nothing more.
        response._content = bytes(body)
        return response


class BoundedSession(requests.Session):
    def __init__(self) -> None:
        super().__init__()
        self.mount("https://", _BoundedAdapter())
        self.mount("http://", _BoundedAdapter())


class BoundedGzipFile(GzipFile):
    """A small answer can hold gigabytes of data."""

    @override
    def read(self, size: int | None = -1) -> bytes:
        limit = MAX_SUBTITLE_MEMBER_BYTES
        wanted = limit + 1 if size is None or size < 0 else size
        data = super().read(wanted)
        if len(data) > limit:
            msg = "The subtitle is over the size limit after the decompression"
            raise ResponseReadLimitError(msg)
        return data


def install() -> None:
    modules: tuple[Any, ...] = (
        addic7ed,
        gestdown,
        napiprojekt,
        opensubtitlescom,
        subtis,
        subtitulamos,
    )
    for module in modules:
        module.Session = BoundedSession
    # ty reads the class of the standard library here.
    napi: Any = napiprojekt
    napi.GzipFile = BoundedGzipFile
