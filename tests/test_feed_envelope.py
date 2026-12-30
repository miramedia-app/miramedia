"""Tests for feed envelope parsing from Torznab XML."""

import re
from collections.abc import Callable
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import httpx2
import pytest
import requests
from requests.adapters import HTTPAdapter
from urllib3 import HTTPResponse

from miramedia.feeds import poller
from miramedia.feeds.envelope import FeedTorznabParser
from miramedia.feeds.poller import FeedPoller, FeedPollResult
from miramedia.feeds.redact import redact_download_url, redact_provider_guid
from miramedia.indexers.schemas import IndexerSiteId, IndexerSiteRead
from miramedia.indexers.sites.eztv import EztvSite

_TORZNAB_FEED_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:torznab="http://torznab.com/schemas/2015/feed">
  <channel>
    <item>
      <title>Test Movie 2020 1080p</title>
      <guid isPermaLink="false">abc-guid-123</guid>
      <pubDate>Mon, 15 Jan 2024 12:00:00 +0000</pubDate>
      <size>2147483648</size>
      <category>2000</category>
      <enclosure url="magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&amp;dn=test"
                 type="application/x-bittorrent"
                 length="2147483648"/>
      <torznab:attr name="seeders" value="42"/>
      <torznab:attr name="imdbid" value="tt1234567"/>
      <torznab:attr name="infohash" value="0123456789abcdef0123456789abcdef01234567"/>
    </item>
  </channel>
</rss>
"""


def test_feed_envelope_preserves_guid_pubdate_infohash():
    parser = FeedTorznabParser()
    envelopes = parser.process_feed_search_result(_TORZNAB_FEED_XML)
    assert len(envelopes) == 1
    envelope = envelopes[0]
    assert envelope.provider_guid == "abc-guid-123"
    assert envelope.pub_date is not None
    assert envelope.pub_date.tzinfo is not None
    assert envelope.info_hash == "0123456789abcdef0123456789abcdef01234567"
    assert envelope.imdb_id == "tt1234567"
    assert envelopes[0].result.title == "Test Movie 2020 1080p"
    assert envelopes[0].result.seeders == 42


@pytest.mark.parametrize(
    "url",
    [
        "https://host.example:8443/download/123/SECRET/file.torrent",
        "https://host.example:8443/rss/SECRET",
        "https://host.example:8443/dl?torrent_pass=SECRET&id=1",
        "https://host.example:8443/dl?apikey=SECRET",
        "https://host.example:8443/dl;SECRET?id=1#SECRET",
        "https://SECRET:SECRET@host.example:8443/dl",
        "https://user@SECRET@host.example:8443/dl",
    ],
)
def test_redact_download_url_keeps_only_origin_and_fingerprint(url: str):
    redacted = redact_download_url(url)
    assert re.fullmatch(r"https://host\.example:8443/sha256:[0-9a-f]{64}", redacted)


def test_redact_download_url_separates_items_of_one_host():
    urls = [
        "http://host.example/dl/1/SECRET",
        "http://host.example/dl/2/SECRET",
        "http://host.example/dl?id=1",
        "http://host.example/dl?id=2",
    ]
    assert len({redact_download_url(url) for url in urls}) == len(urls)


def test_redact_download_url_ignores_changed_known_credentials():
    first = "http://old_user:old_pass@host.example/dl?id=1&apikey=old"
    second = "http://host.example/dl?id=1&apikey=new"
    assert redact_download_url(first) == redact_download_url(second)


@pytest.mark.parametrize(
    "origin",
    [
        "https://[::1]:8080",
        "https://[2001:db8::1]",
        "https://MixedCase.Host:8443",
        "http://host:99999",
    ],
)
def test_redact_download_url_preserves_origin(origin: str):
    redacted = redact_download_url(f"{origin}/path")
    assert redacted.rpartition("/")[0] == origin


@pytest.mark.parametrize(
    "guid",
    [
        "https://host.example/dl/1/SECRET",
        "HTTPS://host.example/dl?passkey=SECRET",
        "host.example/dl/SECRET",
        "https%3A%2F%2Fhost.example%2FSECRET",
        "magnet:?xt=urn:btih:abc&tr=http://host.example/SECRET/announce",
    ],
)
def test_redact_provider_guid_fingerprints_urls(guid: str):
    redacted = redact_provider_guid(guid)
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", redacted)
    assert redact_provider_guid(guid) == redacted
    assert redact_provider_guid(f"{guid}2") != redacted


def test_redact_provider_guid_keeps_opaque_id():
    assert redact_provider_guid("abc-guid-123") == "abc-guid-123"


def test_redact_download_url_empty_input():
    assert redact_download_url("") == ""


def test_redact_download_url_unsupported_scheme():
    assert redact_download_url("ftp://user:pass@host.example/file") == "<redacted>"


def test_redact_download_url_missing_host():
    assert redact_download_url("http:///path") == "<redacted>"


def test_redact_download_url_unmatched_brackets():
    assert redact_download_url("http://[") == "<redacted>"


def test_redact_download_url_magnet_unchanged_policy():
    magnet = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=test"
    redacted = redact_download_url(magnet)
    assert redacted.startswith("magnet:?xt=urn:btih:")
    assert "0123456789abcdef0123456789abcdef01234567" in redacted
    assert "dn=test" not in redacted


def test_future_pubdate_clamped():
    parser = FeedTorznabParser()
    future = datetime.now(UTC).replace(year=2099)
    xml = _TORZNAB_FEED_XML.replace(
        "Mon, 15 Jan 2024 12:00:00 +0000",
        future.strftime("%a, %d %b %Y %H:%M:%S +0000"),
    )
    envelope = parser.process_feed_search_result(xml)[0]
    assert envelope.pub_date is not None
    assert envelope.pub_date <= datetime.now(UTC)


class _CountingBody(BytesIO):
    """Response body that records how many bytes the client took."""

    taken = 0

    def read(self, amount: int | None = -1, /) -> bytes:
        chunk = super().read(amount)
        self.taken += len(chunk)
        return chunk


class _FeedServer:
    """Answers at the transport layer, so the real redirect code of requests runs."""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[int, dict[str, str], bytes]] = {}
        self.requests: list[requests.PreparedRequest] = []
        self.bodies: list[_CountingBody] = []

    def send(
        self, adapter: HTTPAdapter, request: requests.PreparedRequest, **_kwargs: object
    ) -> requests.Response:
        self.requests.append(request)
        assert request.url is not None
        status, headers, content = self.answers[request.url.partition("?")[0]]
        body = _CountingBody(content)
        self.bodies.append(body)
        raw = HTTPResponse(
            body=body, status=status, headers=headers, preload_content=False
        )
        return adapter.build_response(request, raw)


@pytest.fixture
def feed_server(monkeypatch: pytest.MonkeyPatch) -> _FeedServer:
    server = _FeedServer()
    monkeypatch.setattr(
        HTTPAdapter,
        "send",
        lambda adapter, request, **kwargs: server.send(adapter, request, **kwargs),
    )
    source = SimpleNamespace(url="http://feed.example", api_key="SECRET")
    monkeypatch.setattr(
        poller,
        "MiraMediaConfig",
        lambda: SimpleNamespace(
            indexers=SimpleNamespace(jackett=source, prowlarr=source, timeout_seconds=5)
        ),
    )
    return server


_JACKETT_URL = "http://feed.example/api/v2.0/indexers/idx/results/torznab/api"
_PROWLARR_URL = "http://feed.example/api/v1/indexer/7/newznab"
_PROWLARR_LIST_URL = "http://feed.example/api/v1/indexer"


def _poll_site() -> FeedPollResult:
    return FeedPoller().poll_torznab_site(
        IndexerSiteRead(
            id=IndexerSiteId(uuid4()),
            name="Owner feed",
            site_type="torznab",
            enabled=True,
            is_preloaded=False,
            supports_movies=True,
            supports_tv=True,
            cloudflare_protected=False,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            url=_JACKETT_URL,
            api_key="SECRET",
            categories_movies="2000",
            categories_tv="5000",
        )
    )


_POLLS = pytest.mark.parametrize(
    ("url", "poll"),
    [
        (_JACKETT_URL, lambda: FeedPoller().poll_jackett("idx")),
        (_PROWLARR_URL, lambda: FeedPoller().poll_prowlarr(7)),
        (_JACKETT_URL, _poll_site),
    ],
    ids=["jackett", "prowlarr", "torznab"],
)


@_POLLS
@pytest.mark.parametrize(
    "location",
    [
        "http://evil.example/feed?apikey=SECRET",
        "//evil.example/feed",
        "https://feed.example/moved",
        "http://user:SECRET@feed.example/moved",
        "http://feed.example:8081/feed",
    ],
)
def test_poll_refuses_redirect_to_another_origin(
    feed_server: _FeedServer,
    url: str,
    poll: Callable[[], FeedPollResult],
    location: str,
):
    feed_server.answers = {
        url: (302, {"Location": location}, b""),
        "http://evil.example/feed": (200, {}, _TORZNAB_FEED_XML.encode()),
        "http://feed.example:8081/feed": (200, {}, _TORZNAB_FEED_XML.encode()),
    }

    result = poll()

    assert len(feed_server.requests) == 1
    assert result.envelopes == []
    assert result.http_error
    assert "SECRET" not in result.http_error


@_POLLS
@pytest.mark.parametrize("target", ["/moved", "http://feed.example/moved"])
def test_poll_follows_redirect_on_the_same_origin(
    feed_server: _FeedServer,
    url: str,
    poll: Callable[[], FeedPollResult],
    target: str,
):
    feed_server.answers = {
        url: (302, {"Location": target}, b""),
        "http://feed.example/moved": (200, {}, _TORZNAB_FEED_XML.encode()),
    }

    result = poll()

    assert result.http_error is None
    assert [e.provider_guid for e in result.envelopes] == ["abc-guid-123"]


@_POLLS
def test_poll_refuses_body_above_limit(
    feed_server: _FeedServer,
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    poll: Callable[[], FeedPollResult],
):
    body = _TORZNAB_FEED_XML.encode()
    feed_server.answers = {url: (200, {}, body)}
    monkeypatch.setattr(poller, "_MAX_FEED_BYTES", len(body), raising=False)
    assert len(poll().envelopes) == 1

    monkeypatch.setattr(poller, "_MAX_FEED_BYTES", len(body) - 1, raising=False)
    result = poll()

    assert result.envelopes == []
    assert result.http_error


def test_poll_stops_reading_a_large_body(feed_server: _FeedServer):
    size = 40 * 1024 * 1024
    feed_server.answers = {_JACKETT_URL: (200, {}, bytes(size))}

    result = FeedPoller().poll_jackett("idx")

    assert result.http_error
    assert 0 < feed_server.bodies[0].taken < size


def test_poll_does_not_read_the_body_of_a_redirect(feed_server: _FeedServer):
    feed_server.answers = {
        _JACKETT_URL: (302, {"Location": "/moved"}, bytes(1024 * 1024)),
        "http://feed.example/moved": (404, {}, b""),
    }

    result = FeedPoller().poll_jackett("idx")

    assert result.http_error == "HTTP 404"
    assert feed_server.bodies[0].taken == 0


def test_poll_parse_error_does_not_repeat_feed_content(feed_server: _FeedServer):
    body = b'<!DOCTYPE rss SYSTEM "feed.dtd"><rss>&SECRET;</rss>'
    feed_server.answers = {_JACKETT_URL: (200, {}, body)}

    result = FeedPoller().poll_jackett("idx")

    assert result.parse_error
    assert "SECRET" not in result.parse_error


def test_prowlarr_indexer_list_does_not_send_key_to_another_origin(
    feed_server: _FeedServer,
):
    listing = b'[{"id": 7, "name": "idx"}]'
    feed_server.answers = {
        _PROWLARR_LIST_URL: (302, {"Location": "http://evil.example/list"}, b""),
        "http://evil.example/list": (200, {}, listing),
    }
    assert poller.prowlarr_feed_indexer_ids() is None
    assert len(feed_server.requests) == 1

    feed_server.answers = {_PROWLARR_LIST_URL: (200, {}, listing)}
    assert poller.prowlarr_feed_indexer_ids() == [(7, "idx")]


def test_values_that_do_not_fit_their_columns_do_not_fail_the_page():
    def item(guid: str, size: int, info_hash: str, tmdb_id: str) -> str:
        return f"""<item><title>Alpha 2020 1080p</title><guid>{guid}</guid>
        <size>{size}</size><prowlarrindexer>{"i" * 300}</prowlarrindexer>
        <enclosure url="https://t.example/a" type="application/x-bittorrent"/>
        <torznab:attr name="infohash" value="{info_hash}"/>
        <torznab:attr name="tmdbid" value="{tmdb_id}"/></item>"""

    xml = (
        '<rss xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>'
        + item("g1", 1, "a" * 65, "9" * 33)
        + item("g2", 2**63, "b" * 40, "1")
        + "</channel></rss>"
    )

    (envelope,) = FeedTorznabParser().process_feed_search_result(xml)

    assert envelope.provider_guid == "g1"
    assert envelope.info_hash is None
    assert envelope.tmdb_id is None
    assert len(envelope.result.indexer or "") == 128


def test_a_long_guid_becomes_a_stable_fingerprint():
    guid = "g" * 513
    assert redact_provider_guid(guid) == redact_provider_guid(guid)
    assert redact_provider_guid(guid) != redact_provider_guid(guid + "h")
    assert len(redact_provider_guid(guid)) <= 512
    assert redact_provider_guid("g" * 512) == "g" * 512


def test_a_built_in_site_becomes_a_page_of_the_feed(monkeypatch: pytest.MonkeyPatch):
    info_hash = "0123456789abcdef0123456789abcdef01234567"
    now = datetime.now(UTC)
    row = {
        "id": uuid4(),
        "name": "eztv",
        "site_type": "native",
        "url": "https://eztv.example",
        "supports_tv": True,
        "supports_movies": False,
        "categories_tv": "",
        "categories_movies": "",
        "cloudflare_protected": False,
        "enabled": True,
        "is_preloaded": True,
        "created_at": now,
        "updated_at": now,
    }
    site = IndexerSiteRead.model_validate(row)
    payload = {
        "torrents": [
            {
                "filename": "Alpha.S01E02.1080p.mkv",
                "hash": info_hash,
                "size_bytes": "5",
                "date_released_unix": int(now.timestamp()) - 2 * 86_400,
            }
        ]
    }
    monkeypatch.setattr(EztvSite, "_fetch_json", lambda *_a, **_k: payload)

    (envelope,) = FeedPoller().poll_native_site(site).envelopes

    assert envelope.result.title == "Alpha.S01E02.1080p.mkv"
    assert envelope.info_hash == info_hash
    assert envelope.provider_guid is None
    assert envelope.pub_date is not None
    assert (now - envelope.pub_date).days in (1, 2)

    def _down(*_a: object, **_k: object) -> dict:
        msg = "https://eztv.example is down"
        raise httpx2.ConnectError(msg)

    monkeypatch.setattr(EztvSite, "_fetch_json", _down)
    assert FeedPoller().poll_native_site(site) == FeedPollResult(
        envelopes=[], http_error="ConnectError"
    )


def test_poll_stops_a_slow_body(
    feed_server: _FeedServer, monkeypatch: pytest.MonkeyPatch
):
    feed_server.answers = {_JACKETT_URL: (200, {}, _TORZNAB_FEED_XML.encode())}
    monkeypatch.setattr(poller, "_MAX_FEED_SECONDS", -1.0)

    result = FeedPoller().poll_jackett("idx")

    assert result.envelopes == []
    assert result.http_error


def test_feed_accepts_attribute_only_size_above_four_gib_and_skips_missing_size():
    xml = """<rss xmlns:t="http://torznab.com/schemas/2015/feed"><channel>
    <item><title>Test</title><t:attr name="size" value="5000000000"/>
    <enclosure url="https://example.org/a" type="application/x-bittorrent"/></item>
    <item><title>Invalid</title><enclosure url="https://example.org/b" type="application/x-bittorrent"/></item>
    </channel></rss>"""
    (entry,) = FeedTorznabParser().process_feed_search_result(xml)
    assert entry.result.size == 5_000_000_000


def test_feed_keeps_the_bitmagnet_hash_with_a_compound_enclosure():
    xml = _TORZNAB_FEED_XML.replace(
        "application/x-bittorrent", "application/x-bittorrent;x-scheme-handler/magnet"
    )
    (entry,) = FeedTorznabParser().process_feed_search_result(xml)
    assert entry.info_hash == "0123456789abcdef0123456789abcdef01234567"
    assert entry.result.seeders == 42
    assert not entry.result.usenet


def test_feed_rejects_embedded_credentials_before_opening_a_connection(feed_server):
    from miramedia.indexers import health

    with health.collect("latest") as attempt:
        result = FeedPoller()._get_torznab(
            "http://user:SECRET@feed.example/moved", {}, timeout=1
        )
    assert not feed_server.requests
    assert result.http_error
    assert "SECRET" not in result.http_error
    assert attempt.reason == "unsafe_redirect"
