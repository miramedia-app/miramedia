"""Parse Torznab/Newznab RSS items into feed envelopes."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import Element

import libtorrent

from miramedia import xml_safety
from miramedia.feeds.schemas import FeedEnvelope
from miramedia.indexers.backends.torznab_mixin import (
    parse_torznab_item,
    torznab_attrs,
)
from miramedia.indexers.schemas import IndexerQueryResult

log = logging.getLogger(__name__)

# Limits of the ``feed_item`` columns. One bad item must not fail its page.
_MAX_EXTERNAL_ID_CHARS = 32
_MAX_INFO_HASH_CHARS = 64
_MAX_INDEXER_CHARS = 128
_MAX_SIZE = 2**63 - 1


def _parse_date(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        published = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    return published if published.tzinfo else published.replace(tzinfo=UTC)


def _clamp_future_pub_date(pub_date: datetime | None) -> datetime | None:
    if pub_date is None:
        return None
    now = datetime.now(UTC)
    if pub_date > now:
        return now
    return pub_date


def _info_hash_from_magnet(url: str) -> str | None:
    if not url.startswith("magnet:"):
        return None
    try:
        return str(libtorrent.parse_magnet_uri(url).info_hash).lower()
    except Exception:  # noqa: BLE001
        return None


def _fitting(value: str | None, max_chars: int) -> str | None:
    """Return the value, or ``None`` when it is empty or cannot be a real ID."""
    return value if value and len(value) <= max_chars else None


def envelope_from_result(result: IndexerQueryResult) -> FeedEnvelope:
    """Wrap a release of a built-in site. It has an age in days, and no GUID."""
    published = None
    if result.age is not None:
        published = datetime.now(UTC) - timedelta(days=result.age)
    return FeedEnvelope(
        result=result,
        pub_date=published,
        info_hash=_info_hash_from_magnet(result.download_url),
    )


class FeedTorznabParser:
    """Reads Torznab items and keeps the GUID and IDs for feed observation."""

    def process_feed_search_result(self, xml: str | bytes) -> list[FeedEnvelope]:
        envelopes: list[FeedEnvelope] = []
        xml_tree = xml_safety.fromstring(xml)
        for item in xml_tree.findall("channel/item"):
            try:
                envelope = self._parse_feed_item(item)
                if envelope is not None:
                    envelopes.append(envelope)
            except Exception:
                log.exception("Feed Torznab item parse failed")
        return envelopes

    def _parse_feed_item(self, item: Element) -> FeedEnvelope | None:
        attrs = torznab_attrs(item)
        result = parse_torznab_item(item, attrs)
        if result is None or not 0 <= result.size <= _MAX_SIZE:
            return None
        if result.indexer:
            result.indexer = result.indexer[:_MAX_INDEXER_CHARS]

        pub_date = _parse_date(item.findtext("pubDate"))
        if pub_date is None and result.usenet:
            pub_date = _parse_date(attrs.get("usenetdate"))

        info_hash = _fitting(
            attrs.get("infohash") or attrs.get("info_hash"), _MAX_INFO_HASH_CHARS
        )
        if info_hash:
            info_hash = info_hash.lower()
        else:
            info_hash = _info_hash_from_magnet(result.download_url)

        categories = [cat.text for cat in item.findall("category") if cat.text]
        if attrs.get("category"):
            categories.append(attrs["category"])

        imdb_id = attrs.get("imdb") or attrs.get("imdbid")
        tmdb_id = attrs.get("tmdb") or attrs.get("tmdbid")
        tvdb_id = attrs.get("tvdb") or attrs.get("tvdbid")

        return FeedEnvelope(
            result=result,
            provider_guid=item.findtext("guid") or None,
            pub_date=_clamp_future_pub_date(pub_date),
            info_hash=info_hash,
            imdb_id=_fitting(imdb_id, _MAX_EXTERNAL_ID_CHARS),
            tmdb_id=_fitting(tmdb_id, _MAX_EXTERNAL_ID_CHARS),
            tvdb_id=_fitting(tvdb_id, _MAX_EXTERNAL_ID_CHARS),
            categories=categories,
        )
