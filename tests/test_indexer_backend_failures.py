"""One bad indexer, a wrong capability, or a dead mirror must not hide results."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from requests import HTTPError, Response

from miramedia.cloudflare.bypass import CloudflareBypass
from miramedia.cloudflare.config import CloudflareConfig, RemoteSolverConfig
from miramedia.indexers.backends import native
from miramedia.indexers.backends.jackett import Jackett
from miramedia.indexers.backends.prowlarr import Prowlarr
from miramedia.indexers.mirror_state import MirrorRuleError
from miramedia.indexers.mirrors import MirrorHealthRegistry
from miramedia.indexers.models import IndexerSite
from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.schemas import (
    IndexerQueryResult,
    IndexerSiteRead,
    IndexerSiteUpdate,
)
from miramedia.indexers.sites.torznab_site import TorznabSite, TorznabSiteConfig

_RSS = """\
<rss xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel><item>
<title>Found</title><size>10</size>
<enclosure url="http://example.com/a" type="application/x-bittorrent"/>
</item></channel></rss>
"""


def _found(name: str) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=name, download_url="x", flags=[], size=1, usenet=False, indexer=name
    )


def _prowlarr_indexer(indexer_id: int, name: str, **extra: object) -> dict:
    return {
        "id": indexer_id,
        "name": name,
        "capabilities": {"tvSearchParams": ["q"]},
        **extra,
    }


def test_prowlarr_keeps_the_results_of_the_other_indexers() -> None:
    backend = Prowlarr()
    indexers = backend._parse_indexer_list(
        [
            _prowlarr_indexer(1, "good"),
            _prowlarr_indexer(2, "bad"),
            _prowlarr_indexer(3, "off", enable=False),
            {"id": 4, "name": "without capabilities"},
        ]
    )
    backend._get_indexers = lambda: indexers  # type: ignore[method-assign]
    asked: list[str] = []

    def search(indexer: SimpleNamespace, **_: object) -> list:
        asked.append(indexer.name)
        if indexer.name == "bad":
            raise HTTPError
        return [_found(indexer.name)]

    backend._newznab_search = search  # type: ignore[method-assign]
    assert [r.title for r in backend.search("x", is_tv=True)] == ["good"]
    assert sorted(asked) == ["bad", "good"]


def test_prowlarr_error_status_is_a_failure() -> None:
    response = Response()
    response.status_code = 401
    with patch("miramedia.indexers.backends.prowlarr.Session") as session:
        session.return_value.__enter__.return_value.get.return_value = response
        with pytest.raises(HTTPError):
            Prowlarr()._call_prowlarr_api("/indexer")


_CAPS = '<caps><searching><tv-search available="yes" supportedParams="{tv}"/>{movie}</searching></caps>'


@pytest.mark.parametrize(
    ("caps", "params", "expected"),
    [
        (
            _CAPS.format(tv="q,imdbid", movie=""),
            {"t": "tvsearch", "q": "x", "imdbid": "tt1"},
            {"imdbid": "tt1"},
        ),
        (
            _CAPS.format(tv="q,tmdbid", movie=""),
            {"t": "tvsearch", "q": "x", "imdbid": "tt1"},
            {"q": "x"},
        ),
        (
            _CAPS.format(
                tv="q,tmdbid",
                movie='<movie-search available="yes" supportedParams="q"/>',
            ),
            {"t": "movie", "q": "x", "tmdbid": 5},
            {"q": "x"},
        ),
    ],
)
def test_jackett_uses_the_ids_that_the_indexer_supports(
    caps: str, params: dict, expected: dict
) -> None:
    session = MagicMock()
    session.get.return_value = SimpleNamespace(status_code=200, text=caps)
    query = Jackett()._Jackett__get_optimal_query_parameters("x", session, params)
    assert {k: v for k, v in query.items() if k not in ("apikey", "t")} == expected


def test_custom_torznab_site_tries_its_next_mirror() -> None:
    site = TorznabSite(
        config=TorznabSiteConfig(
            name="mine", url="http://a.example/api/", mirror_urls=("http://b.example",)
        )
    )
    asked: list[str] = []

    def fetch(url: str, **_: object) -> str:
        asked.append(url)
        return "<html>not xml" if "a.example" in url else _RSS

    site._fetch = fetch  # type: ignore[method-assign]
    assert [r.title for r in site.search("x", "tv")] == ["Found"]
    assert asked == ["http://a.example/api/", "http://b.example"]


def test_failing_mirror_goes_last_until_it_works_again() -> None:
    health = MirrorHealthRegistry()
    for _ in range(2):
        health.record_failure("s", "a")
    assert health.demoted_last("s", ("a", "b")) == ("a", "b")
    health.record_failure("s", "a")
    assert health.demoted_last("s", ("a", "b")) == ("b", "a")
    assert health.demoted_last("other", ("a", "b")) == ("a", "b")
    health.record_success("s", "a")
    assert health.demoted_last("s", ("a", "b")) == ("a", "b")
    assert health.get("s", "a").consecutive_failures == 0


def _built_in() -> IndexerSite:
    url = "https://nyaa.si"
    return IndexerSite(
        id=uuid4(),
        name="nyaa",
        site_type="native",
        url=url,
        available_urls=[url],
        mirrors=[{"url": url, "enabled": True, "source": "seeded"}],
        api_key="",
        supports_tv=True,
        supports_movies=True,
        categories_tv="",
        categories_movies="",
        cloudflare_protected=False,
        enabled=True,
        is_preloaded=True,
        priority=100,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


def _update(site: IndexerSite, data: IndexerSiteUpdate) -> None:
    db = SimpleNamespace(
        get=AsyncMock(return_value=site), commit=AsyncMock(), refresh=AsyncMock()
    )
    asyncio.run(IndexerRepository(db).update_site(site.id, data))


def test_class_values_of_a_built_in_site_cannot_change() -> None:
    site = _built_in()
    _update(site, IndexerSiteUpdate(name="nyaa", supports_tv=True, priority=5))
    assert site.priority == 5
    for data in (
        IndexerSiteUpdate(name="renamed"),
        IndexerSiteUpdate(supports_movies=False),
        IndexerSiteUpdate(cloudflare_protected=True),
    ):
        with pytest.raises(MirrorRuleError, match="fixed value"):
            _update(site, data)
    assert site.name == "nyaa"


def test_native_backend_is_built_again_after_a_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = MagicMock(side_effect=lambda **_: SimpleNamespace(_loop=None))
    monkeypatch.setattr(native, "NativeIndexer", built)
    native.invalidate_native_indexer()
    site = IndexerSiteRead.model_validate(_built_in())
    first = native.get_native_indexer([site])
    tested = site.model_copy(update={"last_test_at": datetime.now(UTC)})
    assert native.get_native_indexer([tested]) is first
    changed = site.model_copy(update={"priority": 1})
    assert native.get_native_indexer([changed]) is not first
    native.invalidate_native_indexer()


@pytest.mark.parametrize(
    "config",
    [
        CloudflareConfig(enabled=True, solver="typo"),
        CloudflareConfig(enabled=True, solver="remote"),
        CloudflareConfig(
            enabled=True,
            solver="remote",
            remote=RemoteSolverConfig(endpoint="http://host:port"),
        ),
    ],
)
def test_wrong_solver_settings_do_not_start_a_local_browser(
    config: CloudflareConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    bypass = CloudflareBypass(config)
    monkeypatch.setattr(
        bypass, "_ensure_worker_loop", MagicMock(side_effect=AssertionError)
    )
    messages: list[str] = []
    assert bypass.solve("https://x.example", progress=messages.append) is None
    assert messages
    assert bypass.warm().result() is None


def test_solver_change_applies_to_the_next_solve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = {"config": CloudflareConfig(enabled=False)}
    bypass = CloudflareBypass(lambda: live["config"])
    limits: list[float] = []

    def get_solver(_config: CloudflareConfig, timeout: float) -> SimpleNamespace:
        limits.append(timeout)
        return SimpleNamespace(solve=lambda *_: None)

    monkeypatch.setattr("miramedia.cloudflare.solvers.get_solver", get_solver)
    assert bypass.solve("https://x.example", timeout=7) is None
    assert limits == []
    live["config"] = CloudflareConfig(enabled=True, solver="byparr")
    bypass.solve("https://x.example", timeout=7)
    assert limits == [7]
