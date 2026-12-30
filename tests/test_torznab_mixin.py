"""Tests for Torznab XML parsing hardening and naive-date handling."""

import pytest

from miramedia.indexers.backends.torznab_mixin import TorznabMixin
from miramedia.xml_safety import XmlEntitiesForbiddenError

_MINIMAL_USENET_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:atom="http://www.w3.org/2005/Atom"
     xmlns:torznab="http://torznab.com/schemas/2015/feed">
  <channel>
    <item>
      <title>Test NZB</title>
      <size>1048576</size>
      <enclosure url="http://example.com/file.nzb"
                 type="application/x-nzb"
                 length="1048576"/>
      <torznab:attr name="usenetdate" value="Mon, 01 Jan 2024 00:00:00 -0000"/>
    </item>
  </channel>
</rss>
"""

_MALICIOUS_ENTITY_XML = """\
<?xml version="1.0"?>
<!DOCTYPE rss [
  <!ENTITY xxe "expanded">
]>
<rss version="2.0">
  <channel></channel>
</rss>
"""


class _TorznabParser(TorznabMixin):
    pass


def test_naive_usenetdate_is_parsed_without_error():
    parser = _TorznabParser()
    results = parser.process_search_result(_MINIMAL_USENET_XML)

    assert len(results) == 1
    assert results[0].title == "Test NZB"
    assert results[0].usenet is True
    assert results[0].age is not None
    assert results[0].age > 0


def test_malicious_entity_xml_raises():
    parser = _TorznabParser()
    with pytest.raises(XmlEntitiesForbiddenError):
        parser.process_search_result(_MALICIOUS_ENTITY_XML)


@pytest.mark.parametrize(
    ("namespace", "mime", "usenet"),
    [
        ("http://torznab.com/schemas/2015/feed", "application/x-bittorrent", False),
        (
            "http://www.newznab.com/DTD/2010/feeds/attributes/",
            "application/x-nzb",
            True,
        ),
    ],
)
def test_size_from_feed_attribute_without_size_element(namespace, mime, usenet):
    xml = f"""
    <rss xmlns:feed="{namespace}"><channel><item>
      <title>Example</title>
      <enclosure url="https://example.org/file" type="{mime}" length="0"/>
      <feed:attr name="size" value="16936353885"/>
    </item></channel></rss>"""
    (result,) = _TorznabParser().process_search_result(xml)
    assert result.size == 16936353885
    assert result.usenet is usenet


def test_invalid_sizes_do_not_displace_a_valid_item():
    xml = """<rss xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>"""
    for fields in [
        "",
        '<torznab:attr name="size" value="unknown"/>',
        '<torznab:attr name="size" value="-1"/>',
        '<torznab:attr name="size" value="9223372036854775808"/>',
        "<size>-1</size>",
        "<size>9223372036854775808</size>",
        '<size>100</size><torznab:attr name="size" value="300"/>',
    ]:
        xml += f"""<item><title>Example</title>{fields}
            <enclosure url="https://example.org/file" type="application/x-bittorrent"/>
            </item>"""
    results = _TorznabParser().process_search_result(xml + "</channel></rss>")
    assert [result.size for result in results] == [100]


def test_bitmagnet_enclosure_is_a_torrent_in_both_paths():
    from miramedia.feeds.envelope import FeedTorznabParser

    digest = "ab" * 20
    xml = f"""<rss><channel><item><title>Open Film</title><size>500</size>
    <enclosure url="magnet:?xt=urn:btih:{digest}"
               type="application/x-bittorrent;x-scheme-handler/magnet"/>
    </item></channel></rss>"""
    (hit,) = TorznabMixin().process_search_result(xml)
    (entry,) = FeedTorznabParser().process_feed_search_result(xml)
    assert not hit.usenet
    assert not entry.result.usenet
    assert entry.info_hash == digest


@pytest.mark.parametrize(
    ("mime", "target", "reported"),
    [
        ("application/x-bittorrent-other", "https://example.org/a", ""),
        ("application/octet-stream", "magnet:?xt=urn:btih:" + "ab" * 20, ""),
        ("application/x-nzb", "magnet:?xt=urn:btih:" + "ab" * 20, ""),
        ("application/x-bittorrent", "magnet:?xt=urn:btih:bad", ""),
        ("application/x-bittorrent", "magnet:?xt=urn:btih:" + "ab" * 20, "cd" * 20),
        (
            "application/x-bittorrent",
            "magnet:?xt=urn:btih:" + "ab" * 20 + "&amp;xt=urn:btih:" + "cd" * 20,
            "",
        ),
        ("application/x-bittorrent", "file:///tmp/example", ""),
        ("application/x-nzb", "ftp://example.org/file.nzb", ""),
        ("application/x-nzb", "http://user:private@example.org/a", ""),
        ("application/x-bittorrent", "https://example.org:99999/a", ""),
        ("application/x-bittorrent", "//example.org/file", ""),
    ],
)
def test_unsupported_enclosures_stay_out_of_both_queues(mime, target, reported, caplog):
    from miramedia.feeds.envelope import FeedTorznabParser

    xml = f"""<rss xmlns:t="http://torznab.com/schemas/2015/feed"><channel>
    <item><title>Open Film</title><size>500</size>
    <enclosure url="{target}" type="{mime}"/>
    <t:attr name="infohash" value="{reported}"/>
    </item></channel></rss>"""
    assert TorznabMixin().process_search_result(xml) == []
    assert FeedTorznabParser().process_feed_search_result(xml) == []
    assert target not in caplog.text


@pytest.mark.parametrize(
    "body",
    [
        "<error description='PRIVATE'/>",
        "<html/>",
        "<rss/>",
        "<rss><channel><error/></channel></rss>",
    ],
)
def test_only_a_real_rss_channel_counts_as_a_successful_response(body):
    from miramedia.feeds.envelope import FeedTorznabParser

    for parse in (
        TorznabMixin().process_search_result,
        FeedTorznabParser().process_feed_search_result,
    ):
        assert parse("<rss><channel/></rss>") == []
        with pytest.raises(ValueError, match="Torznab") as exc:
            parse(body)
        assert "PRIVATE" not in str(exc.value)


def test_compound_type_preserves_torrent_flags_and_normalizes_case():
    xml = """<rss xmlns:t="http://torznab.com/schemas/2015/feed"><channel>
    <item><title>Open Film</title><size>500</size>
    <enclosure url="https://example.org/a" type="Application/X-Bittorrent ; x-scheme-handler/magnet"/>
    <t:attr name="seeders" value="3"/><t:attr name="downloadvolumefactor" value="0"/>
    </item></channel></rss>"""
    (hit,) = TorznabMixin().process_search_result(xml)
    assert not hit.usenet
    assert hit.seeders == 3
    assert hit.flags == ["freeleech"]
