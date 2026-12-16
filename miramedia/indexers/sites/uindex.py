"""Uindex — public torrent tracker with HTML scraping.

``search.php`` is behind a Cloudflare challenge, so the site is flagged
``cloudflare_protected`` (like 1337x): ``_fetch`` tries curl_cffi with any
cached clearance cookie, then the browser bypass. Each result row carries the
magnet link, so no per-row detail fetch is needed.
"""

import logging
import re
from urllib.parse import parse_qs, urlparse

from selectolax.lexbor import LexborHTMLParser, LexborNode

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, build_magnet, parse_size_to_bytes
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_SEARCH_PATH = "/search.php"
# ``c=0`` searches every category; downstream scoring decides TV vs movie.
_ALL_CATEGORIES = 0
_AGO_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(minute|hour|day|week|month|year)s?\s+ago", re.IGNORECASE
)
_UNIT_DAYS = {
    "minute": 0.0,
    "hour": 1 / 24,
    "day": 1.0,
    "week": 7.0,
    "month": 30.0,
    "year": 365.0,
}


def _age_days(text: str) -> int:
    """Whole days from a label like ``2.3 days ago`` or ``1.1 months ago``."""
    match = _AGO_RE.search(text)
    if not match:
        return 0
    return int(float(match.group(1)) * _UNIT_DAYS[match.group(2).lower()])


def _int_or_zero(text: str) -> int:
    try:
        return max(0, int(text.replace(",", "").strip()))
    except ValueError:
        return 0


def _magnet_hash(magnet: str) -> str:
    """The btih value of a magnet URI, or ``""``."""
    for value in parse_qs(urlparse(magnet).query).get("xt", []):
        if value.lower().startswith("urn:btih:"):
            return value[len("urn:btih:") :]
    return ""


class UindexSite(BaseSite):
    name = "uindex"
    # Only first-party domain known; no mirrors.
    url = "https://uindex.org"
    supports_tv = True
    supports_movies = True
    cloudflare_protected = True
    default_enabled = True
    # Probe the challenged search page, not the open homepage, so the
    # connectivity test reflects what a real search gets.
    test_path = f"{_SEARCH_PATH}?search=test&c={_ALL_CATEGORIES}"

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
        params = {"search": query, "c": _ALL_CATEGORIES}
        try:
            html = self._fetch_over_mirrors(_SEARCH_PATH, params=params)
        except Exception:
            log.exception("Uindex search failed")
            return []

        results: list[IndexerQueryResult] = []
        for row in LexborHTMLParser(html).css("table.sr-table tr"):
            try:
                result = self._parse_row(row)
            except Exception:
                log.debug("Failed to parse Uindex row", exc_info=True)
                continue
            if result is not None:
                results.append(result)

        log.info("Uindex returned %s results for: %s", len(results), query)
        return results

    def _parse_row(self, row: LexborNode) -> IndexerQueryResult | None:
        magnet_link = row.css_first('a[href^="magnet:?xt="]')
        title_link = row.css_first('a[href^="/details.php?id="]')
        if magnet_link is None or title_link is None:
            return None
        # The link's ``title`` attribute is the clean name; its text can carry
        # a "NEW" badge span.
        raw_title = title_link.attributes.get("title") or title_link.text(
            deep=True, separator="", strip=False
        )
        title = " ".join(raw_title.split())
        if not title:
            return None
        try:
            # Rebuild the magnet with our trackers and a clean display name
            # (the site's own ``dn`` appends "[ UIndex.org ]").
            magnet = build_magnet(
                _magnet_hash(magnet_link.attributes.get("href") or ""), title
            )
        except ValueError:
            return None

        size_cell = row.css_first("td.sr-col-size")
        age_cell = row.css_first("td.sr-col-uploaded")
        seed_cell = row.css_first("td.sr-col-seeders")

        return IndexerQueryResult(
            title=title,
            download_url=magnet,
            seeders=(
                parse_seeders(seed_cell.text(strip=True))
                if seed_cell is not None
                else None
            ),
            flags=[],
            size=parse_size_to_bytes(size_cell.text(strip=True)) if size_cell else 0,
            usenet=False,
            age=_age_days(age_cell.text(strip=True)) if age_cell else 0,
            indexer="uindex",
        )
