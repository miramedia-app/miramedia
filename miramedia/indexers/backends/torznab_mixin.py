import logging
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element

from miramedia import xml_safety
from miramedia.indexers.age import age_from_rfc822
from miramedia.indexers.release_identity import canonical_btih, public_btih
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders

log = logging.getLogger(__name__)

_MAX_BIGINT = 2**63 - 1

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


def torznab_channel(xml: str | bytes) -> Element:
    """Only an RSS channel can represent an empty search or feed."""
    root = xml_safety.fromstring(xml)
    channel = root.find("channel")
    if root.tag != "rss" or channel is None or root.find(".//error") is not None:
        msg = "Invalid Torznab response"
        raise ValueError(msg)
    return channel


def torznab_values(item: Element, *names: str) -> list[str]:
    """Keep all occurrences for values such as category and info hash."""
    return [
        attr.get("value", "")
        for attr in item
        if attr.tag in _ATTR_TAGS and attr.get("name", "").lower() in names
    ]


def estimated_swarm(channel: Element) -> bool:
    """The default bitmagnet profile reports DHT estimates, not verified peers."""
    return (channel.findtext("title") or "").strip().casefold() == "bitmagnet"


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


def _valid_download(item: Element, url: str, *, usenet: bool) -> bool:
    if not url or any(c.isspace() or ord(c) < 32 for c in url):
        return False
    if url.startswith("magnet:"):
        if usenet:
            return False
        digest = public_btih(url)
        return digest is not None and all(
            canonical_btih(value) == digest
            for value in torznab_values(item, "infohash", "info_hash")
        )
    try:
        parts = urlsplit(url)
        return (
            parts.scheme in {"http", "https"}
            and bool(parts.hostname)
            and parts.username is None
            and parts.port != 0
            and "\\" not in parts.netloc
        )
    except ValueError:
        return False


def parse_torznab_item(
    item: Element, attrs: dict[str, str], *, estimated: bool = False
) -> IndexerQueryResult | None:
    """Map one RSS item. ``None`` when it has no download or no valid size."""
    title = item.findtext("title") or "unknown"
    enclosure = item.find("enclosure")
    if enclosure is None:
        return None
    # bitmagnet appends a scheme handler after the base MIME type.
    media_type = enclosure.get("type", "").partition(";")[0].strip().casefold()
    usenet = media_type in {"application/x-nzb", "application/nzb"}
    url = enclosure.get("url", "")
    if (not usenet and media_type != "application/x-bittorrent") or not _valid_download(
        item, url, usenet=usenet
    ):
        return None
    # Some feeds (e.g. Anime Tosho) publish the byte count only as a
    # namespaced attribute. Enclosure length can be zero even for those files.
    try:
        size = int(item.findtext("size") or attrs.get("size", ""))
    except ValueError:
        size = -1
    if not 0 <= size <= _MAX_BIGINT:
        return None

    flags: list[str] = []
    seeders: int | None = None
    if not usenet:
        seeders = parse_seeders(attrs.get("seeders"))
        if estimated and seeders is not None:
            flags.append(f"estimated-seeders:{seeders}")
            seeders = None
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
        download_url=url,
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
        channel = torznab_channel(xml)
        estimated = estimated_swarm(channel)
        for item in channel.findall("item"):
            try:
                result = parse_torznab_item(
                    item, torznab_attrs(item), estimated=estimated
                )
            except (ValueError, TypeError, OverflowError):
                log.debug("Skipped invalid Torznab search result")
                continue
            if result is not None:
                results.append(result)
        return results
