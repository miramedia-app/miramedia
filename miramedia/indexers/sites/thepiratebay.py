"""The Pirate Bay — Public torrent site via ApiBay JSON API."""

import logging
import re

from miramedia.indexers.age import age_from_unix
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, build_magnet
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_RECENT_PATH = "/precompiled/data_top100_recent.json"
# A query that ends in a season with no episode number (``... S26``).
_BARE_SEASON_RE = re.compile(r"\bS\d{1,3}$", re.IGNORECASE)


class ThePirateBaySite(BaseSite):
    name = "thepiratebay"
    url = "https://apibay.org"
    supports_tv = True
    supports_movies = True
    has_latest = True
    # apibay.org/ 403s behind Cloudflare; the JSON API endpoint serves fine.
    test_path = "/q.php?q=test"

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search_tpb(query)

    def search_show(
        self,
        query: str,
        show: Show,
        season_number: int,
    ) -> list[IndexerQueryResult]:
        results = self._search_tpb(query)
        if results or not _BARE_SEASON_RE.search(query):
            return results
        # ApiBay matches whole words, so ``S26`` finds season packs only and
        # never ``S26E15``. When a season has no pack, the prefix form
        # (``S26*``) finds its episodes. Used as a fallback only, so episode
        # rows cannot push packs out of ApiBay's 100-row limit.
        return self._search_tpb(f"{query}*")

    def search_movie(
        self,
        query: str,
        movie: Movie,
    ) -> list[IndexerQueryResult]:
        return self._search_tpb(query)

    def _search_tpb(self, query: str) -> list[IndexerQueryResult]:
        # ApiBay's ``cat=205`` (TV shows) excludes HD-TV (207) + UHD-TV (208)
        # buckets, so single-episode releases were getting filtered out
        # server-side. Send the bare query and let downstream scoring decide
        # what counts as a TV vs movie match. Matches the behaviour of the
        # browser-facing /search.php?q=... endpoint.
        params = {"q": query}
        try:
            data = self._fetch_over_mirrors("/q.php", params=params, as_json=True)
        except Exception:
            log.exception("TPB search failed")
            return []

        results = self._map_rows(data)
        log.info("TPB returned %s results for: %s", len(results), query)
        return results

    def latest(self) -> list[IndexerQueryResult]:
        # The newest 100 uploads, the list behind "Recent torrents" on the site.
        data = self._fetch_over_mirrors(_RECENT_PATH, as_json=True)
        rows = data if isinstance(data, list) else []
        return self._map_rows(
            [row for row in rows if str(row.get("category")).startswith("2")]
        )

    def _map_rows(self, data: object) -> list[IndexerQueryResult]:
        if not isinstance(data, list):
            return []

        results: list[IndexerQueryResult] = []
        for item in data:
            name = item.get("name", "")
            info_hash = item.get("info_hash", "")

            # ApiBay returns a single entry with id=0 when no results
            if not name or not info_hash or item.get("id") == "0":
                continue

            try:
                magnet = build_magnet(info_hash, name)
            except ValueError:
                log.warning(
                    "%s: dropping row with invalid info hash (len=%d)",
                    "thepiratebay",
                    len(info_hash.strip()),
                )
                continue

            try:
                size = int(item.get("size", 0))
            except (ValueError, TypeError):
                size = 0

            seeders = parse_seeders(item.get("seeders"))

            results.append(
                IndexerQueryResult(
                    title=name,
                    download_url=magnet,
                    seeders=seeders,
                    flags=[],
                    size=size,
                    usenet=False,
                    age=age_from_unix(item.get("added")),
                    indexer="thepiratebay",
                )
            )

        return results
