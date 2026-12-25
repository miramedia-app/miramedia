"""Unit tests for the indexer-site connectivity test (``run_site_test``).

DB-free: the repository and Cloudflare bypass are stubbed. The key behaviour
under test is mirror failover — a preloaded native site whose primary mirror is
Cloudflare-walled must still succeed via a plain-HTTP mirror even when the CF
bypass is disabled (regression: 1337x reported "bypass disabled" instead of
trying its .st/.ws/.to mirrors).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx2

import miramedia.cloudflare as cf
import miramedia.indexers.site_test as site_test
import miramedia.indexers.sites.base as base
from miramedia.cloudflare.solvers import SolveResult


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
    body = "<table class='table-list'><tbody><tr><td>x</td></tr></tbody></table>"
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


def test_mirror_failover_succeeds_when_primary_cf_walled_and_bypass_disabled(
    monkeypatch,
):
    def get_impl(url: str) -> _FakeResponse:
        # Primary (1337x.to) is Cloudflare-gated; the first mirror serves plain.
        if "1337x.to" in url:
            return _cf_challenge()
        return _ok_page()

    result, calls = _run(monkeypatch, get_impl, bypass_enabled=False)

    assert result.success is True
    assert result.cloudflare_detected is True  # a mirror was challenged
    assert "mirror" in result.message
    # It must have probed past the walled primary to a working mirror.
    assert len(calls) >= 2


def test_all_mirrors_cf_walled_and_bypass_disabled_reports_enable_hint(monkeypatch):
    result, calls = _run(monkeypatch, lambda _u: _cf_challenge(), bypass_enabled=False)

    assert result.success is False
    assert result.cloudflare_detected is True
    assert "bypass is disabled" in result.message
    # Every mirror was probed before giving up.
    assert len(calls) >= 2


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
        lambda _url: _ok_page(),
        bypass_enabled=False,
        site=site,
        probe_kwargs=kwargs,
    )

    assert calls == ["https://tz.example/api"]
    assert kwargs[0]["params"] == {"t": "caps", "apikey": "k123"}
    assert kwargs[0]["timeout"] == 15
    assert result.success is True


def test_custom_site_cloudflare_flag_is_persisted_from_probe(monkeypatch):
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

    assert len(repo.updates) == 1
    assert repo.updates[0][1].cloudflare_protected is True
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


def test_timeout_on_every_mirror_reports_timeout(monkeypatch):
    def timeout(_url):
        raise httpx2.ReadTimeout("")  # noqa: EM101

    result, calls = _run(monkeypatch, timeout, bypass_enabled=False)

    assert result.success is False
    assert result.message == "Connection timed out"
    assert len(calls) > 1


def test_cached_cloudflare_session_counts_as_success(monkeypatch):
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

    assert result.success is True
    assert result.cloudflare_solved is True
    assert "using cached Cloudflare bypass" in result.message


def test_fresh_solve_failure_reports_challenge_not_cleared(monkeypatch):
    bypass = SimpleNamespace(
        config=SimpleNamespace(enabled=True),
        get_cached_session=lambda _domain: None,
        solve=lambda *_a, **_k: None,
    )
    result, _calls = _run(
        monkeypatch,
        lambda _url: _cf_challenge(),
        bypass_enabled=True,
        bypass=bypass,
    )

    assert result.success is False
    assert result.cloudflare_solved is False
    assert "couldn't clear" in result.message


def test_progress_callback_receives_connecting_message():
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
    assert progress[0] == "Connecting to https://1337x.to…"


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
    assert "via mirror https://1337x.st" in result.message


def test_challenge_on_another_domain_does_not_start_a_solve(monkeypatch):
    solved: list[str] = []

    def get_impl(_url: str) -> _FakeResponse:
        page = _cf_challenge()
        page.url = "https://parked.example/"
        return page

    bypass = SimpleNamespace(
        config=SimpleNamespace(enabled=True),
        get_cached_session=lambda _domain: None,
        solve=lambda url, *_a: solved.append(url) or SolveResult("<html></html>"),
    )
    result, _calls = _run(monkeypatch, get_impl, bypass_enabled=True, bypass=bypass)

    assert result.success is False
    assert solved == []


def test_redirect_to_a_configured_mirror_is_a_success(monkeypatch):
    def get_impl(_url: str) -> _FakeResponse:
        page = _ok_page()
        page.url = "https://1337x.st/home/"
        return page

    result, _calls = _run(monkeypatch, get_impl, bypass_enabled=False)

    assert result.success is True


def test_torznab_probe_follows_redirects(monkeypatch):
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

    assert result.success is True


def _solving_bypass(solved: list[str], final_url_of) -> SimpleNamespace:
    def solve(url: str, _timeout: float, _progress: object) -> SolveResult:
        solved.append(url)
        return SolveResult("<html></html>", final_url=final_url_of(url))

    return SimpleNamespace(
        config=SimpleNamespace(enabled=True),
        get_cached_session=lambda _domain: None,
        solve=solve,
    )


def test_solve_that_ends_on_another_domain_moves_to_the_next_mirror(monkeypatch):
    solved: list[str] = []
    bypass = _solving_bypass(
        solved, lambda url: "https://parked.example/" if "/1337x.to" in url else url
    )
    result, _calls = _run(
        monkeypatch, lambda _u: _cf_challenge(), bypass_enabled=True, bypass=bypass
    )

    assert result.success is True
    assert solved == ["https://1337x.to", "https://1337x.st"]


def test_solves_that_all_end_on_another_domain_are_not_a_success(monkeypatch):
    bypass = _solving_bypass([], lambda _url: "https://parked.example/")
    result, _calls = _run(
        monkeypatch, lambda _u: _cf_challenge(), bypass_enabled=True, bypass=bypass
    )

    assert result.success is False
    assert result.cloudflare_solved is False
    assert "not a configured mirror" in result.message


def test_fresh_solve_is_a_success(monkeypatch):
    bypass = SimpleNamespace(
        config=SimpleNamespace(enabled=True),
        get_cached_session=lambda _domain: None,
        solve=lambda *_a: SolveResult("<html></html>"),
    )
    result, _calls = _run(
        monkeypatch, lambda _u: _cf_challenge(), bypass_enabled=True, bypass=bypass
    )

    assert result.success is True
    assert result.cloudflare_solved is True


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
