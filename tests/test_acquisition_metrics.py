"""DB-free tests for bounded acquisition Prometheus metrics."""

from __future__ import annotations

import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from prometheus_client import REGISTRY

from miramedia.indexers.metrics import inc_mirror_failure, inc_site_search
from miramedia.indexers.sites import get_preloaded_sites
from miramedia.torrents.metrics import GATES, inc_screening_rejection


def _value(name: str, labels: dict[str, str]) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_site_search_labels_are_bounded_and_increment() -> None:
    assert "nyaa" in get_preloaded_sites()
    labels = {"site": "nyaa", "outcome": "results"}
    before = _value("indexer_site_searches_total", labels)
    inc_site_search("nyaa", "results")
    assert _value("indexer_site_searches_total", labels) - before == 1

    custom = {"site": "custom", "outcome": "empty"}
    before = _value("indexer_site_searches_total", custom)
    inc_site_search("My Private Tracker https://x.example", "empty")
    assert _value("indexer_site_searches_total", custom) - before == 1
    assert not any(
        sample.labels.get("site") == "My Private Tracker https://x.example"
        for family in REGISTRY.collect()
        if family.name == "indexer_site_searches"
        for sample in family.samples
    )
    before_outcomes = {
        outcome: _value(
            "indexer_site_searches_total", {"site": "custom", "outcome": outcome}
        )
        for outcome in ("results", "empty", "error", "timeout")
    }
    inc_site_search("another custom site", "new-outcome")
    assert {
        outcome: _value(
            "indexer_site_searches_total", {"site": "custom", "outcome": outcome}
        )
        for outcome in before_outcomes
    } == before_outcomes


def test_mirror_failure_increments_preloaded_site() -> None:
    before = _value("indexer_mirror_failures_total", {"site": "nyaa"})
    inc_mirror_failure("nyaa")
    assert _value("indexer_mirror_failures_total", {"site": "nyaa"}) - before == 1


def test_metrics_are_safe_when_counters_are_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.indexers.metrics as indexer_metrics
    import miramedia.torrents.metrics as torrent_metrics

    def broken(*_args: object, **_kwargs: object) -> None:
        message = "metric backend failed"
        raise RuntimeError(message)

    monkeypatch.setattr(indexer_metrics, "_get_counters", broken)
    monkeypatch.setattr(torrent_metrics, "_get_counters", broken)
    assert inc_site_search("nyaa", "empty") is None
    assert inc_mirror_failure("nyaa") is None
    assert inc_screening_rejection("preflight_title") is None


def test_native_search_records_results_empty_error_and_timeout() -> None:
    from miramedia.indexers.backends.native import NativeIndexer

    release = threading.Event()
    sites = [
        SimpleNamespace(name="with-results", site_id=None, search=lambda: [object()]),
        SimpleNamespace(name="without-results", site_id=None, search=list),
        SimpleNamespace(
            name="raises",
            site_id=None,
            search=lambda: (_ for _ in ()).throw(RuntimeError("failed")),
        ),
        SimpleNamespace(
            name="slow", site_id=None, search=lambda: (release.wait(), [])[1]
        ),
    ]
    indexer = NativeIndexer.__new__(NativeIndexer)
    indexer.max_workers = 4
    indexer._fanout_timeout = 0.02
    indexer._record_successes_threadsafe = lambda _ids: None
    try:
        before = {
            outcome: _value(
                "indexer_site_searches_total", {"site": "custom", "outcome": outcome}
            )
            for outcome in ("results", "empty", "error", "timeout")
        }
        results = indexer._search_parallel(sites, "search")
        assert len(results) == 1
        for outcome, old in before.items():
            assert (
                _value(
                    "indexer_site_searches_total",
                    {"site": "custom", "outcome": outcome},
                )
                - old
                == 1
            )
    finally:
        release.set()


def test_mirror_failover_counts_each_failed_mirror() -> None:
    from miramedia.indexers.sites.nyaa import NyaaSite

    site = NyaaSite()
    site.url = "https://a.example"
    site.mirror_urls = [site.url, "https://b.example"]
    before = _value("indexer_mirror_failures_total", {"site": "nyaa"})

    def fetch(url: str, params: dict | None = None) -> str:  # noqa: ARG001
        if "a.example" in url:
            message = "failed"
            raise RuntimeError(message)
        return "ok"

    assert site._fetch_over_mirrors("/", fetch=fetch) == "ok"
    assert _value("indexer_mirror_failures_total", {"site": "nyaa"}) - before == 1


def test_screening_rejection_gates_are_closed_and_counted() -> None:
    for gate in GATES:
        before = _value("torrent_screening_rejections_total", {"gate": gate})
        inc_screening_rejection(gate)
        assert (
            _value("torrent_screening_rejections_total", {"gate": gate}) - before == 1
        )

    before = sum(
        _value("torrent_screening_rejections_total", {"gate": gate}) for gate in GATES
    )
    inc_screening_rejection("unexpected_gate")
    assert (
        sum(
            _value("torrent_screening_rejections_total", {"gate": gate})
            for gate in GATES
        )
        == before
    )


def test_preflight_executable_title_rejection_is_counted() -> None:
    from miramedia.exceptions import NoVideoFilesError
    from miramedia.indexers.schemas import IndexerQueryResult
    from miramedia.torrents.service import TorrentService
    from tests.fakes.repositories import FakeTorrentRepository

    service = TorrentService(torrent_repository=FakeTorrentRepository())  # type: ignore[arg-type]
    result = IndexerQueryResult(
        title="Show S01E01 exe",
        download_url="magnet:?xt=urn:btih:" + "a" * 40,
        seeders=10,
        flags=[],
        size=100,
        usenet=False,
        age=1,
        indexer="test",
    )
    before = _value("torrent_screening_rejections_total", {"gate": "preflight_title"})
    with pytest.raises(NoVideoFilesError):
        __import__("asyncio").run(service._preflight_reject(result))
    assert (
        _value("torrent_screening_rejections_total", {"gate": "preflight_title"})
        - before
        == 1
    )


def test_concurrent_first_metric_access_registers_once() -> None:
    script = r"""
import threading
from concurrent.futures import ThreadPoolExecutor
from prometheus_client import REGISTRY
from miramedia.indexers.metrics import inc_site_search
barrier = threading.Barrier(24)
def hit(_):
    barrier.wait()
    inc_site_search("nyaa", "results")
with ThreadPoolExecutor(max_workers=24) as pool:
    list(pool.map(hit, range(24)))
assert REGISTRY.get_sample_value("indexer_site_searches_total", {"site":"nyaa", "outcome":"results"}) == 24
"""
    subprocess.run([sys.executable, "-c", script], check=True)  # noqa: S603


def test_missing_prometheus_dependency_is_a_noop() -> None:
    script = r"""
import builtins
original_import = builtins.__import__
def unavailable(name, *args, **kwargs):
    if name == "prometheus_client":
        raise ImportError("not installed")
    return original_import(name, *args, **kwargs)
builtins.__import__ = unavailable
from miramedia.indexers.metrics import inc_site_search
inc_site_search("nyaa", "results")
"""
    subprocess.run([sys.executable, "-c", script], check=True)  # noqa: S603
