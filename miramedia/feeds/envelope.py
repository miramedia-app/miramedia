"""Parse Torznab/Newznab RSS items into feed envelopes."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import Element

import libtorrent

from miramedia import xml_safety
from miramedia.feeds.schemas import FeedEnvelope
from miramedia.indexers.backends.torznab_mixin import (
    parse_torznab_item,
    torznab_attrs,
)

log = logging.getLogger(__name__)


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
    except Exception:
        return None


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
        if result is None:
            return None

        pub_date = _parse_date(item.findtext("pubDate"))
        if pub_date is None and result.usenet:
            pub_date = _parse_date(attrs.get("usenetdate"))

        info_hash = attrs.get("infohash") or attrs.get("info_hash")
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
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            tvdb_id=tvdb_id,
            categories=categories,
        )
