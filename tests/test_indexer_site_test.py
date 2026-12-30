"""DB-free probes for real response shapes, safe redirects and access failures."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx2
import pytest

import miramedia.cloudflare as cf
import miramedia.indexers.site_test as site_test
import miramedia.indexers.sites.base as base


class _FakeResponse:
    def __init__(
        self,
        *,
        status_code: int,
        text: str = "",
        headers: dict[str, str] | None = None,
        reason: str = "",
        url: str = "",
    ) -> None:
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self.reason_phrase = reason
        self.url = url

    @property
    def is_success(self) -> bool:
        return self.status_code < 400


def _cf_challenge() -> _FakeResponse:
    return _FakeResponse(
        status_code=403,
        headers={"server": "cloudflare", "cf-mitigated": "challenge"},
        text="Just a moment...",
        reason="Forbidden",
    )


def _ok_page() -> _FakeResponse:
    body = """<table class='table-list'><tbody><tr><td><a href='/torrent/42/film'>Film</a></td></tr></tbody></table>"""
    return _FakeResponse(status_code=200, text=body, reason="OK")


class _StubRepo:
    def __init__(self) -> None:
        self.updates: list = []

    async def update_site(self, site_id, update):
        self.updates.append((site_id, update))


def _site() -> SimpleNamespace:
    # 1337x is a preloaded native site with .to/.st/.ws/.to mirrors and
    # cloudflare_protected=True on the class, so no flag write is expected.
    return SimpleNamespace(
        name="1337x",
        site_type="html",
        url="https://1337x.to",
        api_key="",
        cloudflare_protected=True,
    )


def _run(
    monkeypatch,
    get_impl,
    *,
    bypass_enabled: bool,
    site=None,
    bypass=None,
    repo=None,
    probe_kwargs=None,
):
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if probe_kwargs is not None:
            probe_kwargs.append(kwargs)
        response = get_impl(url)
        response.url = response.url or url
        return response

    monkeypatch.setattr(base, "_get_http_client", lambda: SimpleNamespace(get=fake_get))
    default_bypass = SimpleNamespace(
        config=SimpleNamespace(enabled=bypass_enabled),
        get_cached_session=lambda _domain: None,
        solve=lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        cf,
        "get_cloudflare_bypass",
        lambda: bypass or default_bypass,
    )

    result = asyncio.run(
        site_test.run_site_test(
            site or _site(), "site-1", repo or _StubRepo(), progress=None
        )
    )
    return result, calls


def test_challenge_stops_diagnostic_before_second_origin(
    monkeypatch,
):
    def get_impl(url: str) -> _FakeResponse:
        # Primary (1337x.to) is Cloudflare-gated; the first mirror serves plain.
        if "1337x.to" in url:
            return _cf_challenge()
        return _ok_page()

    result, calls = _run(monkeypatch, get_impl, bypass_enabled=False)

    assert not result.success
    assert result.reason == "challenge"
    assert len(calls) == 1


def test_challenge_suggests_supported_access(monkeypatch):
    result, calls = _run(monkeypatch, lambda _u: _cf_challenge(), bypass_enabled=False)

    assert result.success is False
    assert result.cloudflare_detected is True
    assert "API" in result.message
    assert len(calls) == 1


def test_primary_succeeds_without_touching_mirrors(monkeypatch):
    result, calls = _run(monkeypatch, lambda _u: _ok_page(), bypass_enabled=False)

    assert result.success is True
    assert result.cloudflare_detected is False
    assert len(calls) == 1  # short-circuits on first working mirror


def test_connection_error_log_never_contains_api_key(monkeypatch, caplog):
    import logging

    secret = "sekrit-api-key-12345"
    site = SimpleNamespace(
        name="mytorznab",
        site_type="torznab",
        url="https://indexer.example.com/api",
        api_key=secret,
        cloudflare_protected=False,
    )

    def fake_get(url, **kwargs):
        # Reproduce the real leak shape: the message embeds the full URL
        # with the query string, like urllib3's MaxRetryError does.
        params = kwargs.get("params") or {}
        query = "&".join(f"{k}={v}" for k, v in params.items())
        err_msg = f"Max retries exceeded with url: {url}?{query}"
        raise httpx2.ConnectError(err_msg)

    monkeypatch.setattr(base, "_get_http_client", lambda: SimpleNamespace(get=fake_get))
    monkeypatch.setattr(
        cf,
        "get_cloudflare_bypass",
        lambda: SimpleNamespace(
            config=SimpleNamespace(enabled=False),
            get_cached_session=lambda _domain: None,
            solve=lambda *_a, **_k: None,
        ),
    )

    with caplog.at_level(logging.DEBUG):
        result = asyncio.run(
            site_test.run_site_test(site, "site-1", _StubRepo(), progress=None)
        )

    assert result.success is False
    combined = "\n".join(
        record.getMessage() + str(record.exc_text or "") for record in caplog.records
    )
    assert secret not in combined
    assert "mirror connection error" in combined


_CAPS = """<caps><searching><search available="yes"/><movie-search available="yes"/>
<tv-search available="no"/></searching><categories><category id="2000" name="Movie"/>
<category id="5000" name="Television"/></categories></caps>"""


def test_torznab_probe_sends_caps_and_apikey(monkeypatch):
    site = SimpleNamespace(
        name="MyTorznab",
        site_type="torznab",
        url="https://tz.example/api",
        api_key="k123",
        cloudflare_protected=False,
    )
    kwargs: list[dict] = []
    result, calls = _run(
        monkeypatch,
        lambda _url: _FakeResponse(status_code=200, text=_CAPS),
        bypass_enabled=False,
        site=site,
        probe_kwargs=kwargs,
    )

    assert calls == ["https://tz.example/api"]
    assert kwargs[0]["params"] == {"t": "caps", "apikey": "k123"}
    assert 0 < kwargs[0]["timeout"] <= 15
    assert result.success is True
    assert result.report.modes == ["search", "movie-search"]
    assert result.report.categories == [2000, 5000]


def test_read_only_probe_leaves_custom_settings_untouched(monkeypatch):
    repo = _StubRepo()
    site = SimpleNamespace(
        name="NotInRegistry",
        site_type="torznab",
        url="https://tz.example/api",
        api_key="",
        cloudflare_protected=False,
    )
    result, _calls = _run(
        monkeypatch,
        lambda _url: _cf_challenge(),
        bypass_enabled=False,
        site=site,
        repo=repo,
    )

    assert repo.updates == []
    assert result.success is False
    assert result.cloudflare_detected is True


def test_preloaded_site_flag_not_written_when_it_matches_class(monkeypatch):
    repo = _StubRepo()
    result, _calls = _run(
        monkeypatch,
        lambda _url: _ok_page(),
        bypass_enabled=False,
        repo=repo,
    )

    assert result.success is True
    assert repo.updates == []


def test_http_error_reports_status_line(monkeypatch):
    result, _calls = _run(
        monkeypatch,
        lambda _url: _FakeResponse(status_code=500, reason="Internal Server Error"),
        bypass_enabled=False,
    )

    assert result.success is False
    assert result.message == "HTTP 500: Internal Server Error"


def test_torrentdownloads_reports_denied_search_on_a_reachable_site(monkeypatch):
    site = SimpleNamespace(
        name="torrentdownloads",
        site_type="native",
        url="https://www.torrentdownloads.pro",
        api_key="",
        cloudflare_protected=False,
    )

    def get(url):
        if "/search/?search=" in url:
            return _FakeResponse(status_code=403, reason="Forbidden")
        return _ok_page()

    result, _ = _run(monkeypatch, get, bypass_enabled=False, site=site)
    assert result.success is False
    assert result.message == "HTTP 403: Forbidden"
    assert result.cloudflare_detected is False


def test_timeout_on_every_mirror_reports_timeout(monkeypatch):
    def timeout(_url):
        raise httpx2.ReadTimeout("")  # noqa: EM101

    result, calls = _run(monkeypatch, timeout, bypass_enabled=False)

    assert result.success is False
    assert result.message == "Connection timed out"
    assert len(calls) > 1


def test_cached_session_without_results_does_not_pass(monkeypatch):
    bypass = SimpleNamespace(
        config=SimpleNamespace(enabled=True),
        get_cached_session=lambda _domain: object(),
        solve=lambda *_a, **_k: None,
    )
    result, _calls = _run(
        monkeypatch,
        lambda _url: _cf_challenge(),
        bypass_enabled=True,
        bypass=bypass,
    )

    assert not result.success
    assert not result.cloudflare_solved
    assert result.reason == "challenge"


def test_progress_callback_receives_connecting_message(monkeypatch):
    monkeypatch.setattr(
        base,
        "_get_http_client",
        lambda: SimpleNamespace(get=lambda *_a, **_k: _ok_page()),
    )
    progress: list[str] = []
    site = _site()
    asyncio.run(
        site_test.run_site_test(
            site,
            "site-1",
            _StubRepo(),
            progress=progress.append,
        )
    )
    assert progress[0].startswith("Connecting")
    assert "https:" not in str(progress)


def _parked_page() -> _FakeResponse:
    page = _ok_page()
    page.url = "https://parked.example/"
    return page


def test_mirror_that_redirects_to_another_domain_is_not_a_success(monkeypatch):
    result, calls = _run(monkeypatch, lambda _u: _parked_page(), bypass_enabled=False)

    assert result.success is False
    assert "not a configured mirror" in result.message
    assert len(calls) > 1


def test_probe_moves_past_a_mirror_that_redirects_to_another_domain(monkeypatch):
    def get_impl(url: str) -> _FakeResponse:
        return _parked_page() if "/1337x.to" in url else _ok_page()

    result, _calls = _run(monkeypatch, get_impl, bypass_enabled=False)

    assert result.success is True
    assert len(_calls) == 2
    assert _calls[1].startswith("https://1337x.st/")
    assert "https://" not in result.message


def test_redirect_to_a_configured_mirror_is_a_success(monkeypatch):
    def get_impl(_url: str) -> _FakeResponse:
        page = _ok_page()
        page.url = "https://1337x.st/home/"
        return page

    result, _calls = _run(monkeypatch, get_impl, bypass_enabled=False)

    assert result.success is True


def test_torznab_probe_rejects_unconfigured_redirects(monkeypatch):
    site = SimpleNamespace(
        name="MyTorznab",
        site_type="torznab",
        url="http://tz.example/api",
        api_key="",
        cloudflare_protected=False,
    )
    result, _calls = _run(
        monkeypatch, lambda _u: _parked_page(), bypass_enabled=False, site=site
    )

    assert not result.success
    assert result.reason == "unsafe_redirect"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("<html>Login</html>", "drift"),
        ("<rss>", "drift"),
        ("<error code='100' description='secret text'/>", "authentication"),
        ("<error code='900' description='secret text'/>", "api_error"),
        ("<caps><searching/></caps>", "review"),
        ("<rss><channel/></rss>", "empty"),
    ],
)
def test_caps_never_accepts_an_error_as_a_valid_empty(body, reason, monkeypatch):
    site = SimpleNamespace(
        name="private",
        site_type="torznab",
        url="https://example.test/torznab",
        api_key="example-secret",
    )
    result, calls = _run(
        monkeypatch,
        lambda _: _FakeResponse(status_code=200, text=body),
        bypass_enabled=False,
        site=site,
    )
    assert len(calls) == 1
    assert result.reason == reason
    assert result.success == (reason == "empty")
    assert "secret" not in result.model_dump_json()


@pytest.mark.parametrize(
    ("status", "headers", "expected"),
    [
        (403, {}, "denied"),
        (401, {}, "authentication"),
        (200, {"cf-mitigated": "challenge"}, "challenge"),
        (429, {"retry-after": "86400"}, "rate_limit"),
    ],
)
def test_denied_probe_never_starts_an_external_service(
    status, headers, expected, monkeypatch
):
    def forbidden(*_args, **_kwargs):
        pytest.fail("A diagnostic must not use the browser, solver or cloud")

    monkeypatch.setattr(cf, "get_cloudflare_bypass", forbidden)
    monkeypatch.setattr(
        base,
        "_get_http_client",
        lambda: SimpleNamespace(
            get=lambda url, **_: _FakeResponse(
                status_code=status, headers=headers, url=url
            )
        ),
    )
    result = asyncio.run(site_test.run_site_test(_site(), "site-1", _StubRepo()))
    assert not result.success
    assert result.reason == expected
    assert not result.cloudflare_solved


def test_silent_custom_site_keeps_its_cloudflare_flag(monkeypatch):
    site = SimpleNamespace(
        name="MyTorznab",
        site_type="torznab",
        url="https://indexer.example.com/api",
        api_key="",
        cloudflare_protected=True,
    )
    repo = _StubRepo()

    def timeout(_url):
        raise httpx2.ReadTimeout("")  # noqa: EM101

    _run(monkeypatch, timeout, bypass_enabled=False, site=site, repo=repo)
    assert repo.updates == []
