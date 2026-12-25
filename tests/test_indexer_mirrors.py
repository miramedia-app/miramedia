"""Unit tests for thread-safe indexer mirror preference ordering."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from miramedia.indexers.mirrors import (
    MirrorPreference,
    is_allowed_mirror_origin,
    response_origin,
)
from miramedia.indexers.models import IndexerSite

_MIRRORS = ("https://a.example", "https://b.example", "https://c.example")


def test_construction_preserves_first_occurrence_deduping() -> None:
    pref = MirrorPreference(
        [
            "https://a.example",
            "https://b.example",
            "https://a.example",
            "https://c.example",
            "https://b.example",
        ]
    )

    assert pref.ordered() == _MIRRORS


def test_construction_rejects_empty_mirror_list() -> None:
    with pytest.raises(ValueError, match="empty"):
        MirrorPreference([])


def test_ordered_returns_initial_order_before_success() -> None:
    pref = MirrorPreference(_MIRRORS)

    assert pref.ordered() == _MIRRORS


def test_mark_success_moves_known_mirror_to_front_preserving_others() -> None:
    pref = MirrorPreference(_MIRRORS)

    pref.mark_success("https://c.example")

    assert pref.ordered() == (
        "https://c.example",
        "https://a.example",
        "https://b.example",
    )


def test_mark_success_is_idempotent_for_current_preference() -> None:
    pref = MirrorPreference(_MIRRORS)

    pref.mark_success("https://b.example")
    first_snapshot = pref.ordered()
    pref.mark_success("https://b.example")

    assert (
        pref.ordered()
        == first_snapshot
        == (
            "https://b.example",
            "https://a.example",
            "https://c.example",
        )
    )


def test_mark_success_ignores_unknown_mirror() -> None:
    pref = MirrorPreference(_MIRRORS)

    pref.mark_success("https://evil.example")

    assert pref.ordered() == _MIRRORS


@pytest.mark.parametrize("mirrors", [_MIRRORS, ("solo.example",)])
def test_every_ordered_snapshot_contains_each_mirror_exactly_once(
    mirrors: Iterable[str],
) -> None:
    pref = MirrorPreference(mirrors)
    expected = tuple(dict.fromkeys(mirrors))

    for mirror in expected:
        pref.mark_success(mirror)
        snapshot = pref.ordered()
        assert len(snapshot) == len(expected)
        assert set(snapshot) == set(expected)
        assert len(set(snapshot)) == len(snapshot)


def test_concurrent_ordered_and_mark_success_never_corrupts_snapshots() -> None:
    pref = MirrorPreference(_MIRRORS)
    worker_count = 8
    iterations = 200
    start_barrier = threading.Barrier(worker_count)
    snapshots: list[tuple[str, ...]] = []
    errors: list[str] = []
    lock = threading.Lock()

    def worker(mirror: str) -> None:
        try:
            start_barrier.wait(timeout=5)
            for _ in range(iterations):
                with lock:
                    snapshots.append(pref.ordered())
                pref.mark_success(mirror)
        except Exception as exc:  # pragma: no cover - surfaced via errors list
            errors.append(f"{mirror}: {exc!r}")

    threads = [
        threading.Thread(
            target=worker,
            args=(mirror,),
            name=f"mirror-pref-{index}",
        )
        for index, mirror in enumerate(_MIRRORS * 2 + _MIRRORS[:2])  # 8 workers
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), f"{thread.name} did not finish"

    assert errors == []

    for snapshot in snapshots:
        assert len(snapshot) == len(_MIRRORS)
        assert set(snapshot) == set(_MIRRORS)
        assert snapshot[0] in _MIRRORS

    pref.mark_success("https://b.example")
    assert pref.ordered()[0] == "https://b.example"


@pytest.mark.parametrize(
    ("origin", "mirrors", "expected"),
    [
        ("https://a.example", _MIRRORS, True),
        ("http://a.example", _MIRRORS, False),
        ("https://evil.example", _MIRRORS, False),
        ("https://a.example/", ("https://a.example/",), True),
        ("https://a.example", ("https://a.example:443",), True),
        ("https://a.example:443", ("https://a.example/",), True),
        ("https://a.example:8443", ("https://a.example:8443",), True),
        ("https://a.example:8443", ("https://a.example",), False),
        ("https://[2001:db8::1]", ("https://[2001:DB8::1]:443",), True),
        ("https://a.example:bad", ("https://a.example:bad",), False),
        ("https://a.example", ("https://a.example:bad",), False),
        ("https://a.example", ("https://A.Example",), True),
        ("https://A.EXAMPLE", ("https://a.example",), True),
    ],
)
def test_is_allowed_mirror_origin(
    origin: str,
    mirrors: tuple[str, ...],
    expected: bool,
) -> None:
    assert is_allowed_mirror_origin(origin, mirrors) is expected


@pytest.mark.parametrize(
    ("response", "fallback", "expected"),
    [
        (
            type("Response", (), {"url": "https://a.example/path?q=x"})(),
            "https://b.example/",
            "https://a.example",
        ),
        (
            type("Response", (), {"url": "https://a.example:8443/path"})(),
            "https://b.example/",
            "https://a.example:8443",
        ),
        (
            type("Response", (), {"url": ""})(),
            "https://b.example/",
            "https://b.example",
        ),
        (object(), "https://b.example/", "https://b.example"),
    ],
)
def test_response_origin(response: object, fallback: str, expected: str) -> None:
    assert response_origin(response, fallback) == expected


class _SiteSession:
    """Records added sites; ``refresh`` fills the database defaults."""

    def __init__(self) -> None:
        self.added: list[IndexerSite] = []

    def add(self, site: IndexerSite) -> None:
        self.added.append(site)

    async def commit(self) -> None:
        return None

    async def refresh(self, site: IndexerSite) -> None:
        site.is_preloaded = False
        site.created_at = site.updated_at = datetime.now(UTC)


@pytest.mark.parametrize(
    ("site_type", "url", "available_urls", "expected_status"),
    [
        ("native", "http://nyaa.example", [], 400),
        ("native", "https://nyaa.example/path", [], 400),
        ("native", "https://nyaa.example", ["http://other.example"], 400),
        ("native", "https://nyaa.example", ["https://other.example"], 201),
        ("torznab", "http://prowlarr.lan:9696/1/api", [], 201),
    ],
)
def test_create_site_applies_the_mirror_rules_to_native_sites(
    override_dependency: Callable[[Callable, object], None],
    site_type: str,
    url: str,
    available_urls: list[str],
    expected_status: int,
) -> None:
    from miramedia.auth.users import current_superuser
    from miramedia.database import get_session
    from miramedia.main import app

    session = _SiteSession()
    override_dependency(get_session, lambda: session)
    override_dependency(current_superuser, lambda: SimpleNamespace(is_superuser=True))

    response = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/indexers/sites",
        json={
            "name": "nyaa",
            "site_type": site_type,
            "url": url,
            "available_urls": available_urls,
        },
    )

    assert response.status_code == expected_status, response.text
    assert len(session.added) == (1 if expected_status == 201 else 0)
    if expected_status == 201:
        assert response.json()["available_urls"] == [url, *available_urls]
