"""Parsing and request-flow tests for the EXT native indexer."""

from __future__ import annotations

import hashlib
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx2
import pytest
from selectolax.lexbor import LexborHTMLParser, LexborNode

from miramedia.cloudflare.solvers import SolveResult
from miramedia.indexers.sites.ext import (
    ExtCloudflareBlockedError,
    ExtSite,
)

FIXTURE = Path(__file__).parent / "fixtures" / "indexer_sites" / "ext.html"
NOW = datetime(2026, 9, 4, tzinfo=UTC)


def _row(html: str) -> LexborNode:
    row = LexborHTMLParser(f"<table><tbody>{html}</tbody></table>").css_first("tr")
    assert row is not None
    return row


def _result_row(
    *,
    title_html: str,
    age_html: str,
    torrent_id: int = 101,
) -> str:
    return f"""
    <tr>
      <td><a class="torrent-title-link" href="/x-{torrent_id}/">{title_html}</a></td>
      <td><div class="add-block-wrapper"><span class="add-block">Size</span><span>1.5 GB</span></div></td>
      <td><div class="add-block-wrapper"><span class="add-block">Age</span>{age_html}</div></td>
      <td><div class="add-block-wrapper"><span class="add-block">Seeds</span><span>42</span></div></td>
      <td><a class="search-magnet-btn" data-id="{torrent_id}"></a></td>
    </tr>
    """


def test_parse_ext_result_row() -> None:
    site = ExtSite()
    row = LexborHTMLParser(FIXTURE.read_text()).css_first("tbody tr")

    assert row is not None
    assert site._parse_row(row, now=NOW) == {
        "torrent_id": 101,
        "title": "Show Name S01E01 1080p",
        "seeders": 42,
        "size": int(1.5 * 1024**3),
        "age": 3,
    }


def test_parse_title_inserts_spaces_around_highlight_spans() -> None:
    site = ExtSite()
    parsed = site._parse_row(
        _row(
            _result_row(
                title_html="<b>The Ultimate<span>Ubuntu</span>Handbook</b>",
                age_html='<span title="1 September 2026">3 days ago</span>',
            )
        ),
        now=NOW,
    )
    assert parsed is not None
    assert parsed["title"] == "The Ultimate Ubuntu Handbook"


def test_parse_title_does_not_pad_punctuation_after_highlight() -> None:
    site = ExtSite()
    parsed = site._parse_row(
        _row(
            _result_row(
                title_html="<b><span>Ubuntu</span>: The Complete Guide</b>",
                age_html='<span title="1 September 2026">3 days ago</span>',
            )
        ),
        now=NOW,
    )
    assert parsed is not None
    assert parsed["title"] == "Ubuntu: The Complete Guide"


def test_parse_age_prefers_absolute_date_in_title() -> None:
    site = ExtSite()
    parsed = site._parse_row(
        _row(
            _result_row(
                title_html="Ubuntu Guide",
                age_html='<span title="15 January 2022">4 years ago</span>',
            )
        ),
        now=NOW,
    )
    assert parsed is not None
    assert parsed["age"] == (NOW.date() - datetime(2022, 1, 15, tzinfo=UTC).date()).days


def test_parse_age_from_relative_units_when_date_missing() -> None:
    site = ExtSite()
    parsed = site._parse_row(
        _row(
            _result_row(
                title_html="Ubuntu Guide",
                age_html="<span>8 months ago</span>",
            )
        ),
        now=NOW,
    )
    assert parsed is not None
    assert parsed["age"] == 8 * 30


def test_parse_unknown_age_does_not_score_as_new() -> None:
    site = ExtSite()
    parsed = site._parse_row(
        _row(
            _result_row(
                title_html="Ubuntu Guide",
                age_html="<span>n/a</span>",
            )
        ),
        now=NOW,
    )
    assert parsed is not None
    assert parsed["age"] is None


def test_search_uses_page_tokens_to_fetch_magnets() -> None:
    site = ExtSite()
    html = FIXTURE.read_text()
    magnets = {
        101: "magnet:?xt=urn:btih:" + "a" * 40,
        202: "magnet:?xt=urn:btih:" + "b" * 40,
    }

    with (
        patch.object(
            site,
            "_fetch_search_page",
            return_value=(html, object(), "https://extto.com"),
        ),
        patch.object(
            site,
            "_fetch_magnet",
            side_effect=lambda _session, _origin, torrent_id, _csrf, _token, **_kwargs: (
                magnets[torrent_id]
            ),
        ),
    ):
        results = site._search("show name")

    assert [result.title for result in results] == [
        "Show Name S01E01 1080p",
        "Movie Name 2026 2160p",
    ]
    assert [result.download_url for result in results] == list(magnets.values())
    assert results[0].seeders == 42
    assert results[0].size == int(1.5 * 1024**3)
    assert all(result.indexer == "ext" for result in results)


def test_http_session_detail_fetches_use_workers_and_keep_order() -> None:
    site = ExtSite()
    html = FIXTURE.read_text()
    names: set[str] = set()
    magnets = {
        101: "magnet:?xt=urn:btih:" + "a" * 40,
        202: "magnet:?xt=urn:btih:" + "b" * 40,
    }

    def fetch(
        _session: object,
        _origin: str,
        torrent_id: int,
        _csrf: str,
        _token: str,
        **_kwargs: object,
    ) -> str:
        names.add(threading.current_thread().name)
        return magnets[torrent_id]

    with httpx2.Client() as session:
        with patch.object(site, "_fetch_magnet", side_effect=fetch):
            results = site._results_from_page(html, session, "https://extto.com", "q")

    assert [result.download_url for result in results] == list(magnets.values())
    assert any(name.startswith("ext-detail") for name in names)


def test_search_returns_nothing_when_tokens_are_missing() -> None:
    site = ExtSite()
    html = "<table><tbody><tr><td>no tokens</td></tr></tbody></table>"

    with patch.object(
        site,
        "_fetch_search_page",
        return_value=(html, object(), "https://extto.com"),
    ):
        assert site._search("missing") == []


def test_fetch_magnet_signs_request_and_sends_csrf_header() -> None:
    class Response:
        content = b""
        status_code = 200

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {"success": True, "url": "magnet:?xt=urn:btih:" + "c" * 40}

    class Session:
        kwargs: dict[str, object]

        def post(self, _url: str, **kwargs: object) -> Response:
            self.kwargs = kwargs
            return Response()

    session = Session()
    site = ExtSite()
    with patch("miramedia.indexers.sites.ext.time.time", return_value=1_788_537_531):
        magnet = site._fetch_magnet(
            session, "https://extto.com", 101, "csrf-value", "page-value"
        )

    assert magnet == "magnet:?xt=urn:btih:" + "c" * 40
    data = session.kwargs["data"]
    headers = session.kwargs["headers"]
    assert isinstance(data, dict)
    assert isinstance(headers, dict)
    assert data["hmac"] == hashlib.sha256(b"101|1788537531|page-value").hexdigest()
    assert headers["X-CSRF-Token"] == "csrf-value"


def test_fetch_magnet_uses_clamped_timeout() -> None:
    class Response:
        content = b""
        status_code = 200

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {"success": True, "url": "magnet:?xt=urn:btih:" + "c" * 40}

    class Session:
        kwargs: dict[str, object]

        def post(self, _url: str, **kwargs: object) -> Response:
            self.kwargs = kwargs
            return Response()

    session = Session()
    site = ExtSite(timeout=60)
    with (
        patch("miramedia.indexers.sites.ext.time.time", return_value=1_788_537_531),
        patch("miramedia.indexers.sites.ext.time.monotonic", return_value=1000.0),
    ):
        site._fetch_magnet(
            session,
            "https://extto.com",
            101,
            "csrf-value",
            "page-value",
            deadline=1010.0,
        )

    assert session.kwargs["timeout"] == 10.0


def test_ext_is_enabled_by_default() -> None:
    assert ExtSite.default_enabled is True


class _FakeResponse:
    def __init__(
        self,
        *,
        status_code: int,
        text: str,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.text = text
        self.url = url
        self.headers = headers or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            msg = f"HTTP {self.status_code}"
            raise RuntimeError(msg)


def _challenge(url: str) -> _FakeResponse:
    return _FakeResponse(
        status_code=403,
        text="Just a moment...",
        url=url,
        headers={"server": "cloudflare"},
    )


def _ok_search(url: str) -> _FakeResponse:
    return _FakeResponse(status_code=200, text=FIXTURE.read_text(), url=url)


class _FakeSession:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.gets: list[str] = []
        self.timeouts: list[object] = []

    def get(self, url: str, **_kwargs: object) -> _FakeResponse:
        self.gets.append(url)
        self.timeouts.append(_kwargs.get("timeout"))
        return self.handler(url)  # type: ignore[no-any-return]

    def post(self, _url: str, **_kwargs: object) -> _FakeResponse:
        msg = "magnet POST should be mocked in search tests"
        raise AssertionError(msg)


def _two_mirror_site(*, bypass: Any = None) -> ExtSite:
    site = ExtSite()
    site.bypass = bypass
    site.url = "https://ext.to"
    site.mirror_urls = ["https://extto.com"]
    site._mirror_pref = None
    return site


def test_fetch_search_page_skips_cloudflare_mirrors_without_bypass() -> None:
    site = _two_mirror_site()
    sessions: list[_FakeSession] = []

    def factory() -> _FakeSession:
        def handler(url: str) -> _FakeResponse:
            if url.startswith("https://extto.com"):
                return _ok_search("https://extto.com/browse/?q=ubuntu")
            return _challenge(url)

        session = _FakeSession(handler)
        sessions.append(session)
        return session

    with patch.object(site, "_build_plain_session", side_effect=factory):
        html, session, origin = site._fetch_search_page("ubuntu")

    assert origin == "https://extto.com"
    assert "search-table" in html
    assert session is sessions[-1]
    assert any(url.startswith("https://ext.to/") for s in sessions for url in s.gets)
    assert any(url.startswith("https://extto.com/") for s in sessions for url in s.gets)


def test_fetch_search_page_reports_cloudflare_when_every_mirror_challenges() -> None:
    site = _two_mirror_site()
    session = _FakeSession(_challenge)

    with patch.object(site, "_build_plain_session", return_value=session):
        with pytest.raises(ExtCloudflareBlockedError, match="bypass is disabled"):
            site._fetch_search_page("ubuntu")


def test_search_returns_nothing_without_traceback_when_cloudflare_blocks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    site = _two_mirror_site()
    session = _FakeSession(_challenge)

    with patch.object(site, "_build_plain_session", return_value=session):
        assert site.search("ubuntu", "tv") == []

    records = [r for r in caplog.records if r.name == "miramedia.indexers.sites.ext"]
    assert [r.levelname for r in records] == ["WARNING"]
    assert records[0].exc_info is None


def test_fetch_search_page_rejects_offlist_redirect() -> None:
    site = _two_mirror_site()

    def handler(url: str) -> _FakeResponse:
        if url.startswith("https://ext.to/"):
            return _ok_search("https://evil.example/browse/?q=x")
        return _ok_search("https://extto.com/browse/?q=x")

    session = _FakeSession(handler)
    with patch.object(site, "_build_plain_session", return_value=session):
        _html, _session, origin = site._fetch_search_page("x")

    assert origin == "https://extto.com"
    assert len(session.gets) == 2


def test_fetch_search_page_raises_when_every_mirror_redirects_offlist() -> None:
    site = _two_mirror_site()
    session = _FakeSession(lambda _url: _ok_search("https://evil.example/browse/?q=x"))

    with patch.object(site, "_build_plain_session", return_value=session):
        with pytest.raises(RuntimeError, match="unconfigured origin"):
            site._fetch_search_page("x")


def test_request_timeout_is_clamped_to_search_deadline() -> None:
    site = _two_mirror_site()
    session = _FakeSession(lambda _url: _ok_search("https://ext.to/browse/?q=x"))
    with (
        patch.object(site, "_build_plain_session", return_value=session),
        patch("miramedia.indexers.sites.ext.time.monotonic", return_value=1000.0),
    ):
        site._fetch_search_page("x", deadline=1010.0)

    assert session.timeouts == [10.0]


def test_exhausted_deadline_fails_without_requests() -> None:
    site = _two_mirror_site()
    session = _FakeSession(lambda _url: _ok_search("https://ext.to/browse/?q=x"))
    with (
        patch.object(site, "_build_plain_session", return_value=session),
        patch("miramedia.indexers.sites.ext.time.monotonic", return_value=1000.0),
    ):
        with pytest.raises(RuntimeError, match="budget exhausted"):
            site._fetch_search_page("x", deadline=999.0)

    assert session.gets == []


def test_no_deadline_keeps_full_timeout() -> None:
    site = _two_mirror_site()
    session = _FakeSession(lambda _url: _ok_search("https://ext.to/browse/?q=x"))
    site.timeout = 42
    with patch.object(site, "_build_plain_session", return_value=session):
        site._fetch_search_page("x")

    assert session.timeouts == [42]


def test_fetch_search_page_does_not_solve_when_a_plain_mirror_works() -> None:
    bypass = MagicMock()
    bypass.config.enabled = True
    site = _two_mirror_site(bypass=bypass)

    def factory() -> _FakeSession:
        def handler(url: str) -> _FakeResponse:
            if url.startswith("https://extto.com"):
                return _ok_search("https://extto.com/browse/?q=ubuntu")
            return _challenge(url)

        return _FakeSession(handler)

    with (
        patch.object(site, "_build_plain_session", side_effect=factory),
        patch.object(site, "_build_cf_session") as cf_factory,
    ):
        html, _session, origin = site._fetch_search_page("ubuntu")

    assert origin == "https://extto.com"
    assert "search-table" in html
    bypass.solve.assert_not_called()
    cf_factory.assert_not_called()


def test_fetch_search_page_uses_cf_session_only_after_plain_mirrors_fail() -> None:
    bypass = MagicMock()
    bypass.config.enabled = True
    site = _two_mirror_site(bypass=bypass)

    def plain_factory() -> _FakeSession:
        return _FakeSession(lambda url: _challenge(url))

    def cf_factory() -> _FakeSession:
        return _FakeSession(lambda _url: _ok_search("https://ext.to/browse/?q=ubuntu"))

    with (
        patch.object(site, "_build_plain_session", side_effect=plain_factory),
        patch.object(site, "_build_cf_session", side_effect=cf_factory),
    ):
        html, _session, origin = site._fetch_search_page("ubuntu")

    assert origin == "https://ext.to"
    assert "search-table" in html
    bypass.solve.assert_not_called()


def test_fetch_search_page_solves_when_cf_session_is_still_challenged() -> None:
    bypass = MagicMock()
    bypass.config.enabled = True
    bypass.solve.return_value = SolveResult("solved")
    site = _two_mirror_site(bypass=bypass)

    class CfSession:
        def get(self, url: str, **_kwargs: object) -> _FakeResponse:
            if bypass.solve.called:
                return _ok_search("https://ext.to/browse/?q=ubuntu")
            return _challenge(url)

    with (
        patch.object(
            site,
            "_build_plain_session",
            side_effect=lambda: _FakeSession(lambda url: _challenge(url)),
        ),
        patch.object(site, "_build_cf_session", side_effect=CfSession),
    ):
        html, _session, origin = site._fetch_search_page("ubuntu")

    assert origin == "https://ext.to"
    assert "search-table" in html
    bypass.solve.assert_called()


class _RedirectingTracker:
    """EXT answers the magnet POST with a redirect; every request is recorded."""

    def __init__(self, status_code: int, location: str) -> None:
        self.status_code = status_code
        self.location = location
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.path == "/browse/":
            return httpx2.Response(200, text=FIXTURE.read_text())
        if request.url.path == "/ajax/getSearchMagnet.php":
            return httpx2.Response(
                self.status_code, headers={"location": self.location}
            )
        return httpx2.Response(
            200, json={"success": True, "url": "magnet:?xt=urn:btih:" + "c" * 40}
        )

    def client(self) -> httpx2.Client:
        return httpx2.Client(
            transport=httpx2.MockTransport(self), follow_redirects=True
        )


class _CfSession:
    """curl_cffi call shape: ``allow_redirects`` per request, default on."""

    def __init__(self, client: httpx2.Client) -> None:
        self.client = client

    def get(self, url: str, **kwargs: Any) -> httpx2.Response:
        return self.client.get(url, **kwargs)

    def post(
        self, url: str, *, allow_redirects: bool = True, **kwargs: Any
    ) -> httpx2.Response:
        return self.client.post(url, follow_redirects=allow_redirects, **kwargs)


@pytest.mark.parametrize("cf_session", [False, True])
@pytest.mark.parametrize("status_code", [302, 307, 308])
def test_magnet_request_never_reaches_another_domain(
    status_code: int, cf_session: bool
) -> None:
    tracker = _RedirectingTracker(status_code, "https://parked.example/magnet")
    session: Any = tracker.client()
    if cf_session:
        session = _CfSession(session)
    site = _two_mirror_site()

    with patch.object(site, "_build_plain_session", return_value=session):
        assert site.search("show name", "tv") == []

    assert any(r.method == "POST" for r in tracker.requests)
    assert {r.url.host for r in tracker.requests} == {"ext.to"}


@pytest.mark.parametrize("cf_session", [False, True])
@pytest.mark.parametrize("location", ["/moved", "https://extto.com/moved"])
def test_magnet_request_refuses_even_a_configured_mirror_redirect(
    location: str, cf_session: bool
) -> None:
    tracker = _RedirectingTracker(307, location)
    session: Any = tracker.client()
    if cf_session:
        session = _CfSession(session)
    site = _two_mirror_site()

    with patch.object(site, "_build_plain_session", return_value=session):
        assert site.search("show name", "tv") == []
    assert {r.url.host for r in tracker.requests if r.method == "POST"} == {"ext.to"}


def test_magnet_redirect_loop_ends() -> None:
    tracker = _RedirectingTracker(307, "/ajax/getSearchMagnet.php")
    site = _two_mirror_site()

    with patch.object(site, "_build_plain_session", return_value=tracker.client()):
        assert site.search("show name", "tv") == []


@pytest.mark.parametrize(
    ("final_url", "expected_origin"),
    [
        ("https://parked.example/", "https://extto.com"),
        ("https://ext.to/browse/", "https://ext.to"),
    ],
)
def test_solved_page_counts_only_from_a_configured_mirror(
    final_url: str, expected_origin: str
) -> None:
    bypass = MagicMock()
    bypass.config.enabled = True
    bypass.solve.side_effect = lambda url, **_: SolveResult(
        FIXTURE.read_text(),
        final_url=final_url if url.startswith("https://ext.to/") else url,
    )
    site = _two_mirror_site(bypass=bypass)

    with (
        patch.object(
            site, "_build_plain_session", return_value=_FakeSession(_challenge)
        ),
        patch.object(site, "_build_cf_session", return_value=_FakeSession(_challenge)),
    ):
        _html, _session, origin = site._fetch_search_page("ubuntu")

    assert origin == expected_origin


def test_solved_page_gives_results() -> None:
    bypass = MagicMock()
    bypass.config.enabled = True
    bypass.solve.return_value = SolveResult(FIXTURE.read_text())
    site = _two_mirror_site(bypass=bypass)

    with (
        patch.object(
            site, "_build_plain_session", return_value=_FakeSession(_challenge)
        ),
        patch.object(site, "_build_cf_session", return_value=_FakeSession(_challenge)),
    ):
        html, _session, origin = site._fetch_search_page("ubuntu")

    assert origin == "https://ext.to"
    assert "search-table" in html
