"""EZTV — Public TV torrent site with a free JSON API."""

import logging
import re
import threading
from typing import ClassVar
from urllib.parse import urlsplit
from uuid import UUID

from cachetools import TTLCache

from miramedia.indexers import health
from miramedia.indexers.age import age_from_unix
from miramedia.indexers.http_retry import indexer_fanout_deadline
from miramedia.indexers.mirrors import is_allowed_mirror_origin
from miramedia.indexers.release_identity import (
    canonical_btih,
    public_btih,
    usable_title,
)
from miramedia.indexers.relevance import is_search_query_relevant
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites._public import optional_count
from miramedia.indexers.sites.base import BaseSite, build_magnet
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_API_PATH = "/api/get-torrents"
_PAGE_SIZE = 100
# The API lists a show's releases newest first, so an older season is on a
# later page. Bounded so one search cannot walk a long show's whole history.
_MAX_SHOW_PAGES = 10
# An auto-download sweep searches each missing episode of a season in turn.
# Without this, every one of those searches would read the same pages again.
_show_page_cache: TTLCache[tuple[UUID | None, int, str, str, int], list[dict]] = (
    TTLCache(maxsize=256, ttl=600)
)
_show_page_cache_lock = threading.Lock()


class EztvSite(BaseSite):
    name = "eztv"
    url = "https://eztvx.to"
    # First-party EZTV mirrors. The JSON API is served same-origin on each, so
    # failover just retries the same path.
    available_urls: ClassVar[list[str]] = [
        "https://eztvx.to",
        "https://eztv.wf",
        "https://eztv.tf",
        "https://eztv.yt",
        "https://eztv1.xyz",
    ]
    supports_tv = True
    supports_movies = False
    cloudflare_protected = False
    has_latest = True
    # Probe the JSON API, not the (CF-frontable) website root.
    test_path = "/api/get-torrents?limit=1"

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search_eztv(query)

    def search_show(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        if not show.imdb_id:
            # Fall back to generic search — EZTV API doesn't have a query param
            return self._search_eztv(query)

        # EZTV supports IMDB ID search (strip 'tt' prefix if present)
        imdb_num = show.imdb_id.lstrip("t")
        season_str = f"S{season_number:02d}"
        deadline = indexer_fanout_deadline()
        seen: set[str] = set()
        results: list[IndexerQueryResult] = []
        for page in range(1, _MAX_SHOW_PAGES + 1):
            rows = self._fetch_show_page(imdb_num, page, deadline=deadline)
            page_seasons: list[int] = []
            new_rows = 0
            for row in rows:
                result = self._map_row(row)
                if result is None or result.download_url in seen:
                    continue
                seen.add(result.download_url)
                new_rows += 1
                page_seasons.extend(result.season)
                if season_str not in result.title.upper():
                    continue
                # EZTV names shows its own way ("Law and Order SVU"), so a row
                # the API itself ties to this IMDb id is trusted over its title.
                result.id_matched = str(row.get("imdb_id") or "").lstrip(
                    "0"
                ) == imdb_num.lstrip("0")
                results.append(result)
            # Stop on the last page, on a mirror that repeats a page, and once
            # every release on the page is older than the wanted season.
            if len(rows) < _PAGE_SIZE or not new_rows:
                break
            if page_seasons and max(page_seasons) < season_number:
                break

        log.info("EZTV returned %s results", len(results))
        return results

    def _fetch_show_page(
        self, imdb_num: str, page: int, *, deadline: float
    ) -> list[dict]:
        key = (
            getattr(self, "site_id", None),
            self.config_revision,
            self.url,
            imdb_num,
            page,
        )
        with _show_page_cache_lock:
            cached = _show_page_cache.get(key)
        attempt = health.current()
        if cached is not None and not (attempt and attempt.refresh):
            if attempt:
                attempt.cached = True
            return cached
        rows = self._fetch_rows(
            {"limit": _PAGE_SIZE, "page": page, "imdb_id": imdb_num},
            deadline=deadline,
        )
        if rows:
            with _show_page_cache_lock:
                _show_page_cache[key] = rows
        return rows

    def search_movie(
        self,
        query: str,
        movie: Movie,
    ) -> list[IndexerQueryResult]:
        return []  # EZTV is TV only

    def _search_eztv(self, query: str) -> list[IndexerQueryResult]:
        """Fallback text-based search — EZTV API doesn't support query text,
        so we search by page and filter client-side."""
        params: dict[str, str | int] = {"limit": _PAGE_SIZE, "page": 1}
        results = self._fetch_eztv_api(params)
        # Show-wide searches append the metadata premiere year, but episode
        # releases normally omit it (or contain an episode air year instead).
        # Remove only that final appended token: a year may itself be the show
        # title (``1923 2022``), and season queries do not append a year.
        title_query = re.sub(r"\s+(?:19|20)\d{2}\s*$", "", query).strip()
        return [
            result
            for result in results
            if is_search_query_relevant(result, title_query)
        ]

    def _fetch_eztv_api(self, params: dict[str, str | int]) -> list[IndexerQueryResult]:
        results = [
            result
            for row in self._fetch_rows(params)
            if (result := self._map_row(row)) is not None
        ]
        log.info("EZTV returned %s results", len(results))
        return results

    def latest(self) -> list[IndexerQueryResult]:
        data = self._fetch_over_mirrors(
            _API_PATH, params={"limit": _PAGE_SIZE, "page": 1}, as_json=True
        )
        return [
            result
            for row in self._rows(data)
            if (result := self._map_row(row)) is not None
        ]

    def _fetch_rows(
        self, params: dict[str, str | int], *, deadline: float | None = None
    ) -> list[dict]:
        try:
            data = self._fetch_over_mirrors(
                _API_PATH, params=params, as_json=True, deadline=deadline
            )
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.warning("EZTV search failed (%s)", type(exc).__name__)
            return []
        return self._rows(data)

    @staticmethod
    def _rows(data: object) -> list[dict]:
        torrents = data.get("torrents") if isinstance(data, dict) else None
        if not isinstance(torrents, list):
            return []
        return [t for t in torrents if isinstance(t, dict)]

    def download_link(self, row: dict, title: str) -> str | None:
        """Accept a usable magnet, a first-party torrent or a bare v1 hash."""
        digest = canonical_btih(row.get("hash"))
        magnet = row.get("magnet_url")
        if magnet:
            if not isinstance(magnet, str) or not (actual := public_btih(magnet)):
                return None
            if row.get("hash") and actual != digest:
                return None
            return magnet
        torrent = row.get("torrent_url")
        if torrent:
            if (
                not isinstance(torrent, str)
                or len(torrent) > 4096
                or re.search(r"[\\\x00-\x20\ud800-\udfff]", torrent)
            ):
                return None
            try:
                parsed = urlsplit(torrent)
            except ValueError:
                return None
            if parsed.path and is_allowed_mirror_origin(
                f"{parsed.scheme}://{parsed.netloc}", self._mirror_list()
            ):
                return torrent
        return build_magnet(digest, title) if digest else None

    def _map_row(self, t: dict) -> IndexerQueryResult | None:
        title = t.get("filename") or t.get("title")
        if not usable_title(title):
            return None
        download_url = self.download_link(t, title)
        if not download_url:
            return None
        size_bytes = optional_count(t.get("size_bytes"))

        # EZTV's API has shipped this field as "seeds" historically but
        # some responses use "seeders" / "se". Try them all; leave the
        # field None when nothing matches so the UI can render "—"
        # instead of falsely claiming "0 seeders".
        raw_seed = None
        for key in ("seeds", "seeders", "se"):
            if key in t and t[key] is not None:
                raw_seed = t[key]
                break
        seeders = parse_seeders(raw_seed)

        return IndexerQueryResult(
            title=title,
            download_url=download_url,
            seeders=seeders,
            flags=[],
            size=size_bytes,
            usenet=False,
            age=age_from_unix(t.get("date_released_unix")),
            indexer="eztv",
        )
