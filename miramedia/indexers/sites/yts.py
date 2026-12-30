"""YTS/YIFY — Public movie torrent site with a free JSON API."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import ClassVar

import httpx2

from miramedia.indexers import health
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
    # https://yifystatus.com/ lists yts.pw as the main domain. Older mirrors
    # redirect there, and its API recommends movies-api.accel.li as primary.
    url = "https://movies-api.accel.li"
    available_urls: ClassVar[list[str]] = [
        "https://movies-api.accel.li",
        "https://yts.pw",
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
            validate_redirect=self._require_tracker_origin,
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
            health.note_exception(exc)
            log.warning("YTS request failed (%s)", type(exc).__name__)
            return _YtsApiAttempt(data=None, origin=None)

        if health.note_response(response) or response.status_code >= 400:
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
            health.note_failure("drift")
            log.warning("YTS response was not valid JSON")
            return _YtsApiAttempt(data=None, origin=None)

        try:
            health.validate(self.name, data)
        except ValueError:
            return _YtsApiAttempt(data=None, origin=None)
        if not isinstance(data, dict) or data.get("status") != "ok":
            return _YtsApiAttempt(data=None, origin=None)

        return _YtsApiAttempt(data=data, origin=final_origin, valid=True)

    def _fetch_yts_json(self, params: dict[str, str | int]) -> dict | None:
        deadline = indexer_fanout_deadline()
        mirrors = self._ordered_mirrors()
        for origin in mirrors:
            if health.stopped():
                break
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
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.warning("YTS search failed (%s)", type(exc).__name__)
            return []

        if data is None:
            return []

        results = self._map_movies(data)
        log.info("YTS returned %s results", len(results))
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
            if not isinstance(movie_data, dict) or not isinstance(
                movie_data.get("torrents"), list
            ):
                continue
            for torrent in movie_data["torrents"]:
                if not isinstance(torrent, dict):
                    continue
                title_parts = [
                    movie_data.get("title_long") or movie_data.get("title", ""),
                    torrent.get("quality", ""),
                    torrent.get("type", ""),
                ]
                if not isinstance(title_parts[0], str) or not title_parts[0].strip():
                    continue
                title = " ".join(p for p in title_parts if isinstance(p, str) and p)

                info_hash = torrent.get("hash", "")
                if not info_hash or not isinstance(info_hash, str):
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
                if type(size_bytes) is not int or not 0 < size_bytes < 2**63:
                    continue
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
