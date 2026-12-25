"""Middleware that follows the settings without a restart."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from starlette.middleware.cors import CORSMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from miramedia.config import MiraMediaConfig

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send


class LiveCORSMiddleware(CORSMiddleware):
    """Allow the origins of ``misc.cors_urls``."""

    def is_allowed_origin(self, origin: str) -> bool:
        allowed = MiraMediaConfig().misc.cors_urls
        return "*" in allowed or origin in allowed


class LiveProxyHeadersMiddleware:
    """Read X-Forwarded-* only from the hosts in ``misc.trusted_proxy_hosts``."""

    def __init__(self, app: ASGIApp) -> None:
        self._app: Any = app  # uvicorn and Starlette name the same types differently
        self._hosts: list[str] | str = []
        self._proxied: ASGIApp = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        hosts = MiraMediaConfig().misc.trusted_proxy_hosts
        if hosts != self._hosts:
            self._proxied = cast(
                "ASGIApp", ProxyHeadersMiddleware(self._app, trusted_hosts=hosts)
            )
            self._hosts = hosts
        await self._proxied(scope, receive, send)
