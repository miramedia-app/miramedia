"""Regression tests for CloudflareSession cached User-Agent application."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from miramedia.cloudflare.bypass import CachedSession
from miramedia.cloudflare.session import CloudflareSession


class _FakeBypass:
    """Minimal bypass stub: no browser, no network."""

    def __init__(self, cache: dict[str, CachedSession]) -> None:
        self.config = SimpleNamespace(impersonate_profile="chrome", proxy="")
        self._cache = cache

    def await_pending_solve(self, _domain: str, _timeout: float | None = None) -> None:
        return None

    def get_cached_session(self, domain: str) -> CachedSession | None:
        return self._cache.get(domain)


def _cached(
    *,
    cookies: dict[str, str] | None = None,
    user_agent: str = "UA-default",
) -> CachedSession:
    return CachedSession(
        cookies=cookies or {"cf_clearance": "synthetic"},
        user_agent=user_agent,
        expires_at=time.monotonic() + 3600,
    )


def _session_url(host: str) -> str:
    return f"https://{host}/path"


@pytest.fixture
def mirror_cache() -> dict[str, CachedSession]:
    return {
        "mirror-a.example": _cached(user_agent="UA-A"),
        "mirror-b.example": _cached(user_agent="UA-B"),
    }


def _installed_user_agent(session: CloudflareSession) -> str | None:
    return session.headers.get("User-Agent")


def test_apply_cached_session_restores_user_agent_aba(
    mirror_cache: dict[str, CachedSession],
) -> None:
    bypass = _FakeBypass(mirror_cache)
    session = CloudflareSession(bypass=bypass, impersonate="chrome")
    try:
        session._apply_cached_session(_session_url("mirror-a.example"))
        assert _installed_user_agent(session) == "UA-A"

        session._apply_cached_session(_session_url("mirror-b.example"))
        assert _installed_user_agent(session) == "UA-B"

        session._apply_cached_session(_session_url("mirror-a.example"))
        assert _installed_user_agent(session) == "UA-A"
    finally:
        session.close()


def test_apply_cached_session_repeat_same_domain(
    mirror_cache: dict[str, CachedSession],
) -> None:
    bypass = _FakeBypass(mirror_cache)
    session = CloudflareSession(bypass=bypass, impersonate="chrome")
    try:
        session._apply_cached_session(_session_url("mirror-a.example"))
        assert _installed_user_agent(session) == "UA-A"
        session._apply_cached_session(_session_url("mirror-a.example"))
        assert _installed_user_agent(session) == "UA-A"
    finally:
        session.close()


def test_apply_cached_session_updates_when_cached_ua_changes(
    mirror_cache: dict[str, CachedSession],
) -> None:
    bypass = _FakeBypass(mirror_cache)
    session = CloudflareSession(bypass=bypass, impersonate="chrome")
    try:
        session._apply_cached_session(_session_url("mirror-a.example"))
        assert _installed_user_agent(session) == "UA-A"

        mirror_cache["mirror-a.example"] = _cached(user_agent="UA-A-v2")
        session._apply_cached_session(_session_url("mirror-a.example"))
        assert _installed_user_agent(session) == "UA-A-v2"
    finally:
        session.close()


def test_apply_cached_session_missing_cache_leaves_user_agent(
    mirror_cache: dict[str, CachedSession],
) -> None:
    bypass = _FakeBypass(mirror_cache)
    session = CloudflareSession(bypass=bypass, impersonate="chrome")
    try:
        session._apply_cached_session(_session_url("mirror-a.example"))
        assert _installed_user_agent(session) == "UA-A"

        session._apply_cached_session(_session_url("unknown.example"))
        assert _installed_user_agent(session) == "UA-A"
    finally:
        session.close()


def test_apply_cached_session_empty_user_agent_does_not_clear_header(
    mirror_cache: dict[str, CachedSession],
) -> None:
    mirror_cache["mirror-a.example"] = _cached(user_agent="")
    bypass = _FakeBypass(mirror_cache)
    session = CloudflareSession(bypass=bypass, impersonate="chrome")
    try:
        prior = _installed_user_agent(session)
        session._apply_cached_session(_session_url("mirror-a.example"))
        assert _installed_user_agent(session) == prior
    finally:
        session.close()


def test_request_per_call_headers_override_session_user_agent(
    mirror_cache: dict[str, CachedSession],
) -> None:
    bypass = _FakeBypass(mirror_cache)
    session = CloudflareSession(bypass=bypass, impersonate="chrome")
    try:
        session._apply_cached_session(_session_url("mirror-a.example"))
        assert _installed_user_agent(session) == "UA-A"

        with patch.object(
            CloudflareSession.__bases__[0],
            "request",
            return_value=SimpleNamespace(status_code=200),
        ) as parent_request:
            session.request(
                "GET",
                _session_url("mirror-a.example"),
                headers={"User-Agent": "per-request-UA"},
            )

        parent_request.assert_called_once()
        call_kwargs = parent_request.call_args.kwargs
        assert call_kwargs["headers"]["User-Agent"] == "per-request-UA"
    finally:
        session.close()
