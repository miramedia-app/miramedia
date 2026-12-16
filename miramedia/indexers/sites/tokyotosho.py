"""Tokyo Toshokan — public BitTorrent library for Japanese media.

Searched through ``rss.php`` only: the HTML ``search.php`` page sits behind a
Cloudflare challenge, while the RSS search answers plain HTTP. The feed has no
seeder counts; the magnet link and size live in each item's HTML
``<description>``.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import ClassVar
from xml.etree.ElementTree import Element

from miramedia import xml_safety
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.sites.base import BaseSite, build_magnet, parse_size_to_bytes
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_RSS_PATH = "/rss.php"
# Video categories only: Anime (1), Raws (7), Drama (8), Non-English (10),
# Batch (11). Leaves out music, manga, hentai/JAV and "Other" (mostly
# archives and images).
_VIDEO_FILTER = "1,7,8,10,11"
_MIN_QUERY_LEN = 2
_BTIH_IN_MAGNET_RE = re.compile(r"magnet:\?xt=urn:btih:([A-Za-z0-9]+)")
_SIZE_RE = re.compile(r"Size:\s*([\d.,]+\s*[KMGT]i?B)", re.IGNORECASE)


def _age_days(pub_date: str | None) -> int:
    if not pub_date:
        return 0
    try:
        published = parsedate_to_datetime(pub_date)
    except (TypeError, ValueError):
        return 0
    if published.tzinfo is None:
        published = published.replace(tzinfo=UTC)
    return max(0, (datetime.now(UTC) - published).days)


class TokyoToshoSite(BaseSite):
    name = "tokyotosho"
    # ``tokyotosho.info`` 302s to ``www.``; start on the final origin.
    url = "https://www.tokyotosho.info"
    # First-party domains that serve the same RSS search.
    available_urls: ClassVar[list[str]] = [
        "https://www.tokyotosho.info",
        "https://www.tokyotosho.se",
        "https://tokyo-tosho.net",
    ]
    supports_tv = True
    supports_movies = True
    cloudflare_protected = False
    default_enabled = True
    test_path = f"{_RSS_PATH}?terms=test&filter={_VIDEO_FILTER}"

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search_rss(query)

    def search_show(
        self,
        query: str,
        show: Show,
        season_number: int,
    ) -> list[IndexerQueryResult]:
        return self._search_rss(query)

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        return self._search_rss(query)

    def _search_rss(self, query: str) -> list[IndexerQueryResult]:
        terms = query.strip()
        if len(terms) < _MIN_QUERY_LEN:
            return []
        params = {"terms": terms, "filter": _VIDEO_FILTER}
        try:
            xml = self._fetch_over_mirrors(_RSS_PATH, params=params)
        except Exception:
            log.exception("Tokyo Toshokan search failed")
            return []
        return self._parse_feed(xml)

    def _parse_feed(self, xml: str) -> list[IndexerQueryResult]:
        try:
            root = xml_safety.fromstring(xml)
        except Exception:
            log.warning("Tokyo Toshokan returned malformed XML")
            return []

        results: list[IndexerQueryResult] = []
        for item in root.iter("item"):
            result = self._map_item(item)
            if result is not None:
                results.append(result)
        log.info("Tokyo Toshokan returned %d results", len(results))
        return results

    def _map_item(self, item: Element) -> IndexerQueryResult | None:
        title = (item.findtext("title") or "").strip()
        if not title:
            return None
        description = item.findtext("description") or ""

        hash_match = _BTIH_IN_MAGNET_RE.search(description)
        if hash_match is None:
            return None
        try:
            magnet = build_magnet(hash_match.group(1), title)
        except ValueError:
            log.warning(
                "tokyotosho: dropping row with invalid info hash (len=%d)",
                len(hash_match.group(1)),
            )
            return None

        size_match = _SIZE_RE.search(description)
        size = parse_size_to_bytes(size_match.group(1)) if size_match else 0

        return IndexerQueryResult(
            title=title,
            download_url=magnet,
            seeders=None,  # the RSS feed publishes no swarm data
            flags=[],
            size=size,
            usenet=False,
            age=_age_days(item.findtext("pubDate")),
            indexer="tokyotosho",
        )
