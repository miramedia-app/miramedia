"""YTS/YIFY — Public movie torrent site with a free JSON API."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import ClassVar

import httpx2

from miramedia.indexers.age import age_from_unix
from miramedia.indexers.http_retry import indexer_fanout_deadline, indexer_get
from miramedia.indexers.mirrors import response_origin
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import BaseSite, _get_http_client, build_magnet
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_LIST_MOVIES_PATH = "/api/v2/list_movies.json"


@dataclass(frozen=True)
class _YtsApiAttempt:
    data: dict | None
    origin: str | None
    valid: bool = False


class YtsSite(BaseSite):
    name = "yts"
    # The YTS API announces its own move to ``movies-api.accel.li`` (see the
    # ``status_message`` notice on yts.gg), so it is the primary. ``.gg`` still
    # serves /api/v2; ``.bz`` / ``.am`` redirect to ``.gg`` (all allow-listed so
    # the redirect passes the origin guard). Third-party proxies are excluded —
    # they rewrite HTML and don't serve /api/v2. Mirror plumbing
    # (_mirror_list / _get_mirror_pref) is inherited from BaseSite.
    url = "https://movies-api.accel.li"
    available_urls: ClassVar[list[str]] = [
        "https://movies-api.accel.li",
        "https://yts.gg",
        "https://yts.bz",
        "https://yts.am",
    ]
    supports_tv = False
    supports_movies = True
    cloudflare_protected = False
    has_latest = True
    # Probe the JSON API, not the (CF-frontable) website root.
    test_path = "/api/v2/list_movies.json?limit=1"

    def _yts_get(
        self,
        url: str,
        params: dict | None,
        *,
        deadline: float | None = None,
    ) -> httpx2.Response:
        client = _get_http_client()
        return indexer_get(
            client,
            url,
            params=params,
            timeout=self.timeout,
            deadline=deadline,
        )

    def _try_mirror(
        self,
        origin: str,
        path: str,
        params: dict[str, str | int],
        *,
        deadline: float | None = None,
    ) -> _YtsApiAttempt:
        url = f"{origin.rstrip('/')}{path}"
        try:
            response = self._yts_get(url, params, deadline=deadline)
        except Exception as exc:  # noqa: BLE001
            log.warning("YTS request failed for %s: %s", url, exc)
            return _YtsApiAttempt(data=None, origin=None)

        if response.status_code >= 400:
            return _YtsApiAttempt(data=None, origin=None)

        final_origin = response_origin(response, origin)
        try:
            self._require_tracker_origin(final_origin, url)
        except RuntimeError:
            log.warning("YTS redirect landed on untrusted origin %s", final_origin)
            return _YtsApiAttempt(data=None, origin=None)

        try:
            data = response.json()
        except Exception:  # noqa: BLE001
            log.warning("YTS response was not valid JSON from %s", url)
            return _YtsApiAttempt(data=None, origin=None)

        if not isinstance(data, dict) or data.get("status") != "ok":
            return _YtsApiAttempt(data=None, origin=None)

        return _YtsApiAttempt(data=data, origin=final_origin, valid=True)

    def _fetch_yts_json(self, params: dict[str, str | int]) -> dict | None:
        deadline = indexer_fanout_deadline()
        mirrors = self._ordered_mirrors()
        for origin in mirrors:
            attempt = self._try_mirror(
                origin,
                _LIST_MOVIES_PATH,
                params,
                deadline=deadline,
            )
            if attempt.valid and attempt.data is not None:
                # The final origin wins when it is a mirror; ``www.`` is not listed.
                self._mirror_succeeded(origin)
                self._get_mirror_pref().mark_success(attempt.origin or origin)
                return attempt.data
            self._mirror_failed(origin)
        return None

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search_yts(query)

    def search_show(
        self,
        query: str,
        show: Show,
        season_number: int,
    ) -> list[IndexerQueryResult]:
        return []  # YTS is movies only

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        params: dict[str, str | int] = {"query_term": query, "limit": 50}
        if movie.imdb_id:
            params["query_term"] = movie.imdb_id
        return self._search_yts(query, params)

    def _search_yts(
        self, query: str, params: dict | None = None
    ) -> list[IndexerQueryResult]:
        if params is None:
            params = {"query_term": query, "limit": 50}

        try:
            data = self._fetch_yts_json(params)
        except Exception:
            log.exception("YTS search failed")
            return []

        if data is None:
            return []

        results = self._map_movies(data)
        log.info("YTS returned %s results for: %s", len(results), query)
        return results

    def latest(self) -> list[IndexerQueryResult]:
        data = self._fetch_yts_json({"sort_by": "date_added", "limit": 50})
        if data is None:
            msg = "yts: no mirror answered"
            raise RuntimeError(msg)
        return self._map_movies(data)

    def _map_movies(self, data: dict) -> list[IndexerQueryResult]:
        movies = data.get("data", {}).get("movies") or []
        results: list[IndexerQueryResult] = []

        for movie_data in movies:
            for torrent in movie_data.get("torrents", []):
                title_parts = [
                    movie_data.get("title_long", movie_data.get("title", "")),
                    torrent.get("quality", ""),
                    torrent.get("type", ""),
                ]
                title = " ".join(p for p in title_parts if p)

                info_hash = torrent.get("hash", "")
                if not info_hash:
                    continue

                try:
                    magnet = build_magnet(info_hash, title)
                except ValueError:
                    log.warning(
                        "%s: dropping row with invalid info hash (len=%d)",
                        "yts",
                        len(info_hash.strip()),
                    )
                    continue
                size_bytes = torrent.get("size_bytes", 0)
                seeders = parse_seeders(torrent.get("seeds"))

                results.append(
                    IndexerQueryResult(
                        title=title,
                        download_url=magnet,
                        seeders=seeders,
                        flags=[],
                        size=size_bytes,
                        usenet=False,
                        age=age_from_unix(torrent.get("date_uploaded_unix")),
                        indexer="yts",
                    )
                )

        return results
