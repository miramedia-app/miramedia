"""Tests for feed envelope parsing from Torznab XML."""

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest

from miramedia.feeds.envelope import FeedTorznabParser
from miramedia.feeds.redact import redact_download_url

_SYNTH_USER = "synthetic_feed_user"
_SYNTH_PASS = "synthetic_feed_pass"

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


def test_redact_download_url_strips_apikey():
    url = "http://tracker.example/torrent?apikey=secret123&passkey=abc"
    redacted = redact_download_url(url)
    assert "secret123" not in redacted
    assert "abc" not in redacted or "<redacted>" in redacted
    assert "apikey" in redacted


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            f"http://{_SYNTH_USER}:{_SYNTH_PASS}@host.example/torrent?keep=1",
            "http://host.example/torrent?keep=1",
        ),
        (
            f"http://{_SYNTH_USER}@host.example/torrent",
            "http://host.example/torrent",
        ),
        (
            f"http://:{_SYNTH_PASS}@host.example/",
            "http://host.example/",
        ),
        (
            "http://user%40name:pass%40word@host.example/path?q=1",
            "http://host.example/path?q=1",
        ),
        (
            f"http://{_SYNTH_USER}@{_SYNTH_PASS}@host.example/path",
            "http://host.example/path",
        ),
    ],
    ids=[
        "redact_userinfo_username_password",
        "redact_userinfo_username_only",
        "redact_userinfo_password_only",
        "redact_userinfo_percent_encoded",
        "redact_userinfo_multiple_delimiters",
    ],
)
def test_redact_download_url_strips_url_userinfo(url: str, expected: str):
    redacted = redact_download_url(url)
    assert _SYNTH_USER not in redacted
    assert _SYNTH_PASS not in redacted
    assert "user%40name" not in redacted
    assert "pass%40word" not in redacted
    assert redacted == expected


def test_redact_download_url_userinfo_and_sensitive_query():
    url = (
        f"http://{_SYNTH_USER}:{_SYNTH_PASS}@host.example/dl"
        f"?apikey=secret123&keep=visible"
    )
    redacted = redact_download_url(url)
    assert _SYNTH_USER not in redacted
    assert _SYNTH_PASS not in redacted
    assert "secret123" not in redacted
    parsed = urlparse(redacted)
    assert parsed.netloc == "host.example"
    assert parse_qs(parsed.query) == {"apikey": ["<redacted>"], "keep": ["visible"]}


def test_redact_download_url_preserves_ipv6_with_port():
    url = "https://[::1]:8080/path"
    assert redact_download_url(url) == url


def test_redact_download_url_preserves_ipv6_without_port():
    url = "https://[::1]/path"
    assert redact_download_url(url) == url


def test_redact_download_url_preserves_mixed_case_host_and_port():
    url = "https://MixedCase.Host:8443/foo"
    assert redact_download_url(url) == url


def test_redact_download_url_no_userinfo_unchanged_authority():
    url = "http://tracker.example:8080/torrent"
    assert redact_download_url(url) == url


def test_redact_download_url_strips_userinfo_from_bracketed_ipv6():
    url = "http://user:pass@[2001:db8::1]:443/foo"
    assert redact_download_url(url) == "http://[2001:db8::1]:443/foo"


def test_redact_download_url_empty_input():
    assert redact_download_url("") == ""


def test_redact_download_url_unsupported_scheme():
    assert redact_download_url("ftp://user:pass@host.example/file") == "<redacted>"


def test_redact_download_url_missing_host():
    assert redact_download_url("http:///path") == "<redacted>"


def test_redact_download_url_unmatched_brackets():
    assert redact_download_url("http://[") == "<redacted>"


def test_redact_download_url_invalid_port_text_unchanged():
    url = "http://host:99999/path"
    assert redact_download_url(url) == url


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
