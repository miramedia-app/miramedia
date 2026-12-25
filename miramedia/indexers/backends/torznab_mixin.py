import logging
from xml.etree.ElementTree import Element

from miramedia import xml_safety
from miramedia.indexers.age import age_from_rfc822
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders

log = logging.getLogger(__name__)

# Torrent indexers use the first namespace, usenet indexers the second one.
_ATTR_TAGS = (
    "{http://torznab.com/schemas/2015/feed}attr",
    "{http://www.newznab.com/DTD/2010/feeds/attributes/}attr",
)
_DOWNLOAD_FACTOR_FLAGS = {
    0.0: "freeleech",
    0.25: "freeleech25",
    0.5: "halfleech",
    0.75: "freeleech75",
}


def torznab_attrs(item: Element) -> dict[str, str]:
    """The ``torznab:attr`` and ``newznab:attr`` values by lowercase name."""
    return {
        attribute.attrib.get("name", "").lower(): attribute.attrib.get("value", "")
        for tag in _ATTR_TAGS
        for attribute in item.findall(tag)
    }


def _factor(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def parse_torznab_item(
    item: Element, attrs: dict[str, str]
) -> IndexerQueryResult | None:
    """Map one RSS item. ``None`` when it has no download or no valid size."""
    title = item.findtext("title") or "unknown"
    enclosure = item.find("enclosure")
    if enclosure is None or not enclosure.attrib.get("url"):
        log.warning("Torznab item %s has no enclosure, skipping.", title)
        return None
    try:
        size = int(item.findtext("size") or "")
    except ValueError:
        log.warning("Torznab item %s has no valid size, skipping.", title)
        return None

    usenet = enclosure.attrib.get("type") != "application/x-bittorrent"
    flags: list[str] = []
    seeders: int | None = None
    if not usenet:
        seeders = parse_seeders(attrs.get("seeders"))
        download_factor = _factor(attrs.get("downloadvolumefactor"))
        if download_factor in _DOWNLOAD_FACTOR_FLAGS:
            flags.append(_DOWNLOAD_FACTOR_FLAGS[download_factor])
        if _factor(attrs.get("uploadvolumefactor")) == 2:
            flags.append("doubleupload")

    age = age_from_rfc822(attrs.get("usenetdate")) if usenet else None
    if age is None:
        age = age_from_rfc822(item.findtext("pubDate"))

    return IndexerQueryResult(
        title=title,
        download_url=enclosure.attrib["url"],
        seeders=seeders,
        flags=flags,
        size=size,
        usenet=usenet,
        age=age,
        indexer=item.findtext("prowlarrindexer")
        or item.findtext("jackettindexer")
        or "unknown",
    )


class TorznabMixin:
    def process_search_result(self, xml: str | bytes) -> list[IndexerQueryResult]:
        results: list[IndexerQueryResult] = []
        for item in xml_safety.fromstring(xml).findall("channel/item"):
            try:
                result = parse_torznab_item(item, torznab_attrs(item))
            except Exception:
                log.exception("1 Torznab search result failed")
                continue
            if result is not None:
                results.append(result)
        return results
