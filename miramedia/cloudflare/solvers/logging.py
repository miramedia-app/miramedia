"""Safe URL formatting for external solver log messages."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlparse

_REDACTED_URL = "<redacted-url>"
_MAX_TCP_PORT = 65535
_FORBIDDEN_HOST_CHARS = frozenset("\\/ @?#")
_DNS_HOST = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)"
    r"(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*$"
)


def _log_safe_hostname(hostname: str) -> bool:
    if any(ch in hostname for ch in _FORBIDDEN_HOST_CHARS):
        return False
    if ":" in hostname:
        try:
            ipaddress.IPv6Address(hostname)
        except ValueError:
            return False
        return True
    return _DNS_HOST.fullmatch(hostname) is not None


def solver_log_url(url: str) -> str:
    """Return only the URL origin for log messages."""
    try:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.hostname:
            return _REDACTED_URL
        if not _log_safe_hostname(parsed.hostname):
            return _REDACTED_URL
        port = parsed.port
        if port is not None and not (1 <= port <= _MAX_TCP_PORT):
            return _REDACTED_URL
        host = parsed.hostname
        if ":" in host:
            host = f"[{host}]"
        if port is not None:
            host = f"{host}:{port}"
    except ValueError:
        return _REDACTED_URL
    else:
        return f"{parsed.scheme}://{host}"
