"""Nyaa — Public anime torrent site with HTML scraping."""

import logging
from typing import ClassVar

from selectolax.lexbor import LexborHTMLParser, LexborNode

from miramedia.indexers import health
from miramedia.indexers.age import age_from_iso, age_from_unix
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, parse_size_to_bytes
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)


class NyaaSite(BaseSite):
    name = "nyaa"
    test_path = "/?f=0&c=0_0&q=Sintel"
    url = "https://nyaa.si"
    # First-party Nyaa mirrors — same HTML layout, so the scraper works
    # unchanged on each.
    available_urls: ClassVar[list[str]] = [
        "https://nyaa.si",
        "https://nyaa.iss.ink",
        "https://nyaa.land",
        "https://nyaa.mom",
        "https://nyaa.media",
    ]
    supports_tv = True
    supports_movies = True
    cloudflare_protected = False

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search(query)

    def search_show(
        self,
        query: str,
        show: Show,
        season_number: int,
    ) -> list[IndexerQueryResult]:
        return self._search(query)

    def search_movie(
        self,
        query: str,
        movie: Movie,
    ) -> list[IndexerQueryResult]:
        return self._search(query)

    def _search(self, query: str) -> list[IndexerQueryResult]:
        # f=0 (no filter), c=0_0 (all categories), s=seeders, o=desc
        params = {"f": "0", "c": "0_0", "q": query, "s": "seeders", "o": "desc"}
        try:
            html = self._fetch_over_mirrors("/", params=params)
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.warning("Nyaa search failed (%s)", type(exc).__name__)
            return []

        tree = LexborHTMLParser(html)
        rows = tree.css("table.torrent-list tbody tr")
        if not rows:
            return []

        results: list[IndexerQueryResult] = []
        for row in rows[:50]:
            try:
                result = self._parse_row(row)
                if result:
                    results.append(result)
            except (
                ValueError,
                TypeError,
                IndexError,
                KeyError,
                OverflowError,
                AttributeError,
            ):
                log.debug("Failed to parse Nyaa row")

        log.info("Nyaa returned %s results", len(results))
        return results

    def _parse_row(self, row: LexborNode) -> IndexerQueryResult | None:
        cells = row.css("td")
        if len(cells) < 7:
            return None

        # Title (column 2) — selectolax has no :last-of-type, so iterate.
        title_cell = cells[1]
        anchors = title_cell.css("a")
        if not anchors:
            return None
        title_link = anchors[-1]
        title = title_link.text(strip=True)

        # Download links (column 3) — magnet is the second link
        link_cell = cells[2]
        magnet_link = link_cell.css_first("a[href^='magnet:']")
        if not magnet_link:
            return None
        download_url = magnet_link.attributes.get("href") or ""
        if not download_url:
            return None

        # Size (column 4)
        size_text = cells[3].text(strip=True)
        size_bytes = parse_size_to_bytes(size_text)

        # Date (column 5) — ``data-timestamp`` is the exact UTC time.
        date_cell = cells[4]
        age = age_from_unix(date_cell.attributes.get("data-timestamp"))
        if age is None:
            age = age_from_iso(date_cell.text(strip=True))

        seeders: int | None = None
        try:
            seeders = parse_seeders(cells[5].text(strip=True))
        except IndexError:
            pass

        return IndexerQueryResult(
            title=title,
            download_url=download_url,
            seeders=seeders,
            flags=[],
            size=size_bytes,
            usenet=False,
            age=age,
            indexer="nyaa",
        )
