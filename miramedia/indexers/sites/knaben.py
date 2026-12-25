"""Knaben — public multi-tracker search engine with a JSON API.

Knaben aggregates other public trackers (TPB, 1337x, EZTV, Nyaa, ...), so it
can return their releases even when their own sites are Cloudflare-walled.
API reference: https://knaben.org/api/v1 (POST a JSON body to /v1).
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import cast

from miramedia.indexers.http_retry import IndexerDeadlineError, indexer_fanout_deadline
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, _get_http_client, build_magnet
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_API_PATH = "/v1"
# Knaben top-level category ids (see the category list on knaben.org).
_TV_CATEGORIES = [2000000, 6000000]  # TV, Anime
_MOVIE_CATEGORIES = [3000000]
_MAX_RESULTS = 100


class KnabenSite(BaseSite):
    name = "knaben"
    url = "https://api.knaben.org"
    supports_tv = True
    supports_movies = True
    cloudflare_protected = False
    default_enabled = True
    # A plain GET of /v1 returns the latest documents as JSON.
    test_path = _API_PATH

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        categories = _TV_CATEGORIES if category == "tv" else _MOVIE_CATEGORIES
        return self._search(query, categories)

    def search_show(
        self,
        query: str,
        show: Show,
        season_number: int,
    ) -> list[IndexerQueryResult]:
        return self._search(query, _TV_CATEGORIES)

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        return self._search(query, _MOVIE_CATEGORIES)

    def _search(self, query: str, categories: list[int]) -> list[IndexerQueryResult]:
        trimmed = query.strip()
        if not trimmed:
            return []
        body = {
            "search_type": "100%",
            "search_field": "title",
            "query": trimmed,
            "order_by": "seeders",
            "order_direction": "desc",
            "categories": categories,
            "from": 0,
            "size": _MAX_RESULTS,
            "hide_unsafe": True,
            "hide_xxx": True,
        }
        deadline = indexer_fanout_deadline()

        def post_json(url: str, params: dict | None = None) -> object:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                msg = "shared indexer deadline exhausted before request"
                raise IndexerDeadlineError(msg)
            response = _get_http_client().post(
                url,
                json=params,
                headers={"Accept": "application/json"},
                timeout=min(float(self.timeout), remaining),
            )
            response.raise_for_status()
            self._require_tracker_origin(str(response.url), url)
            return response.json()

        try:
            payload = self._fetch_over_mirrors(
                _API_PATH, params=body, fetch=post_json, deadline=deadline
            )
        except Exception:
            log.exception("Knaben search failed")
            return []

        hits = payload.get("hits") if isinstance(payload, dict) else None
        if not isinstance(hits, list):
            log.warning("Knaben returned an envelope without a hits list")
            return []

        results: list[IndexerQueryResult] = []
        for hit in hits:
            if isinstance(hit, dict):
                result = self._map_hit(cast(dict[str, object], hit))
                if result is not None:
                    results.append(result)
        log.info("Knaben returned %s results for: %s", len(results), trimmed)
        return results

    def _map_hit(self, hit: dict[str, object]) -> IndexerQueryResult | None:
        # Rows without a hash only carry a Knaben download-proxy link; skip
        # them rather than trust a third-party redirect.
        info_hash = hit.get("hash")
        title = hit.get("title")
        if not isinstance(info_hash, str) or not isinstance(title, str):
            return None
        title = title.strip()
        if not title:
            return None
        try:
            magnet = build_magnet(info_hash, title)
        except ValueError:
            log.warning(
                "knaben: dropping row with invalid info hash (len=%d)",
                len(info_hash.strip()),
            )
            return None
        return IndexerQueryResult(
            title=title,
            download_url=magnet,
            seeders=parse_seeders(hit.get("seeders")),
            flags=[],
            size=_non_negative_int(hit.get("bytes")),
            usenet=False,
            age=_age_days(hit.get("date")),
            indexer="knaben",
        )


def _non_negative_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int | float):
        return max(0, int(value))
    return 0


def _age_days(value: object) -> int:
    if not isinstance(value, str) or not value.strip():
        return 0
    try:
        created = datetime.fromisoformat(value)
    except ValueError:
        return 0
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return max(0, (datetime.now(UTC) - created).days)
