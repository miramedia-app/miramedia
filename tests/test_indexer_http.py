"""Deterministic tests for native indexer HTTP retry policy."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import httpx2
import pytest
from curl_cffi.requests.cookies import Cookies

from miramedia.cloudflare.bypass import CloudflareBypass
from miramedia.cloudflare.config import CloudflareConfig
from miramedia.cloudflare.session import CloudflareSession
from miramedia.cloudflare.solvers import SolveResult
from miramedia.indexers.http_retry import (
    MAX_RETRY_AFTER,
    IndexerDeadlineError,
    backoff_delay,
    indexer_get,
    parse_retry_after,
    should_fast_fail_response,
)
from miramedia.indexers.sites import get_preloaded_sites
from miramedia.indexers.sites.eztv import EztvSite
from miramedia.indexers.sites.uindex import UindexSite
from miramedia.indexers.sites.x1337 import X1337Site

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "indexer_sites"


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text()


def _request(url: str = "https://example.test/path") -> httpx2.Request:
    return httpx2.Request("GET", url)


def _response(
    status_code: int,
    *,
    text: str = "",
    headers: dict[str, str] | None = None,
    url: str = "https://example.test/path",
) -> httpx2.Response:
    return httpx2.Response(
        status_code,
        text=text,
        headers=headers or {},
        request=_request(url),
    )


class TestParseRetryAfter:
    def test_delta_seconds(self) -> None:
        assert parse_retry_after("30") == 30.0

    def test_http_date(self) -> None:
        now = datetime(2026, 8, 9, 12, 0, 0, tzinfo=UTC)
        assert parse_retry_after("Wed, 09 Aug 2026 12:00:30 GMT", now=now) == 30.0

    def test_malformed_returns_none(self) -> None:
        assert parse_retry_after("not-a-date") is None
        assert parse_retry_after("") is None
        assert parse_retry_after(None) is None


class TestBackoffDelay:
    def test_full_jitter_bounded_by_cap(self) -> None:
        assert backoff_delay(10, 0.5, 2.0, rand=lambda: 1.0) == 2.0

    def test_retry_after_is_floor(self) -> None:
        assert backoff_delay(0, 0.5, 2.0, retry_after=5.0, rand=lambda: 0.0) == 5.0

    def test_retry_after_is_capped(self) -> None:
        delay = backoff_delay(0, 0.5, 2.0, retry_after=3600.0, rand=lambda: 0.5)
        assert delay == MAX_RETRY_AFTER


class TestIndexerGet:
    def test_success_without_retry(self) -> None:
        client = MagicMock()
        client.get.return_value = _response(200, text="ok")

        response = indexer_get(client, "https://example.test/path")

        assert response.status_code == 200
        client.get.assert_called_once()

    def test_retries_retryable_status_then_succeeds(self) -> None:
        client = MagicMock()
        client.get.side_effect = [
            _response(503, text="temporary"),
            _response(200, text="ok"),
        ]
        sleeps: list[float] = []

        response = indexer_get(
            client,
            "https://example.test/path",
            deadline=100.0,
            monotonic=lambda: 0.0,
            sleep=lambda seconds: sleeps.append(seconds),
            rand=lambda: 0.5,
        )

        assert response.status_code == 200
        assert client.get.call_count == 2
        assert len(sleeps) == 1
        assert sleeps[0] == pytest.approx(0.25)

    def test_does_not_retry_ordinary_4xx(self) -> None:
        client = MagicMock()
        client.get.return_value = _response(404, text="missing")

        response = indexer_get(client, "https://example.test/path")

        assert response.status_code == 404
        client.get.assert_called_once()

    def test_retries_transport_failure_once(self) -> None:
        client = MagicMock()
        client.get.side_effect = [
            httpx2.ConnectError("connection reset"),
            _response(200, text="ok"),
        ]
        sleeps: list[float] = []

        response = indexer_get(
            client,
            "https://example.test/path",
            deadline=100.0,
            monotonic=lambda: 0.0,
            sleep=lambda seconds: sleeps.append(seconds),
            rand=lambda: 0.5,
        )

        assert response.status_code == 200
        assert client.get.call_count == 2
        assert len(sleeps) == 1

    def test_honors_retry_after_seconds(self) -> None:
        client = MagicMock()
        client.get.side_effect = [
            _response(429, headers={"retry-after": "12"}),
            _response(200, text="ok"),
        ]
        sleeps: list[float] = []

        indexer_get(
            client,
            "https://example.test/path",
            deadline=100.0,
            monotonic=lambda: 0.0,
            sleep=lambda seconds: sleeps.append(seconds),
            rand=lambda: 0.0,
        )

        assert sleeps == [12.0]

    def test_does_not_retry_when_retry_after_exceeds_cap(self) -> None:
        client = MagicMock()
        client.get.return_value = _response(503, headers={"retry-after": "86400"})
        sleeps: list[float] = []

        response = indexer_get(
            client,
            "https://example.test/path",
            deadline=300.0,
            monotonic=lambda: 0.0,
            sleep=lambda seconds: sleeps.append(seconds),
            rand=lambda: 0.0,
        )

        assert response.status_code == 503
        client.get.assert_called_once()
        assert sleeps == []

    def test_clamps_retry_after_to_remaining_deadline(self) -> None:
        client = MagicMock()
        sleeps: list[float] = []
        clock = {"t": 0.0}
        responses = iter(
            [
                _response(429, headers={"retry-after": "30"}),
                _response(200, text="ok"),
            ]
        )

        def fake_get(*_args: Any, **_kwargs: Any) -> httpx2.Response:
            clock["t"] = 25.0
            return next(responses)

        client.get.side_effect = fake_get

        def monotonic() -> float:
            return clock["t"]

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)

        indexer_get(
            client,
            "https://example.test/path",
            deadline=30.0,
            monotonic=monotonic,
            sleep=sleep,
            rand=lambda: 0.0,
        )

        assert sleeps == [5.0]

    def test_malformed_retry_after_uses_jitter(self) -> None:
        client = MagicMock()
        client.get.side_effect = [
            _response(502, headers={"retry-after": "soon"}),
            _response(200, text="ok"),
        ]
        sleeps: list[float] = []

        indexer_get(
            client,
            "https://example.test/path",
            deadline=100.0,
            monotonic=lambda: 0.0,
            sleep=lambda seconds: sleeps.append(seconds),
            rand=lambda: 0.5,
        )

        assert sleeps == [pytest.approx(0.25)]

    def test_cloudflare_challenge_fast_fail_without_retry(self) -> None:
        client = MagicMock()
        challenge = _load_fixture("x1337_challenge.html")
        client.get.return_value = _response(
            403,
            text=challenge,
            headers={"server": "cloudflare"},
        )
        sleeps: list[float] = []

        response = indexer_get(
            client,
            "https://example.test/path",
            deadline=100.0,
            monotonic=lambda: 0.0,
            sleep=lambda seconds: sleeps.append(seconds),
        )

        assert should_fast_fail_response(response)
        client.get.assert_called_once()
        assert sleeps == []

    def test_cloudflare_503_server_fast_fail_without_retry(self) -> None:
        client = MagicMock()
        client.get.return_value = _response(
            503,
            text="blocked",
            headers={"server": "cloudflare"},
        )
        sleeps: list[float] = []

        response = indexer_get(
            client,
            "https://example.test/path",
            deadline=100.0,
            monotonic=lambda: 0.0,
            sleep=lambda seconds: sleeps.append(seconds),
        )

        assert should_fast_fail_response(response)
        client.get.assert_called_once()
        assert sleeps == []

    def test_deadline_exhausted_before_retry_wait(self) -> None:
        client = MagicMock()
        client.get.return_value = _response(503, text="temporary")
        times = iter([0.0, 0.0, 1.0])

        with pytest.raises(IndexerDeadlineError):
            indexer_get(
                client,
                "https://example.test/path",
                deadline=1.0,
                monotonic=lambda: next(times),
                sleep=lambda _seconds: None,
                rand=lambda: 0.0,
            )

        client.get.assert_called_once()

    def test_deadline_exhausted_before_second_request(self) -> None:
        client = MagicMock()
        client.get.return_value = _response(503, text="temporary")
        times = iter([0.0, 0.0, 2.0])

        with pytest.raises(IndexerDeadlineError):
            indexer_get(
                client,
                "https://example.test/path",
                deadline=1.0,
                monotonic=lambda: next(times),
                sleep=lambda _seconds: None,
                rand=lambda: 0.0,
            )

        client.get.assert_called_once()

    def test_at_most_one_retry_per_path(self) -> None:
        client = MagicMock()
        client.get.return_value = _response(504, text="still failing")

        response = indexer_get(
            client,
            "https://example.test/path",
            deadline=100.0,
            monotonic=lambda: 0.0,
            sleep=lambda _seconds: None,
            rand=lambda: 0.0,
        )

        assert response.status_code == 504
        assert client.get.call_count == 2


class TestX1337RetryMirrorIntegration:
    @staticmethod
    def _fake_response(**kwargs: Any) -> httpx2.Response:
        return _response(**kwargs)

    def test_503_retry_then_mirror_failover_stays_bounded(self) -> None:
        site = X1337Site(bypass=None, timeout=5)
        site.url = "https://mirror-a.example"
        site.available_urls = [
            "https://mirror-a.example",
            "https://mirror-b.example",
        ]
        site._mirror_pref = None
        html = _load_fixture("x1337.html")
        calls: list[str] = []

        def fake_get(
            _client: MagicMock,
            url: str,
            **_kwargs: Any,
        ) -> httpx2.Response:
            calls.append(url)
            if url.startswith("https://mirror-a.example"):
                if calls.count(url) == 1:
                    return self._fake_response(
                        status_code=503,
                        text="temporary",
                        url=url,
                    )
                return self._fake_response(status_code=404, text="gone", url=url)
            return self._fake_response(status_code=200, text=html, url=url)

        client = MagicMock()
        with (
            patch(
                "miramedia.indexers.sites.x1337._get_http_client",
                return_value=client,
            ),
            patch(
                "miramedia.indexers.sites.x1337.indexer_get",
                side_effect=fake_get,
            ),
            patch.object(site, "_fetch_magnet", return_value=(None, 36_500)),
        ):
            results, hard_error = site._search("show", "TV")

        assert hard_error is False
        assert results == []
        mirror_a_calls = [url for url in calls if url.startswith("https://mirror-a")]
        mirror_b_calls = [url for url in calls if url.startswith("https://mirror-b")]
        assert len(mirror_a_calls) <= 4
        assert len(mirror_b_calls) <= 2
        assert mirror_b_calls

    def test_challenge_skips_retry_and_moves_to_next_mirror(self) -> None:
        site = X1337Site(bypass=None, timeout=5)
        site.url = "https://mirror-a.example"
        site.available_urls = [
            "https://mirror-a.example",
            "https://mirror-b.example",
        ]
        site._mirror_pref = None
        challenge = _load_fixture("x1337_challenge.html")
        html = _load_fixture("x1337.html")
        calls: list[str] = []

        def fake_get(
            _client: MagicMock,
            url: str,
            **_kwargs: Any,
        ) -> httpx2.Response:
            calls.append(url)
            if url.startswith("https://mirror-a.example"):
                return self._fake_response(
                    status_code=403,
                    text=challenge,
                    headers={"server": "cloudflare"},
                    url=url,
                )
            return self._fake_response(status_code=200, text=html, url=url)

        client = MagicMock()
        with (
            patch(
                "miramedia.indexers.sites.x1337._get_http_client",
                return_value=client,
            ),
            patch(
                "miramedia.indexers.sites.x1337.indexer_get",
                side_effect=fake_get,
            ),
            patch.object(site, "_fetch_magnet", return_value=(None, 36_500)),
            patch.object(site, "_fetch_with_bypass") as bypass_fetch,
        ):
            results, hard_error = site._search("show", "TV")

        bypass_fetch.assert_not_called()
        assert hard_error is False
        assert results == []
        mirror_a_calls = [url for url in calls if url.startswith("https://mirror-a")]
        assert len(mirror_a_calls) == 1
        assert any(url.startswith("https://mirror-b") for url in calls)


_FIRST = "https://first.example"
_SECOND = "https://second.example"
_FOREIGN = "https://parked.example"


def _redirect(location: str) -> httpx2.Response:
    return httpx2.Response(302, headers={"location": location})


@pytest.fixture
def serve(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[[Callable[[httpx2.Request], httpx2.Response]], None]:
    """Route the shared indexer client to a local handler; redirects are real."""

    def _serve(handler: Callable[[httpx2.Request], httpx2.Response]) -> None:
        client = httpx2.Client(
            transport=httpx2.MockTransport(handler), follow_redirects=True
        )
        for module in ("base", "x1337"):
            monkeypatch.setattr(
                f"miramedia.indexers.sites.{module}._get_http_client", lambda: client
            )

    return _serve


class TestJsonRedirectOrigin:
    @staticmethod
    def _titles(*mirrors: str) -> list[str]:
        site = EztvSite()
        site.url = mirrors[0]
        site.mirror_urls = list(mirrors)
        return [r.title for r in site.search("show", "tv")]

    @staticmethod
    def _rows(title: str) -> httpx2.Response:
        return httpx2.Response(
            200, json={"torrents": [{"title": title, "hash": "ab" * 20}]}
        )

    def test_answer_from_another_domain_moves_to_the_next_mirror(self, serve) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.host == "first.example":
                return _redirect(f"{_FOREIGN}/api")
            if request.url.host == "second.example":
                return self._rows("Real Show")
            return self._rows("Fake Show")

        serve(handler)
        assert self._titles(_FIRST, _SECOND) == ["Real Show"]

    @pytest.mark.parametrize(
        ("mirrors", "location"),
        [
            pytest.param((_FIRST, _SECOND), f"{_SECOND}/api", id="other-mirror"),
            pytest.param((_FIRST,), "https://www.first.example/api", id="adds-www"),
            pytest.param(
                ("https://www.first.example",), f"{_FIRST}/api", id="drops-www"
            ),
            pytest.param(
                ("http://first.example",), f"{_FIRST}/api", id="legacy-http-upgrade"
            ),
            pytest.param((f"{_FIRST}/eztv",), f"{_FIRST}/api", id="legacy-path"),
        ],
    )
    def test_redirect_inside_the_tracker_still_works(
        self, serve, mirrors: tuple[str, ...], location: str
    ) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/api/get-torrents"):
                return _redirect(location)
            return self._rows("Real Show")

        serve(handler)
        assert self._titles(*mirrors) == ["Real Show"]

    @pytest.mark.parametrize(
        "location",
        [
            "http://first.example/api",
            "https://first.example:8443/api",
            "https://first.example.parked.example/api",
            "https://sub.first.example/api",
        ],
    )
    def test_lookalike_or_downgraded_origin_is_rejected(
        self, serve, location: str
    ) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path == "/api/get-torrents":
                return _redirect(location)
            return self._rows("Fake Show")

        serve(handler)
        assert self._titles(_FIRST) == []


class TestX1337RedirectOrigin:
    @staticmethod
    def _site(*mirrors: str) -> X1337Site:
        site = X1337Site(bypass=None, timeout=5)
        site.url = mirrors[0]
        site.mirror_urls = list(mirrors)
        return site

    def test_search_page_from_another_domain_moves_to_the_next_mirror(
        self, serve
    ) -> None:
        detail_hosts: set[str] = set()

        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.startswith("/torrent/"):
                detail_hosts.add(request.url.host)
                return httpx2.Response(
                    200, text=_load_fixture("x1337_detail_dated.html")
                )
            if request.url.host == "first.example":
                return _redirect(f"{_FOREIGN}/")
            return httpx2.Response(200, text=_load_fixture("x1337.html"))

        serve(handler)
        assert len(self._site(_FIRST, _SECOND).search("show", "tv")) == 3
        assert detail_hosts == {"second.example"}

    def test_trending_page_from_another_domain_gives_no_results(self, serve) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.startswith("/torrent/"):
                return httpx2.Response(
                    200, text=_load_fixture("x1337_detail_dated.html")
                )
            if request.url.host == "parked.example":
                return httpx2.Response(200, text=_load_fixture("x1337.html"))
            if request.url.path.startswith("/top-100"):
                return _redirect(f"{_FOREIGN}/")
            return httpx2.Response(500)

        serve(handler)
        assert self._site(_FIRST).search("show", "tv") == []

    def test_detail_page_from_another_domain_gives_no_magnet(self, serve) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.host == "parked.example":
                return httpx2.Response(
                    200, text=_load_fixture("x1337_detail_dated.html")
                )
            if request.url.path.startswith("/torrent/"):
                return _redirect(f"{_FOREIGN}/")
            return httpx2.Response(200, text=_load_fixture("x1337.html"))

        serve(handler)
        assert self._site(_FIRST).search("show", "tv") == []


class _BrowserSession:
    """Stands in for the curl_cffi session: ``url`` is the final address."""

    def __init__(self, text: str, final_url: str | None = None) -> None:
        self.text = text
        self.final_url = final_url
        self.cookies = Cookies()
        self.headers: dict[str, str] = {}

    def get(self, url: str, **_kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(
            url=self.final_url or url, text=self.text, status_code=200, headers={}
        )


class TestCloudflareSessionRedirectOrigin:
    @pytest.mark.parametrize(
        ("final_url", "found"), [(None, True), (f"{_FOREIGN}/", False)]
    )
    def test_uindex_session_answer(self, final_url: str | None, found: bool) -> None:
        bypass = MagicMock()
        bypass.solve.return_value = SolveResult(_load_fixture("uindex.html"))
        site = UindexSite(bypass=bypass)
        site._cf_session = _BrowserSession(  # type: ignore[attr-defined]
            _load_fixture("uindex.html"), final_url
        )

        assert bool(site.search("show", "tv")) is found
        bypass.solve.assert_not_called()

    @pytest.mark.parametrize(
        ("final_url", "found"), [(None, True), (f"{_FOREIGN}/", False)]
    )
    def test_x1337_session_answer(
        self, serve, final_url: str | None, found: bool
    ) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.startswith("/torrent/"):
                return httpx2.Response(
                    200, text=_load_fixture("x1337_detail_dated.html")
                )
            return httpx2.Response(
                403,
                text=_load_fixture("x1337_challenge.html"),
                headers={"server": "cloudflare"},
            )

        serve(handler)
        bypass = MagicMock()
        bypass.solve.return_value = SolveResult(_load_fixture("x1337.html"))
        site = X1337Site(bypass=bypass, timeout=5)
        site.url = _FIRST
        site.mirror_urls = [_FIRST]
        site._cf_session = _BrowserSession(  # type: ignore[attr-defined]
            _load_fixture("x1337.html"), final_url
        )

        assert bool(site.search("show", "tv")) is found
        bypass.solve.assert_not_called()

    def test_only_cookies_of_the_mirror_are_cached_for_it(self, serve) -> None:
        serve(self._x1337_behind_challenge)
        for site, fixture in (
            (UindexSite(bypass=MagicMock()), "uindex.html"),
            (X1337Site(bypass=MagicMock(), timeout=5), "x1337.html"),
        ):
            site.url = _FIRST
            site.mirror_urls = [_FIRST]
            session = _BrowserSession(_load_fixture(fixture))
            session.cookies.set("cf_clearance", "own", domain="first.example")
            session.cookies.set("__cf_bm", "other", domain="parked.example")
            site._cf_session = session  # type: ignore[attr-defined]

            assert site.search("show", "tv")
            host, cookies, _agent = (
                site.bypass.refresh_cache_from_cookies.call_args.args
            )
            assert host == "first.example"
            assert cookies == {"cf_clearance": "own"}

    @staticmethod
    def _x1337_behind_challenge(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.startswith("/torrent/"):
            return httpx2.Response(200, text=_load_fixture("x1337_detail_dated.html"))
        return httpx2.Response(
            403,
            text=_load_fixture("x1337_challenge.html"),
            headers={"server": "cloudflare"},
        )

    @pytest.mark.parametrize("site_cls", [UindexSite, X1337Site])
    @pytest.mark.parametrize(
        ("final_url", "hosts"),
        [
            pytest.param(f"{_FOREIGN}/", ["first.example", "second.example"], id="far"),
            pytest.param(f"{_SECOND}/", ["first.example"], id="other-mirror"),
        ],
    )
    def test_solved_page_counts_only_from_a_configured_mirror(
        self, serve, site_cls: type, final_url: str, hosts: list[str]
    ) -> None:
        serve(self._x1337_behind_challenge)
        fixture = "uindex.html" if site_cls is UindexSite else "x1337.html"
        solved: list[str] = []

        def solve(url: str, **_kwargs: Any) -> SolveResult:
            host = httpx2.URL(url).host
            if host not in solved:
                solved.append(host)
            return SolveResult(
                _load_fixture(fixture),
                final_url=final_url if host == "first.example" else url,
            )

        bypass = MagicMock()
        bypass.solve.side_effect = solve
        site = site_cls(bypass=bypass, timeout=5)
        site.url = _FIRST
        site.mirror_urls = [_FIRST, _SECOND]
        site._cf_session = MagicMock()
        site._cf_session.get.side_effect = httpx2.ConnectError("offline")

        assert site.search("show", "tv")
        assert solved == hosts

    @pytest.mark.parametrize("site_cls", [UindexSite, X1337Site])
    def test_solved_page_gives_results(self, serve, site_cls: type) -> None:
        serve(self._x1337_behind_challenge)
        fixture = "uindex.html" if site_cls is UindexSite else "x1337.html"
        bypass = MagicMock()
        bypass.solve.return_value = SolveResult(_load_fixture(fixture))
        site = site_cls(bypass=bypass, timeout=5)
        site.url = _FIRST
        site.mirror_urls = [_FIRST]
        site._cf_session = MagicMock()
        site._cf_session.get.side_effect = httpx2.ConnectError("offline")

        assert site.search("show", "tv")


@pytest.mark.parametrize("name", sorted(get_preloaded_sites()))
@pytest.mark.parametrize(
    ("location", "accepted"),
    [
        pytest.param("https://www.first.example", True, id="www"),
        pytest.param(_FOREIGN, False, id="foreign"),
    ],
)
def test_every_site_applies_one_redirect_rule(
    monkeypatch: pytest.MonkeyPatch, name: str, location: str, accepted: bool
) -> None:
    """An accepted answer ends the search; a refused one tries the next mirror.

    A new site needs only its answer in ``fixtures/indexer_sites/<name>.*``.
    """
    stem = {"1337x": "x1337"}.get(name, name)
    fixture = next(FIXTURES_DIR.glob(f"{stem}.*"), None)
    if fixture is None:
        fixture = next((FIXTURES_DIR / stem).glob("search.*"))
    answer = fixture.read_text()
    hosts: list[str] = []

    def handle(_transport: object, request: httpx2.Request) -> httpx2.Response:
        hosts.append(request.url.host)
        if request.url.host == "first.example":
            return httpx2.Response(
                307, headers={"location": f"{location}{request.url.path}"}
            )
        return httpx2.Response(200, text=answer)

    def browser_request(
        _session: object, method: str, url: str, **_kwargs: Any
    ) -> SimpleNamespace:
        with httpx2.Client(
            transport=httpx2.HTTPTransport(), follow_redirects=True
        ) as client:
            response = client.request(method, url)
        return SimpleNamespace(
            url=str(response.url),
            text=response.text,
            status_code=response.status_code,
            headers={},
        )

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(CloudflareSession, "request", browser_request)
    site = get_preloaded_sites()[name](
        bypass=CloudflareBypass(CloudflareConfig(enabled=False)), timeout=5
    )
    site.url = _FIRST
    site.mirror_urls = [_FIRST, _SECOND]

    site.search("Sintel", "tv" if site.supports_tv else "movies")

    if accepted and name not in {"knaben", "bangumi"}:
        assert hosts[:2] == ["first.example", httpx2.URL(location).host]
        assert "second.example" not in hosts
    else:
        # A blocked redirect must never make even a first request to its host.
        assert hosts[0] == "first.example"
        assert httpx2.URL(location).host not in hosts
        assert "second.example" in hosts
