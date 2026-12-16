"""Untrusted XML parsing: standard library plus an entity ban and an Expat floor."""

import xml.etree.ElementTree as ET

import pytest

from miramedia import xml_safety

_BILLION_LAUGHS = """<?xml version="1.0"?>
<!DOCTYPE lolz [
  <!ENTITY lol "lol">
  <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
  <!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">
  <!ENTITY lol4 "&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;">
]>
<lolz>&lol4;</lolz>
"""


def test_parses_a_plain_feed() -> None:
    root = xml_safety.fromstring(
        b"<rss><channel><item><title>A</title></item></channel></rss>"
    )
    assert root.findtext("channel/item/title") == "A"


def test_accepts_a_doctype_without_entities() -> None:
    root = xml_safety.fromstring('<!DOCTYPE rss><rss version="2.0"/>')
    assert root.get("version") == "2.0"


@pytest.mark.parametrize(
    "document",
    [
        '<!DOCTYPE r [<!ENTITY x "expanded">]><r>&x;</r>',
        '<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>',
        '<!DOCTYPE r [<!ENTITY % p SYSTEM "http://example.invalid/x.dtd"> %p;]><r/>',
        '<!DOCTYPE r [<!ENTITY u SYSTEM "x.png" NDATA png>]><r/>',
        _BILLION_LAUGHS,
    ],
)
def test_refuses_any_entity_declaration(document: str) -> None:
    with pytest.raises(xml_safety.XmlEntitiesForbiddenError):
        xml_safety.fromstring(document)


def test_malformed_xml_raises_parse_error_with_position() -> None:
    with pytest.raises(ET.ParseError) as info:
        xml_safety.fromstring("<rss><channel></rss>")
    assert info.value.position[0] == 1


def test_refuses_to_parse_with_an_old_expat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(xml_safety.expat, "version_info", (2, 7, 1))
    with pytest.raises(xml_safety.UnsafeXmlParserError):
        xml_safety.fromstring("<rss/>")


def test_runtime_expat_meets_the_floor() -> None:
    assert xml_safety.expat.version_info >= xml_safety.MIN_EXPAT_VERSION
