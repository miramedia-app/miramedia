"""Regression tests for proxy-header trust and serve_image path containment."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from miramedia.config import (
    DEFAULT_TRUSTED_PROXY_HOSTS,
    BasicConfig,
    MiraMediaConfig,
)
from miramedia.core.live_middleware import LiveProxyHeadersMiddleware


def test_trusted_proxy_hosts_defaults_to_private_ranges() -> None:
    misc = BasicConfig()
    assert misc.trusted_proxy_hosts == DEFAULT_TRUSTED_PROXY_HOSTS


def test_trusted_proxy_hosts_accepts_star_wildcard() -> None:
    misc = BasicConfig(trusted_proxy_hosts="*")
    assert misc.trusted_proxy_hosts == "*"


def test_proxy_headers_follow_the_settings_without_a_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str]] = []

    async def _app(scope: Any, _receive: Any, _send: Any) -> None:
        seen.append((scope["client"][0], scope["scheme"]))

    middleware = LiveProxyHeadersMiddleware(_app)
    misc = MiraMediaConfig().misc

    def _request(trusted: list[str] | str) -> None:
        monkeypatch.setattr(misc, "trusted_proxy_hosts", trusted)
        scope = {
            "type": "http",
            "scheme": "http",
            "client": ("10.1.1.1", 1234),
            "headers": [
                (b"x-forwarded-for", b"203.0.113.9"),
                (b"x-forwarded-proto", b"https"),
            ],
        }
        asyncio.run(middleware(scope, MagicMock(), MagicMock()))

    _request(DEFAULT_TRUSTED_PROXY_HOSTS)
    _request(["10.0.0.0/8"])
    _request("*")
    _request([])

    untrusted, trusted = ("10.1.1.1", "http"), ("203.0.113.9", "https")
    assert seen == [untrusted, trusted, trusted, untrusted]


def test_no_hardcoded_trusted_hosts_star_in_main() -> None:
    main_path = Path(__file__).resolve().parents[1] / "miramedia" / "main.py"
    source = main_path.read_text(encoding="utf-8")
    assert 'trusted_hosts="*"' not in source


def test_serve_image_rejects_path_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("secret", encoding="utf-8")

    monkeypatch.setattr(
        "miramedia.core.router.config",
        SimpleNamespace(misc=SimpleNamespace(image_directory=image_dir)),
    )

    from miramedia.core.router import serve_image

    async def _run() -> None:
        with pytest.raises(HTTPException) as exc_info:
            await serve_image("../secret.txt")

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Image not found"

    asyncio.run(_run())


def test_serve_image_serves_file_within_image_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    poster = image_dir / "poster.jpg"
    poster.write_bytes(b"fake-jpeg")

    monkeypatch.setattr(
        "miramedia.core.router.config",
        SimpleNamespace(misc=SimpleNamespace(image_directory=image_dir)),
    )

    from miramedia.core.router import serve_image

    async def _run() -> None:
        response = await serve_image("poster.jpg")
        assert response.path == poster.resolve()

    asyncio.run(_run())
