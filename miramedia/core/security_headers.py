"""Baseline browser security response headers for API responses."""

from __future__ import annotations

import base64
import functools
import hashlib
import os
import re
from pathlib import Path

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from miramedia.auth.users import _cookie_secure
from miramedia.config import MiraMediaConfig

_BASELINE_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}

_HSTS_VALUE = "max-age=31536000; includeSubDomains"

_CSP_REPORT_PATH = "/api/v1/analytics/csp"
_INLINE_SCRIPT = re.compile(
    rb"<script\b(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE
)


def _csp_value(script_hashes: str = "") -> str:
    base_path = os.getenv("BASE_PATH", "").rstrip("/")
    return (
        "default-src 'self'; "
        f"script-src 'self'{script_hashes}; "
        "style-src 'self' 'unsafe-inline'; "
        # Search results show posters from the servers of the metadata providers.
        "img-src 'self' data: blob: https:; "
        "media-src 'self' blob:; "
        "worker-src 'self' blob:; "
        "connect-src 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        f"report-uri {base_path}{_CSP_REPORT_PATH}"
    )


def _csp_header(script_hashes: str = "") -> dict[str, str]:
    misc = MiraMediaConfig().misc
    if not misc.csp_enabled:
        return {}
    name = (
        "Content-Security-Policy"
        if misc.csp_enforce
        else "Content-Security-Policy-Report-Only"
    )
    return {name: _csp_value(script_hashes)}


@functools.lru_cache(maxsize=256)
def _script_hashes(page: Path, _mtime_ns: int) -> str:
    """Hashes of the inline scripts that the static export put into the page."""
    digests = {
        base64.b64encode(hashlib.sha256(script).digest()).decode()
        for script in _INLINE_SCRIPT.findall(page.read_bytes())
    }
    return "".join(f" 'sha256-{digest}'" for digest in sorted(digests))


def page_headers(page: Path) -> dict[str, str]:
    """The policy for one page of the static export. ``page`` is uncompressed."""
    return _csp_header(_script_hashes(page, page.stat().st_mtime_ns))


def apply_security_headers(headers: MutableHeaders, status: int = 200) -> None:
    for name, value in _BASELINE_HEADERS.items():
        headers[name] = value
    if _cookie_secure():
        headers["Strict-Transport-Security"] = _HSTS_VALUE
    # A 304 would replace the policy that the browser stored with the page.
    if status != 304:
        for name, value in _csp_header().items():
            headers.setdefault(name, value)


class SecurityHeadersMiddleware:
    """Attach defense-in-depth headers on http.response.start — no body re-pump."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                apply_security_headers(MutableHeaders(scope=message), message["status"])
            await send(message)

        await self.app(scope, receive, send_with_headers)
