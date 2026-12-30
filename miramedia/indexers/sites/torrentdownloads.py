"""TorrentDownloads — Public torrent site with HTML scraping.

The search results page lists titles + size but shows seed health only as an
image, and magnets live on the per-torrent detail page. So we parse the list
first (no network), then fetch each detail page to pull the magnet and the
numeric seed count.
"""

import logging
import re
import time

from selectolax.lexbor import LexborHTMLParser, LexborNode

from miramedia.indexers import health
from miramedia.indexers.http_retry import indexer_fanout_deadline
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, parse_size_to_bytes
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_SEARCH_PATH = "/search/"


class TorrentDownloadsSite(BaseSite):
    name = "torrentdownloads"
    url = "https://www.torrentdownloads.pro"
    supports_tv = True
    supports_movies = True
    cloudflare_protected = False
    test_path = f"{_SEARCH_PATH}?search=test"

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

    # Real result rows link to ``/torrent/<id>/<slug>``; ad / disqus links
    # (e.g. ``/torrent/Name#disqus_thread``) are skipped by this shape.
    _DETAIL_RE = re.compile(r"^/torrent/\d+/")
    _SIZE_RE = re.compile(r"([\d.]+)\s*(GB|MB|KB|TB)", re.IGNORECASE)
    _MAGNET_RE = re.compile(r'magnet:\?xt=urn:btih:[^"\'\s]+')
    _SEEDS_RE = re.compile(r"Seeds:\s*</span>\s*(\d+)")

    def _search(self, query: str) -> list[IndexerQueryResult]:
        params = {"search": query}
        deadline = indexer_fanout_deadline()
        try:
            html = self._fetch_over_mirrors(
                _SEARCH_PATH, params=params, deadline=deadline
            )
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.warning("TorrentDownloads search failed (%s)", type(exc).__name__)
            return []

        tree = LexborHTMLParser(html)
        rows = tree.css("div.grey_bar3")
        if not rows:
            return []

        parsed: list[dict] = []
        for row in rows:
            try:
                meta = self._parse_row_metadata(row)
                if meta:
                    parsed.append(meta)
            except (
                ValueError,
                TypeError,
                IndexError,
                KeyError,
                OverflowError,
                AttributeError,
            ):
                log.debug("Failed to parse TorrentDownloads row")

        candidates = parsed[:15]
        details = self._map_bounded(
            lambda meta: self._fetch_detail(meta["detail_path"], deadline=deadline),
            candidates,
        )
        results: list[IndexerQueryResult] = []
        for meta, detail in zip(candidates, details, strict=True):
            if detail is None:
                continue
            magnet, seeders = detail
            if magnet:
                results.append(
                    IndexerQueryResult(
                        title=meta["title"],
                        download_url=magnet,
                        seeders=seeders,
                        flags=[],
                        size=meta["size"],
                        usenet=False,
                        age=None,  # no page gives the date
                        indexer="torrentdownloads",
                    )
                )

        log.info("TorrentDownloads returned %s results", len(results))
        return results

    def _parse_row_metadata(self, row: LexborNode) -> dict | None:
        link = row.css_first('a[href^="/torrent/"]')
        if not link:
            return None
        detail_path = link.attributes.get("href") or ""
        if not self._DETAIL_RE.match(detail_path):
            return None
        # Some rows are prefixed with cosmetic dashes ("-   Inception ..."),
        # which would break the downstream "title starts with media name"
        # relevance check — strip leading punctuation/whitespace.
        title = re.sub(r"^[\s.\-]+", "", link.text(strip=True)).strip()
        if not title:
            return None

        # Size is the last plain <span> in the row (e.g. "3.73 GB").
        size_bytes = 0
        for span in row.css("span"):
            match = self._SIZE_RE.search(span.text(strip=True))
            if match:
                size_bytes = parse_size_to_bytes(match.group(0))

        return {"title": title, "detail_path": detail_path, "size": size_bytes}

    def _fetch_detail(
        self, detail_path: str, *, deadline: float | None = None
    ) -> tuple[str | None, int | None]:
        if deadline is not None and time.monotonic() >= deadline:
            return None, 0
        # Fetch the detail page from the last-known-good mirror the search used.
        base = self._get_mirror_pref().ordered()[0]
        try:
            html = self._fetch(
                f"{base}{detail_path}",
                allowed_origins=self._mirror_list(),
                deadline=deadline,
            )
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.debug(
                "Failed to fetch TorrentDownloads detail page (%s)", type(exc).__name__
            )
            return None, 0

        magnet_match = self._MAGNET_RE.search(html)
        magnet = magnet_match.group(0) if magnet_match else None

        seeders: int | None = None
        seed_match = self._SEEDS_RE.search(html)
        if seed_match:
            seeders = parse_seeders(seed_match.group(1))

        return magnet, seeders
