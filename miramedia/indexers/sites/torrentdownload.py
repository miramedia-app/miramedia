"""TorrentDownload — public torrent meta-search with HTML scraping.

Not the same site as TorrentDownloads (``torrentdownloads.pro``). Each result
row links ``/<40-hex info hash>/<slug>``, so the magnet is built from that
hash and no per-row detail fetch is needed.
"""

import logging
import re

from selectolax.lexbor import LexborHTMLParser, LexborNode

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, build_magnet, parse_size_to_bytes
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

# ``/search`` sorts by peers; ``/searchd`` (date) and ``/searchs`` (size) exist.
_SEARCH_PATH = "/search"
_HASH_HREF_RE = re.compile(r"^/([0-9A-Fa-f]{40})/")
_AGO_RE = re.compile(r"(\d+)\s*(hour|day|week|month|year)s?\s+ago", re.IGNORECASE)
_UNIT_DAYS = {"hour": 0, "day": 1, "week": 7, "month": 30, "year": 365}
_FIXED_AGES = {"today": 0, "yesterday": 1, "last month": 30, "1 year+": 365}


def _age_days(text: str) -> int:
    """Days from a label like ``3 days ago``, ``Yesterday`` or ``1 Year+``."""
    label = " ".join(text.split()).lower()
    if label in _FIXED_AGES:
        return _FIXED_AGES[label]
    match = _AGO_RE.search(label)
    if not match:
        return 0
    return int(match.group(1)) * _UNIT_DAYS[match.group(2).lower()]


def _int_or_zero(text: str) -> int:
    try:
        return max(0, int(text.replace(",", "").strip()))
    except ValueError:
        return 0


class TorrentDownloadSite(BaseSite):
    name = "torrentdownload"
    # Only first-party domain; the upstream "legacy" links are unblock proxies.
    url = "https://www.torrentdownload.info"
    supports_tv = True
    supports_movies = True
    # Fronted by Cloudflare's CDN but serves search HTML without a challenge
    # today (same as LimeTorrents).
    cloudflare_protected = False
    default_enabled = True
    test_path = f"{_SEARCH_PATH}?q=test"

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search(query)

    def search_show(
        self,
        query: str,
        show: Show,
        season_number: int,
    ) -> list[IndexerQueryResult]:
        return self._search(query)

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        return self._search(query)

    def _search(self, query: str) -> list[IndexerQueryResult]:
        try:
            html = self._fetch_over_mirrors(_SEARCH_PATH, params={"q": query})
        except Exception:
            log.exception("TorrentDownload search failed")
            return []

        results: list[IndexerQueryResult] = []
        for row in LexborHTMLParser(html).css("table.table2 tr"):
            try:
                result = self._parse_row(row)
            except Exception:
                log.debug("Failed to parse TorrentDownload row", exc_info=True)
                continue
            if result is not None:
                results.append(result)

        log.info("TorrentDownload returned %s results for: %s", len(results), query)
        return results

    def _parse_row(self, row: LexborNode) -> IndexerQueryResult | None:
        # Header rows and the "Fast Links" ad rows have no ``/<hash>/`` link.
        link = row.css_first("div.tt-name > a")
        if link is None:
            return None
        match = _HASH_HREF_RE.match(link.attributes.get("href") or "")
        if not match:
            return None
        title = " ".join(link.text(deep=True, separator="", strip=False).split())
        if not title:
            return None
        try:
            magnet = build_magnet(match.group(1), title)
        except ValueError:
            return None

        cells = row.css("td")
        age_text = cells[1].text(strip=True) if len(cells) > 1 else ""
        size_text = cells[2].text(strip=True) if len(cells) > 2 else ""
        seed_cell = row.css_first("td.tdseed")

        return IndexerQueryResult(
            title=title,
            download_url=magnet,
            seeders=(
                parse_seeders(seed_cell.text(strip=True))
                if seed_cell is not None
                else None
            ),
            flags=[],
            size=parse_size_to_bytes(size_text),
            usenet=False,
            age=_age_days(age_text),
            indexer="torrentdownload",
        )
