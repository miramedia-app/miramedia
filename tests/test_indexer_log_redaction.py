"""Regression tests for indexer and torrent-fetch credential redaction in logs."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx2
import pytest
import requests

from miramedia.cloudflare.bypass import CloudflareBypass
from miramedia.cloudflare.challenge import debug_dump_challenge
from miramedia.cloudflare.config import CloudflareConfig
from miramedia.indexers.backends.generic import GenericIndexer
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.service import IndexerService
from miramedia.indexers.sites.torznab_site import TorznabSite, TorznabSiteConfig
from miramedia.torrents.inspection import load_torrent

_FAKE_KEY = "FAKEKEY123"
_TORZNAB_ORIGIN = "http://torznab.example:9117"
_TORZNAB_PATH = "/api/v2.0/indexers/test/results/torznab/api"
_SITE_NAME = "test-torznab"


def _credentialized_torznab_url() -> str:
    return f"{_TORZNAB_ORIGIN}{_TORZNAB_PATH}?apikey={_FAKE_KEY}&t=movie&q=test"


def _connection_error_with_credential_url() -> requests.exceptions.ConnectionError:
    return requests.exceptions.ConnectionError(
        f"HTTPConnectionPool(host='torznab.example', port=9117): "
        f"Max retries exceeded with url: {_credentialized_torznab_url()}"
    )


def _assert_logs_safe(combined: str) -> None:
    assert _FAKE_KEY not in combined
    assert f"apikey={_FAKE_KEY}" not in combined
    assert "apikey=" not in combined


def _indexer_result(download_url: str) -> IndexerQueryResult:
    return IndexerQueryResult(
        title="Safe.Title",
        download_url=download_url,
        flags=[],
        size=1,
        usenet=False,
        age=0,
        indexer="test",
    )


def _make_torznab_site() -> TorznabSite:
    return TorznabSite(
        config=TorznabSiteConfig(
            name=_SITE_NAME,
            url=f"{_TORZNAB_ORIGIN}{_TORZNAB_PATH}",
            api_key=_FAKE_KEY,
        ),
    )


def test_torznab_site_search_failure_logs_redact_credential(
    caplog: pytest.LogCaptureFixture,
) -> None:
    site = _make_torznab_site()
    site._fetch = MagicMock(side_effect=_connection_error_with_credential_url())  # type: ignore[method-assign]

    with caplog.at_level(logging.ERROR, logger="miramedia.indexers.sites.torznab_site"):
        results = site.search("test query", category="movie")

    assert results == []
    _assert_logs_safe(caplog.text)
    assert _SITE_NAME in caplog.text
    assert "ConnectionError" in caplog.text


def test_cloudflare_fetch_runtime_error_redacts_query_string() -> None:
    site = TorznabSite(
        config=TorznabSiteConfig(
            name=_SITE_NAME,
            url=f"{_TORZNAB_ORIGIN}{_TORZNAB_PATH}",
            api_key=_FAKE_KEY,
            cloudflare_protected=True,
        ),
    )
    site._fetch_via_cloudflare_session = MagicMock(return_value=None)  # type: ignore[method-assign]
    site.bypass = None

    # A private endpoint with URL user information must be stopped before
    # either HTTP or a third-party browser receives the key.
    with pytest.raises(ValueError, match="unsafe_redirect") as exc_info:
        site._fetch(
            "http://URLUSERSECRET:URLPASSSECRET@torznab.example:9117/PRIVATEPASSKEY/api",
            params={"apikey": _FAKE_KEY, "t": "movie", "q": "test"},
        )

    message = str(exc_info.value)
    _assert_logs_safe(message)
    for secret in ("URLUSERSECRET", "URLPASSSECRET", "PRIVATEPASSKEY"):
        assert secret not in message


def test_url_log_helpers_return_origin_and_format_ipv6() -> None:
    from miramedia.cloudflare.challenge import bypass_log_url
    from miramedia.indexers.sites.base import _log_safe_url

    url = "http://user:pass@[2001:db8::1]:8090/path?token=secret#fragment"
    expected = "http://[2001:db8::1]:8090"

    assert _log_safe_url(url) == expected
    assert bypass_log_url(url) == expected


@pytest.mark.parametrize("outcome", ["exception", "challenge", "http_error"])
def test_cloudflare_session_logs_redact_query_string(
    outcome: str, caplog: pytest.LogCaptureFixture
) -> None:
    site = TorznabSite(
        config=TorznabSiteConfig(
            name=_SITE_NAME,
            url=f"{_TORZNAB_ORIGIN}{_TORZNAB_PATH}",
            api_key=_FAKE_KEY,
            cloudflare_protected=True,
        ),
    )

    class Response:
        def __init__(self) -> None:
            self.status_code = 403 if outcome == "challenge" else 500
            self.headers = {"server": "cloudflare"}
            self.text = "Just a moment..."

    class Session:
        def get(self, url: str, **_kwargs: object) -> Response:
            if outcome == "exception":
                msg = f"boom {url}"
                raise RuntimeError(msg)
            return Response()

    site._cf_session = Session()  # type: ignore[attr-defined]
    with caplog.at_level(logging.DEBUG):
        assert (
            site._fetch_via_cloudflare_session(
                f"http://URLUSERSECRET:URLPASSSECRET@torznab.example:9117/PRIVATEPASSKEY/api?apikey={_FAKE_KEY}",
                timeout=1,
            )
            is None
        )

    _assert_logs_safe(caplog.text)
    for secret in ("URLUSERSECRET", "URLPASSSECRET", "PRIVATEPASSKEY"):
        assert secret not in caplog.text
    assert "torznab.example:9117" in caplog.text


def test_disabled_cloudflare_bypass_logs_redact_query_string(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bypass = CloudflareBypass(CloudflareConfig(enabled=False))

    with caplog.at_level(logging.DEBUG):
        assert (
            bypass.solve(
                "http://URLUSERSECRET:URLPASSSECRET@t.example/PRIVATEPASSKEY/api?apikey=FAKEKEY123"
            )
            is None
        )

    _assert_logs_safe(caplog.text)
    for secret in ("URLUSERSECRET", "URLPASSSECRET", "PRIVATEPASSKEY"):
        assert secret not in caplog.text
    assert "http://t.example" in caplog.text


def test_cloudflare_debug_dump_logs_only_safe_metadata(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import asyncio
    import json

    secret_url = "http://URLUSERSECRET:URLPASSSECRET@t.example/PRIVATEPASSKEY/api?apikey=FAKEKEY123"
    result = json.dumps(
        {
            "webdriver": True,
            "iframeCount": 2,
            "cfIframe": [300, 250],
            "bodyLength": 30,
            "title": "PRIVATE_TITLE",
            "url": secret_url,
            "bodySnippet": "PRIVATE_BODY",
            "allIframes": [{"src": secret_url, "size": [10, 20]}],
        }
    )

    class Page:
        async def evaluate(self, *_args: object, **_kwargs: object) -> str:
            return result

    with caplog.at_level(logging.DEBUG):
        asyncio.run(debug_dump_challenge(Page(), secret_url))

    for secret in (
        "URLUSERSECRET",
        "URLPASSSECRET",
        "PRIVATEPASSKEY",
        _FAKE_KEY,
        "PRIVATE_TITLE",
        "PRIVATE_BODY",
    ):
        assert secret not in caplog.text
    assert "iframeCount" in caplog.text
    assert "cfIframe" in caplog.text


def test_site_test_unexpected_error_log_hides_exception_url(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import asyncio

    import miramedia.indexers.site_test as site_test
    import miramedia.indexers.sites.base as base

    secret_url = "http://URLUSERSECRET:URLPASSSECRET@t.example/PRIVATEPASSKEY/api?apikey=FAKEKEY123"
    site = SimpleNamespace(
        name="private",
        site_type="torznab",
        url=secret_url,
        api_key=_FAKE_KEY,
        cloudflare_protected=False,
    )

    def fail(url: str, **_kwargs: object) -> None:
        msg = f"request failed for {url}?apikey={_FAKE_KEY}"
        raise RuntimeError(msg)

    class Repo:
        async def update_site(self, *_args: object) -> None:
            pass

    monkeypatch.setattr(base, "_get_http_client", lambda: SimpleNamespace(get=fail))
    with caplog.at_level(logging.DEBUG):
        result = asyncio.run(site_test.run_site_test(site, "site-1", Repo()))

    assert result.success is False
    for secret in ("URLUSERSECRET", "URLPASSSECRET", "PRIVATEPASSKEY", _FAKE_KEY):
        assert secret not in caplog.text
    assert "http://t.example" in caplog.text


def test_torznab_probe_timeout_log_hides_path_and_query_credentials(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import asyncio

    import miramedia.indexers.site_test as site_test
    import miramedia.indexers.sites.base as base

    secret_path = "PRIVATEPASSKEY"
    site = SimpleNamespace(
        name="private",
        site_type="torznab",
        url=f"http://t.example/{secret_path}/api?apikey=FAKEKEY123",
        api_key="FAKEKEY123",
        cloudflare_protected=False,
    )

    def timeout(*_args: object, **_kwargs: object) -> None:
        raise httpx2.ReadTimeout("")  # noqa: EM101

    class Repo:
        async def update_site(self, *_args: object) -> None:
            pass

    monkeypatch.setattr(base, "_get_http_client", lambda: SimpleNamespace(get=timeout))
    with caplog.at_level(logging.DEBUG):
        result = asyncio.run(
            site_test.run_site_test(site, "site-1", Repo(), progress=None)
        )

    assert result.success is False
    assert "http://t.example" in caplog.text
    assert "FAKEKEY123" not in caplog.text
    assert secret_path not in caplog.text


class _FailingIndexer(GenericIndexer):
    def __init__(self) -> None:
        super().__init__(name="FailingIndexer")

    def search(
        self,
        query: str,  # noqa: ARG002
        is_tv: bool = False,  # noqa: ARG002
        on_site_result: object = None,  # noqa: ARG002
    ) -> list[IndexerQueryResult]:
        raise _connection_error_with_credential_url()

    def search_season(
        self,
        query: str,  # noqa: ARG002
        show: object,  # noqa: ARG002
        season_number: int,  # noqa: ARG002
    ) -> list[IndexerQueryResult]:
        raise _connection_error_with_credential_url()

    def search_movie(
        self,
        query: str,  # noqa: ARG002
        movie: object,  # noqa: ARG002
    ) -> list[IndexerQueryResult]:
        raise _connection_error_with_credential_url()


@pytest.mark.anyio
async def test_indexer_service_search_failure_logs_redact_credential(
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = IndexerService(indexer_repository=MagicMock())
    service.indexers = [_FailingIndexer()]
    service._initialized = True

    with caplog.at_level(logging.ERROR, logger="miramedia.indexers.service"):
        results = await service.search("test query", is_tv=False)

    assert results == []
    _assert_logs_safe(caplog.text)
    assert "FailingIndexer" in caplog.text
    assert "ConnectionError" in caplog.text


def test_load_torrent_download_failure_logs_redact_credential(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    completed = tmp_path / "completed"
    completed.mkdir()
    download_url = (
        f"http://tracker.example/{_FAKE_KEY}/file.torrent"
        f"?passkey={_FAKE_KEY}&apikey={_FAKE_KEY}"
    )

    monkeypatch.setattr(
        "miramedia.torrents.inspection.MiraMediaConfig",
        lambda: SimpleNamespace(
            misc=SimpleNamespace(
                effective_completed_path=completed,
                incomplete_torrent_path="",
                torrent_directory=str(completed),
            ),
            indexers=SimpleNamespace(timeout_seconds=5),
        ),
    )
    monkeypatch.setattr(
        "miramedia.torrents.inspection._guarded_fetch_torrent",
        lambda *_a, **_k: (_ for _ in ()).throw(
            requests.exceptions.HTTPError(f"404 Client Error for url: {download_url}")
        ),
    )

    with caplog.at_level(logging.ERROR, logger="miramedia.torrents.inspection"):
        with pytest.raises(requests.exceptions.HTTPError):
            load_torrent(_indexer_result(download_url))

    _assert_logs_safe(caplog.text)
    assert "http://tracker.example/" in caplog.text
    assert "HTTPError" in caplog.text


def test_url_user_information_never_reaches_site_or_mirror_json():
    from miramedia.exceptions import BadRequestError
    from miramedia.indexers.repository import _require_torznab_url
    from miramedia.indexers.schemas import (
        IndexerSiteRead,
        MirrorEntry,
        mask_indexer_site_read,
    )

    unsafe = "http://URLUSERSECRET:URLPASSSECRET@feed.example/torznab"
    with pytest.raises(BadRequestError):
        _require_torznab_url(unsafe)
    original = IndexerSiteRead.model_construct(
        url=unsafe,
        mirrors=[MirrorEntry(url=unsafe)],
        available_urls=[unsafe],
        api_key=_FAKE_KEY,
    )
    masked = mask_indexer_site_read(original)
    assert original.url == unsafe
    assert "SECRET" not in masked.model_dump_json()
    assert _FAKE_KEY not in masked.model_dump_json()


def test_live_request_log_never_exposes_params_or_private_paths(caplog, monkeypatch):
    from miramedia.indexers import health
    from miramedia.indexers.sites import base

    site = _make_torznab_site()
    site.url = _TORZNAB_ORIGIN + "/PRIVATEPASSKEY/api"

    def feed(_request):
        return httpx2.Response(200, text="<rss><channel/></rss>")

    with (
        httpx2.Client(transport=httpx2.MockTransport(feed)) as client,
        caplog.at_level(logging.INFO),
        health.collect(),
    ):
        monkeypatch.setattr(base, "_get_http_client", lambda: client)
        assert site.search("PRIVATEQUERY", category="movies") == []
    _assert_logs_safe(caplog.text)
    assert "PRIVATEPASSKEY" not in caplog.text
    assert "PRIVATEQUERY" not in caplog.text


def test_shared_http_client_keeps_connections_but_no_session_cookies(monkeypatch):
    from miramedia.indexers import health
    from miramedia.indexers.http_retry import bounded_request
    from miramedia.indexers.sites import base

    sent = []

    def reply(request):
        sent.append("cookie" in request.headers)
        return httpx2.Response(
            200, headers={"Set-Cookie": "session=synthetic; Path=/"}, text="ok"
        )

    monkeypatch.setattr(
        httpx2, "HTTPTransport", lambda **_kw: httpx2.MockTransport(reply)
    )
    with base._get_http_client.__wrapped__() as client:
        for _ in range(2):
            with health.collect():
                bounded_request(client, "https://provider.example/api", timeout=1)
        assert len(client.cookies) == 0
    assert sent == [False, False]
