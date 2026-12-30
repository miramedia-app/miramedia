"""Tokyo Toshokan — public BitTorrent library for Japanese media.

Searched through ``rss.php`` only: the HTML ``search.php`` page sits behind a
Cloudflare challenge, while the RSS search answers plain HTTP. The feed has no
seeder counts; the magnet link and size live in each item's HTML
``<description>``.
"""

from __future__ import annotations

import html
import logging
import re
from typing import ClassVar
from xml.etree.ElementTree import Element

from miramedia import xml_safety
from miramedia.indexers import health
from miramedia.indexers.age import age_from_rfc822
from miramedia.indexers.release_identity import public_btih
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
_BTIH_IN_MAGNET_RE = re.compile(r"""magnet:\?xt=urn:btih:([A-Za-z0-9]+)[^\s'"<>]*""")
_SIZE_RE = re.compile(r"Size:\s*([\d.,]+\s*[KMGT]i?B)", re.IGNORECASE)


def magnet_hash(description: str) -> str | None:
    """Check all xt fields, but keep the site's original hex or Base32 spelling."""
    match = _BTIH_IN_MAGNET_RE.search(description)
    if match and public_btih(html.unescape(match[0])):
        return match[1]
    return None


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
            return self._fetch_over_mirrors(
                _RSS_PATH, params=params, parse_text=self._parse_feed
            )
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.warning("Tokyo Toshokan search failed (%s)", type(exc).__name__)
            return []

    def _parse_feed(self, xml: str) -> list[IndexerQueryResult]:
        root = xml_safety.fromstring(xml)
        channel = root.find("channel")
        if root.tag != "rss" or channel is None:
            msg = "Tokyo Toshokan response has no RSS channel"
            raise ValueError(msg)

        results: list[IndexerQueryResult] = []
        for item in channel.iterfind("item"):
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

        digest = magnet_hash(description)
        if digest is None:
            return None
        try:
            magnet = build_magnet(digest, title)
        except ValueError:
            log.warning(
                "tokyotosho: dropping row with invalid info hash (len=%d)",
                len(digest),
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
            age=age_from_rfc822(item.findtext("pubDate")),
            indexer="tokyotosho",
        )
