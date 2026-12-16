"""Torrents-CSV — open torrent database with a JSON search API.

Search is a GET of ``/service/search?q=``. Results carry an info hash, size,
seeders and a creation time; the server returns at most 25 rows per request.
"""

from __future__ import annotations

import logging
import time
from typing import cast

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, build_magnet
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_SEARCH_PATH = "/service/search"
_SECONDS_PER_DAY = 86_400


class TorrentsCsvSite(BaseSite):
    name = "torrentscsv"
    url = "https://torrents-csv.com"
    supports_tv = True
    supports_movies = True
    cloudflare_protected = False
    default_enabled = True
    # The homepage is a bot check; the JSON search endpoint is not.
    test_path = f"{_SEARCH_PATH}?q=test&size=1"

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
        trimmed = query.strip()
        if not trimmed:
            return []
        params = {"q": trimmed, "size": 100}
        try:
            payload = self._fetch_over_mirrors(
                _SEARCH_PATH, params=params, as_json=True
            )
        except Exception:
            log.exception("Torrents-CSV search failed")
            return []

        rows = payload.get("torrents") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            log.warning("Torrents-CSV returned an envelope without a torrents list")
            return []

        results: list[IndexerQueryResult] = []
        for row in rows:
            if isinstance(row, dict):
                result = self._map_row(cast(dict[str, object], row))
                if result is not None:
                    results.append(result)
        log.info("Torrents-CSV returned %s results for: %s", len(results), trimmed)
        return results

    def _map_row(self, row: dict[str, object]) -> IndexerQueryResult | None:
        info_hash = row.get("infohash")
        title = row.get("name")
        if not isinstance(info_hash, str) or not isinstance(title, str):
            return None
        title = title.strip()
        if not title:
            return None
        try:
            magnet = build_magnet(info_hash, title)
        except ValueError:
            log.warning(
                "torrentscsv: dropping row with invalid info hash (len=%d)",
                len(info_hash.strip()),
            )
            return None
        return IndexerQueryResult(
            title=title,
            download_url=magnet,
            seeders=parse_seeders(row.get("seeders")),
            flags=[],
            size=_non_negative_int(row.get("size_bytes")),
            usenet=False,
            age=_age_days(row.get("created_unix")),
            indexer="torrentscsv",
        )


def _non_negative_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int | float):
        return max(0, int(value))
    return 0


def _age_days(created_unix: object) -> int:
    created = _non_negative_int(created_unix)
    if created == 0:
        return 0
    return max(0, int(time.time() - created) // _SECONDS_PER_DAY)
