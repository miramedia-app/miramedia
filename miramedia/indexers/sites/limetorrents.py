"""LimeTorrents — Public torrent site with HTML scraping."""

import logging
import re
from typing import ClassVar

from selectolax.lexbor import LexborHTMLParser, LexborNode

from miramedia.indexers import health
from miramedia.indexers.age import age_from_label
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, build_magnet, parse_size_to_bytes
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)


class LimeTorrentsSite(BaseSite):
    name = "limetorrents"
    test_path = "/search/all/Sintel/"
    url = "https://www.limetorrents.fun"
    # First-party LimeTorrents domains. ``.fun`` is the current primary;
    # ``.lol`` is the previous domain, kept as a fallback. Third-party unblock
    # proxies are deliberately excluded.
    available_urls: ClassVar[list[str]] = [
        "https://www.limetorrents.fun",
        "https://www.limetorrents.lol",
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
        search_query = query.replace(" ", "-")
        try:
            html = self._fetch_over_mirrors(f"/search/all/{search_query}/")
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.warning("LimeTorrents search failed (%s)", type(exc).__name__)
            return []

        tree = LexborHTMLParser(html)
        rows = tree.css("table.table2 tr")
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
                log.debug("Failed to parse LimeTorrents row")

        log.info("LimeTorrents returned %s results", len(results))
        return results

    _HASH_RE = re.compile(r"/torrent/([A-Fa-f0-9]{40})\.torrent")

    def _parse_row(self, row: LexborNode) -> IndexerQueryResult | None:
        name_cell = row.css_first("td.tdleft div.tt-name")
        if not name_cell:
            return None

        anchors = name_cell.css("a")
        if len(anchors) < 2:
            return None

        # First anchor: itorrents.net/.../{HASH}.torrent
        hash_match = self._HASH_RE.search(anchors[0].attributes.get("href") or "")
        if not hash_match:
            return None
        info_hash = hash_match.group(1).lower()

        # Second anchor: title + detail page link
        title = anchors[1].text(strip=True)
        if not title:
            return None

        size_cell = row.css("td.tdnormal")
        # The first cell reads "3 days ago - in Movies".
        age_text = size_cell[0].text(strip=True) if size_cell else ""
        size_text = size_cell[1].text(strip=True) if len(size_cell) > 1 else ""
        size_bytes = parse_size_to_bytes(size_text)

        seed_cell = row.css_first("td.tdseed")
        seeders = (
            parse_seeders(seed_cell.text(strip=True)) if seed_cell is not None else None
        )

        return IndexerQueryResult(
            title=title,
            download_url=build_magnet(info_hash, title),
            seeders=seeders,
            flags=[],
            size=size_bytes,
            usenet=False,
            age=age_from_label(age_text.partition(" - ")[0]),
            indexer="limetorrents",
        )
