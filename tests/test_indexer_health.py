"""One outcome for a logical search, including all of its retries and aliases."""

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx2
import pytest

from miramedia.indexers.backends import native
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.service import IndexerService


def _hit():
    return IndexerQueryResult(
        title="Sintel",
        download_url="https://example.test/file",
        flags=[],
        size=30,
        usenet=False,
        indexer="D",
    )


def test_internal_type_error_must_not_repeat_request():
    requests = []

    def search(query, is_tv, on_site_result=None):
        requests.append(query)
        assert is_tv is False
        assert on_site_result is None
        raise TypeError

    with pytest.raises(TypeError):
        IndexerService._invoke_indexer_search(
            SimpleNamespace(search=search), "q", False, None
        )
    assert requests == ["q"]


def test_legacy_backend_yields_once():
    calls = []
    found = [_hit()]
    result = IndexerService._invoke_indexer_search(
        SimpleNamespace(
            search=lambda query, is_tv: found if query and not is_tv else []
        ),
        "q",
        False,
        lambda _, rows: calls.append(rows),
    )
    assert result == found
    assert calls == [found]


def test_mixed_outcomes_and_late_completion(monkeypatch):
    from miramedia.indexers import health
    from miramedia.indexers.contracts import inspect_body

    terminal = []
    callbacks = []
    owner = threading.get_ident()
    ready = threading.Event()

    def receive(site, rows):
        assert threading.get_ident() == owner
        callbacks.append((site, len(rows)))

    def delay(*_args):
        ready.wait(2)
        return [_hit()]

    def parse(xml):
        report = inspect_body("tokyotosho", xml)
        health.note_report(report)
        return []

    async def run():
        idx = native.NativeIndexer([])
        idx._fanout_timeout = 0.12
        idx.max_workers = 4
        idx.sites = [
            SimpleNamespace(
                name=name,
                site_id=uuid4(),
                search=fn,
                supports_movies=True,
                url="https://example.test",
                priority=42,
                config_revision=1,
            )
            for name, fn in [
                ("A", lambda *_args: parse("<rss><channel/></rss>")),
                ("B", lambda *_args: parse("<html>Error</html>")),
                ("C", delay),
                ("D", lambda *_args: [_hit()]),
            ]
        ]
        monkeypatch.setattr(
            health,
            "emit",
            lambda name, outcome: terminal.append((name, outcome.reason)),
        )
        results = await idx.search_variants(
            "search", ["Sintel"], {"is_tv": False}, receive
        )
        ready.set()
        await asyncio.sleep(0.01)
        assert [row.title for row in results] == ["Sintel"]
        assert results[0].source_site_id == idx.sites[-1].site_id
        assert results[0].source_priority == 42

    asyncio.run(run())
    assert sorted(terminal) == [
        ("A", "empty"),
        ("B", "drift"),
        ("C", "timeout"),
        ("D", "results"),
    ]
    assert sorted(callbacks) == [("A", 0), ("B", 0), ("C", 0), ("D", 1)]


def test_backoff_and_retry_after():
    from miramedia.indexers.health import next_hold

    assert [next_hold(n, None) for n in range(1, 7)] == [0, 0, 60, 120, 240, 480]
    assert next_hold(1, 600) == 600
    assert next_hold(20, None) == 1800


@pytest.mark.parametrize(
    ("code", "headers", "reason"),
    [
        (403, {}, "denied"),
        (401, {}, "authentication"),
        (429, {"Retry-After": "610"}, "rate_limit"),
        (200, {"cf-mitigated": "challenge"}, "challenge"),
        (503, {}, "upstream"),
    ],
)
def test_access_before_parsing_and_collector_resets(code, headers, reason):
    from miramedia.indexers import health

    with health.collect() as parent:
        with health.collect() as child:
            health.note_response(httpx2.Response(code, headers=headers))
        assert child.reason == reason
        if code == 429:
            assert child.retry_after == 610
        assert parent.reason is None
    assert health.current() is None


def test_revision_expiry_and_concurrent_recovery():
    from miramedia.indexers import health
    from miramedia.indexers.models import IndexerSiteHealth

    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = IndexerSiteHealth(site_id=uuid4(), operation="search", revision=1)

    def start(at=now, manual=False):
        return health.claim(row, [row], now=at, timeout=30, limit=2, manual=manual)

    first = start()
    second = start()
    assert start().reason == "saturated"
    assert health.finish(row, second, "denied", now=now)
    assert not health.finish(row, first, "empty", now=now)
    assert row.consecutive_failures == 1
    assert start().reason == "cooldown"
    assert row.next_allowed_at == now + timedelta(minutes=15)
    later = row.next_allowed_at
    assert later is not None
    probe = start(later)
    assert start(later).reason == "saturated"
    assert health.finish(row, probe, "empty", now=later)
    assert row.consecutive_failures == 0
    expired = start(later)
    assert not health.finish(row, expired, "timeout", now=later + timedelta(minutes=2))
    row.revision = 2
    assert not health.finish(row, expired, "timeout", now=later)


def test_manual_test_cannot_bypass_rate_limit_even_after_restart():
    from copy import deepcopy

    from miramedia.indexers import health
    from miramedia.indexers.models import IndexerSiteHealth

    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = IndexerSiteHealth(site_id=uuid4(), operation="search", revision=3)
    feed = IndexerSiteHealth(site_id=row.site_id, operation="latest", revision=3)
    lease = health.claim(row, [row], now=now, timeout=2, limit=2)
    assert health.finish(row, lease, "rate_limit", now=now, retry_after=7200)
    restarted = deepcopy(row)
    for target in [feed, restarted]:
        held = health.claim(
            target,
            [restarted, feed],
            now=now + timedelta(minutes=5),
            timeout=2,
            limit=2,
            manual=True,
        )
        assert held.reason == "rate_limit"
        assert held.until == now + timedelta(hours=2)
    probe = health.claim(
        restarted, [restarted, feed], now=now + timedelta(hours=2), timeout=2, limit=2
    )
    assert probe.reason is None
    assert not health.finish(
        restarted, probe, "cancelled", now=now + timedelta(hours=2)
    )
    assert not restarted.leases
    assert restarted.consecutive_failures == 1


def test_drift_deduplicates_recovers_and_keeps_last_verified_baseline():
    from miramedia.indexers import health
    from miramedia.indexers.contracts import inspect_body
    from miramedia.indexers.models import IndexerSiteHealth

    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = IndexerSiteHealth(site_id=uuid4(), operation="search", revision=1)
    good = inspect_body(
        "yts",
        {
            "status": "ok",
            "data": {
                "movies": [
                    {
                        "title": "Offline",
                        "torrents": [{"size_bytes": 30, "hash": "a" * 40}],
                    }
                ]
            },
        },
    )
    bad = inspect_body("yts", {"status": "error", "text": "secret"})

    def event(reason, report=None):
        lease = health.claim(row, [row], now=now, timeout=30, limit=2)
        assert health.finish(row, lease, reason, report=report, now=now)
        return lease

    event("results", good)
    first = event("drift", bad)
    assert not health.finish(row, first, "drift", now=now, report=bad)
    assert row.mismatch_count == 1
    assert row.baseline == good.model_dump(mode="json")
    event("drift", bad)
    assert row.mismatch_count == 2
    assert row.first_failure_at == now
    now += timedelta(minutes=2)
    event("results", good)
    assert row.mismatch_count == 0
    assert row.recovered_at == now
    assert row.previous_reason == "drift"
    assert row.first_failure_at is None
    event("challenge")
    assert row.mismatch_count == 0
    assert "secret" not in str(row.report)


def test_cancelled_owner_does_not_publish_late_result(monkeypatch):
    from miramedia.indexers import health
    from miramedia.indexers.sites.yts import YtsSite

    events = []
    callbacks = []
    unlock = threading.Event()

    async def run():
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        released = asyncio.Event()
        stopped = []

        async def complete(_lease, event):
            assert event.reason == "cancelled"
            released.set()
            return False

        monkeypatch.setattr(health, "complete", complete)

        def delay(*_args):
            loop.call_soon_threadsafe(started.set)
            unlock.wait(1)
            stopped.append(health.stopped())
            return [_hit()]

        site = YtsSite()
        site.site_id = uuid4()
        monkeypatch.setattr(site, "search", delay)
        idx = native.NativeIndexer([])
        idx.sites = [site]
        monkeypatch.setattr(
            health, "emit", lambda _name, item: events.append(item.reason)
        )
        task = asyncio.create_task(
            idx.search_variants(
                "search",
                ["Film"],
                {"is_tv": False},
                lambda _, items: callbacks.append(items),
                flights={},
            )
        )
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not released.is_set()
        unlock.set()
        await asyncio.wait_for(released.wait(), 1)
        assert stopped == [True]

    asyncio.run(run())
    assert events == ["cancelled"]
    assert callbacks == []


def test_share_only_the_same_media_id_and_authorized_request(monkeypatch):
    from miramedia.indexers.sites.yts import YtsSite

    reads = []
    gate = threading.Event()

    async def run():
        site = YtsSite()
        site.site_id = uuid4()

        def fetch(query, movie):
            reads.append((movie.id, query))
            gate.wait(1)
            return [_hit()]

        monkeypatch.setattr(site, "search_movie", fetch)
        idx = native.NativeIndexer([])
        idx.sites = [site]
        one = SimpleNamespace(id=uuid4())
        two = SimpleNamespace(id=uuid4())
        scope = {}

        def search(movie, authorized):
            return idx.search_variants(
                "search_movie", ["Film"], {"movie": movie}, flights=authorized
            )

        group = asyncio.gather(
            search(one, scope), search(one, scope), search(two, scope), search(one, {})
        )
        await asyncio.sleep(0.02)
        gate.set()
        results = await group
        assert len({batch[0].id for batch in results}) == 4
        assert not scope
        assert reads.count((one.id, "Film")) == 2
        assert reads.count((two.id, "Film")) == 1

    asyncio.run(run())


def test_slow_workers_do_not_get_another_slot_for_each_alias(monkeypatch):
    from miramedia.indexers import health
    from miramedia.indexers.sites.yts import YtsSite

    site = YtsSite()
    site.site_id = uuid4()
    calls = []

    def timeout(query, _category):
        calls.append(query)
        raise TimeoutError

    monkeypatch.setattr(site, "search", timeout)
    events = []
    monkeypatch.setattr(
        health, "emit", lambda name, event: events.append((name, event.reason))
    )
    idx = native.NativeIndexer([])
    idx.sites = [site]
    assert not asyncio.run(
        idx.search_variants("search", ["First", "Second"], {"is_tv": False})
    )
    assert calls == ["First", "Second"]
    assert events == [("yts", "timeout")]


def _slugs():
    from miramedia.indexers.sites import get_preloaded_sites

    return sorted(get_preloaded_sites())


@pytest.mark.parametrize("slug", _slugs())
def test_all_native_adapters_report_one_injected_timeout(slug, monkeypatch):
    from miramedia.indexers import health
    from miramedia.indexers.sites import get_preloaded_sites

    def timeout(*_args, **_kwargs):
        msg = "injected timeout"
        raise httpx2.ReadTimeout(msg)

    monkeypatch.setattr(httpx2.Client, "stream", timeout)
    monkeypatch.setattr(
        "miramedia.indexers.http_retry._wait", lambda *_args, **_kw: True
    )
    site = get_preloaded_sites()[slug]()
    site.site_id = uuid4()
    idx = native.NativeIndexer([])
    idx.sites = [site]
    events = []
    monkeypatch.setattr(
        health, "emit", lambda name, event: events.append((name, event.reason))
    )
    assert not asyncio.run(
        idx.search_variants("search", ["Sintel"], {"is_tv": site.supports_tv})
    )
    assert events == [(slug, "timeout")]


@pytest.mark.parametrize("first", [[], [_hit()]])
@pytest.mark.parametrize(
    "reason", ["denied", "rate_limit", "authentication", "challenge"]
)
def test_access_failure_overrides_prior_alias_and_stops_requests(first, reason):
    import time

    from miramedia.indexers import health
    from miramedia.indexers.backends.site_search import _read

    calls = []

    def search(query, _category):
        calls.append(query)
        if query == "first":
            return first
        health.note_failure(reason)
        return []

    site = SimpleNamespace(
        site_id=uuid4(), config_revision=1, search=search, priority=1, name="example"
    )
    rows, event = _read(
        site,
        "search",
        ["first", "second", "third"],
        {},
        health.Lease(site.site_id, "search", 1),
        time.monotonic() + 1,
    )
    assert rows == first
    assert event.reason == reason
    assert event.result_count == len(rows)
    assert calls == ["first", "second"]


def test_failed_lease_check_prevents_callback_rows(monkeypatch):
    from miramedia.indexers import health
    from miramedia.indexers.sites.yts import YtsSite

    async def unavailable(*_args, **_kwargs):
        raise OSError

    idx = native.NativeIndexer([])
    site = YtsSite()
    site.site_id = uuid4()
    idx.sites = [site]
    monkeypatch.setattr(site, "search", lambda *_: [_hit()])
    monkeypatch.setattr(health, "complete", unavailable)
    calls = []
    rows = asyncio.run(
        idx.search_variants(
            "search",
            ["Film"],
            {"is_tv": False},
            lambda _name, items: calls.append(items),
        )
    )
    assert not rows
    assert calls == [[]]


def test_detail_reads_stop_at_first_denial():
    from miramedia.indexers import health
    from miramedia.indexers.sites.x1337 import X1337Site

    reads = []

    def detail(item):
        reads.append(item)
        health.note_failure("denied")
        return

    with health.collect() as attempt:
        assert X1337Site()._map_bounded(detail, [1, 2, 3]) == [None, None, None]
    assert reads == [1]
    assert attempt.reason == "denied"


def test_large_rate_limit_is_observed_before_reading_any_payload():
    from miramedia.indexers import health
    from miramedia.indexers.contracts import InvalidResponseError
    from miramedia.indexers.http_retry import indexer_get

    class NoBody(httpx2.SyncByteStream):
        def __iter__(self):
            pytest.fail("the error body was read")

    def limit(_request):
        return httpx2.Response(429, headers={"Retry-After": "600"}, stream=NoBody())

    url = "https://rate.example/test"
    with (
        httpx2.Client(transport=httpx2.MockTransport(limit)) as client,
        health.collect() as attempt,
        pytest.raises(InvalidResponseError),
    ):
        indexer_get(client, url)
    assert (attempt.reason, attempt.retry_after, attempt.limited_origin) == (
        "rate_limit",
        600,
        health.origin_key(url),
    )


def test_capabilities_success_does_not_repair_a_broken_rss():
    from miramedia.indexers import health
    from miramedia.indexers.contracts import inspect_body
    from miramedia.indexers.models import IndexerSiteHealth

    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = IndexerSiteHealth(site_id=uuid4(), operation="search", revision=1)
    bad = inspect_body("torznab", "<html>error</html>")
    caps = inspect_body(
        "torznab",
        '<caps><searching><search available="yes"/></searching></caps>',
        caps=True,
    )
    for _ in range(2):
        lease = health.claim(row, [row], now=now, timeout=1, limit=2)
        health.finish(row, lease, "drift", now=now, report=bad)
    lease = health.claim(row, [row], now=now, timeout=1, limit=2, manual=True)
    assert health.finish(row, lease, "tested", now=now, report=caps)
    assert row.last_test_success_at == now
    assert (row.consecutive_failures, row.mismatch_count, row.last_reason) == (
        2,
        2,
        "drift",
    )
    assert row.report == bad.model_dump(mode="json")
    assert not row.recovered_at


def test_capabilities_success_keeps_a_search_hold_without_an_rss_report():
    from miramedia.indexers import health
    from miramedia.indexers.contracts import inspect_body
    from miramedia.indexers.models import IndexerSiteHealth

    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = IndexerSiteHealth(site_id=uuid4(), operation="search", revision=1)
    search = health.claim(row, [row], now=now, timeout=1, limit=2)
    assert health.finish(row, search, "authentication", now=now)
    caps = inspect_body(
        "torznab",
        '<caps><searching><search available="yes"/></searching></caps>',
        caps=True,
    )
    test = health.claim(row, [row], now=now, timeout=1, limit=2, manual=True)
    assert health.finish(row, test, "tested", now=now, report=caps)
    assert row.last_test_success_at == now
    assert row.last_reason == "authentication"
    assert row.consecutive_failures == 1
    assert row.next_allowed_at == now + timedelta(minutes=15)
    assert health.claim(row, [row], now=now, timeout=1, limit=2).reason == "cooldown"


def test_new_parser_must_be_reviewed_before_replacing_a_baseline():
    from miramedia.indexers import health
    from miramedia.indexers.contracts import inspect_body
    from miramedia.indexers.models import IndexerSiteHealth

    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = IndexerSiteHealth(site_id=uuid4(), operation="search", revision=1)
    old = inspect_body(
        "yts",
        {
            "status": "ok",
            "data": {
                "movies": [
                    {
                        "title": "Offline",
                        "torrents": [{"size_bytes": 30, "hash": "a" * 40}],
                    }
                ]
            },
        },
    )
    new = old.model_copy(update={"parser_revision": 2})
    for report, manual in [(old, False), (new, False), (new, True)]:
        lease = health.claim(row, [row], now=now, timeout=2, limit=2, manual=manual)
        assert health.finish(
            row, lease, "tested" if manual else "results", now=now, report=report
        )
        assert row.baseline["parser_revision"] == 1
        assert row.report["parser_revision"] == report.parser_revision

    review_id = health.baseline_review_id(row)
    assert review_id
    assert not health.review_baseline(row, "old-review")
    row.completed += 1
    assert not health.review_baseline(row, review_id)
    assert health.review_baseline(row, health.baseline_review_id(row))
    assert row.baseline["parser_revision"] == 2
    assert health.baseline_review_id(row) is None


def test_list_includes_effective_hold_for_new_site_in_one_query():
    from sqlalchemy.dialects import postgresql

    from miramedia.indexers import health
    from miramedia.indexers.schemas import IndexerSiteRead

    sites = [
        IndexerSiteRead.model_construct(
            id=uuid4(),
            url="https://feed.test/secret",
            available_urls=[],
            config_revision=5,
            health=[],
        )
        for _ in range(2)
    ]
    until = datetime(2027, 1, 1, tzinfo=UTC)

    class FakeDb:
        reads = 0

        async def execute(self, statement):
            self.reads += 1
            compiled = statement.compile(dialect=postgresql.dialect())
            assert "indexer_origin_limit" in str(compiled)
            assert "indexer_site_health" in str(compiled)
            assert "secret" not in str(compiled.params)
            return [
                (sites[0].id, until, None),
                (sites[1].id, until, SimpleNamespace(revision=4)),
            ]

    db = FakeDb()
    asyncio.run(health.attach_health(db, sites))
    assert db.reads == 1
    for site in sites:
        assert len(site.health) == 1
        assert site.health[0].rate_limited_until == until
        assert site.health[0].last_reason == "rate_limit"


def test_eztv_does_not_reuse_cached_results_for_other_settings_or_recovery(monkeypatch):
    from miramedia.indexers import health
    from miramedia.indexers.sites.eztv import EztvSite

    site = EztvSite()
    site.site_id = uuid4()
    attempts = []

    def read(*_args, **_kwargs):
        attempts.append(site.site_id)
        return [{"index": len(attempts)}]

    monkeypatch.setattr(site, "_fetch_rows", read)

    def page(**kw):
        with health.collect(**kw) as attempt:
            value = site._fetch_show_page("000999", 1, deadline=1)
            return value[0]["index"], attempt.cached

    assert page() == (1, False)
    assert page() == (1, True)
    site.config_revision += 1
    assert page() == (2, False)
    site.site_id = uuid4()
    assert page() == (3, False)
    assert page(refresh=True) == (4, False)


def test_concurrent_reads_publish_each_valid_result_without_clearing_newer_failures():
    from miramedia.indexers import health
    from miramedia.indexers.models import IndexerSiteHealth

    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = IndexerSiteHealth(site_id=uuid4(), operation="search", revision=1)
    first, second = (
        health.claim(row, [row], now=now, timeout=10, limit=2) for _ in range(2)
    )
    assert health.finish(row, second, "denied", now=now)
    assert health.finish(row, first, "results", now=now)
    assert row.last_reason == "denied"
    assert row.consecutive_failures == 1
    assert row.next_allowed_at == now + timedelta(minutes=15)
    assert not health.finish(row, first, "results", now=now)


def test_concurrent_failures_each_count_once_across_completion_orders():
    from miramedia.indexers import health
    from miramedia.indexers.models import IndexerSiteHealth

    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = IndexerSiteHealth(site_id=uuid4(), operation="search", revision=1)
    first, second = (
        health.claim(row, [row], now=now, timeout=10, limit=2) for _ in range(2)
    )
    assert health.finish(row, second, "upstream", now=now)
    assert health.finish(row, first, "timeout", now=now)
    assert not health.finish(row, first, "timeout", now=now)
    assert row.consecutive_failures == 2
    assert row.last_reason == "upstream"
    third = health.claim(row, [row], now=now, timeout=10, limit=2)
    assert health.finish(row, third, "timeout", now=now)
    assert row.next_allowed_at == now + timedelta(minutes=1)
