"""nekoBT — public anime tracker with a JSON search API."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import ClassVar, cast

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, build_magnet
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_SEARCH_PATH = "/api/v1/torrents/search"
# The API's page size cap; one page is enough for a single search.
_PAGE_LIMIT = 100


def _non_negative_int(value: object) -> int:
    """An int from the API's numeric strings, or ``0`` when unusable."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int | float):
        return max(0, int(value))
    if isinstance(value, str):
        try:
            return max(0, int(value))
        except ValueError:
            return 0
    return 0


def _age_days(uploaded_at_ms: object) -> int:
    millis = _non_negative_int(uploaded_at_ms)
    if not millis:
        return 0
    try:
        uploaded = datetime.fromtimestamp(millis / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return 0
    return max(0, (datetime.now(UTC).date() - uploaded.date()).days)


class NekoBtSite(BaseSite):
    name = "nekobt"
    url = "https://nekobt.to"
    available_urls: ClassVar[list[str]] = ["https://nekobt.to"]
    supports_tv = True
    supports_movies = True
    cloudflare_protected = False
    default_enabled = True
    test_path = f"{_SEARCH_PATH}?query=test&limit=1"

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
        params = {"query": trimmed, "limit": _PAGE_LIMIT}
        try:
            payload = self._fetch_over_mirrors(
                _SEARCH_PATH, params=params, as_json=True
            )
        except Exception:
            log.exception("nekoBT search failed")
            return []

        data = payload.get("data") if isinstance(payload, dict) else None
        rows = data.get("results") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            log.warning("nekoBT envelope missing list-valued data.results")
            return []

        results: list[IndexerQueryResult] = []
        for row in rows:
            if isinstance(row, dict):
                result = self._map_row(cast(dict[str, object], row))
                if result is not None:
                    results.append(result)
        log.info("nekoBT returned %s results for: %s", len(results), trimmed)
        return results

    def _map_row(self, row: dict[str, object]) -> IndexerQueryResult | None:
        # Moderation states the site hides from its own listing.
        if row.get("deleted") or row.get("hidden") or row.get("waiting_approve"):
            return None
        title = row.get("title")
        info_hash = row.get("infohash")
        if not isinstance(title, str) or not title.strip():
            return None
        if not isinstance(info_hash, str):
            return None
        title = title.strip()
        try:
            magnet = build_magnet(info_hash, title)
        except ValueError:
            log.warning(
                "nekobt: dropping row with invalid info hash (len=%d)",
                len(info_hash.strip()),
            )
            return None

        return IndexerQueryResult(
            title=title,
            download_url=magnet,
            seeders=parse_seeders(row.get("seeders")),
            flags=[],
            size=_non_negative_int(row.get("filesize")),
            usenet=False,
            age=_age_days(row.get("uploaded_at")),
            indexer="nekobt",
        )
