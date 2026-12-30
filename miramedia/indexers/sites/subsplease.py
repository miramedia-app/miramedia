"""SubsPlease — the SubsPlease anime release group's own JSON search API.

The API only lists SubsPlease releases. It has no seeders and its release
names use ``Show S2 - 05``, not ``S02E05``, so queries are rewritten to that
form before the search.
"""

from __future__ import annotations

import logging
import re
from typing import ClassVar, cast
from urllib.parse import parse_qs, urlparse

from miramedia.indexers import health
from miramedia.indexers.age import age_from_rfc822
from miramedia.indexers.release_identity import public_btih, usable_title
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.sites._public import optional_count
from miramedia.indexers.sites.base import BaseSite, build_magnet
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_API_PATH = "/api/"
_GROUP_TAG_RE = re.compile(r"\[?SubsPlease\]?", re.IGNORECASE)
_RESOLUTION_RE = re.compile(r"\b\d{3,4}p\b", re.IGNORECASE)
_EPISODE_RE = re.compile(r"\bS(\d{1,3})(?:E(\d{1,4}))?\b", re.IGNORECASE)
_TRAILING_YEAR_RE = re.compile(r"\s+(?:19|20)\d{2}$")
_FILE_EXT_RE = re.compile(r"\.(?:mkv|mp4)$", re.IGNORECASE)


def _season_episode(match: re.Match[str]) -> str:
    season = int(match.group(1))
    episode = match.group(2)
    parts = [f"S{season}"] if season > 1 else []
    if episode is not None:
        parts.append(f"{int(episode):02d}")
    return " ".join(parts)


def subsplease_query(query: str) -> str:
    """Rewrite a search query to SubsPlease's naming (``Show S2 - 05``).

    ``S02E05`` becomes ``S2 05`` and ``S01E05`` becomes ``05``; the API
    matches the words and drops the dash. Resolution tokens, the group tag
    and a trailing year are removed, because the API finds nothing with them.
    """
    text = _GROUP_TAG_RE.sub(" ", query)
    text = _RESOLUTION_RE.sub(" ", text)
    text = _EPISODE_RE.sub(_season_episode, text)
    text = " ".join(text.split())
    return _TRAILING_YEAR_RE.sub("", text).strip()


class SubsPleaseSite(BaseSite):
    name = "subsplease"
    url = "https://subsplease.org"
    available_urls: ClassVar[list[str]] = ["https://subsplease.org"]
    supports_tv = True
    # The API also lists the group's anime films (``episode: "Movie"``).
    supports_movies = True
    cloudflare_protected = False
    has_latest = True
    default_enabled = True
    test_path = f"{_API_PATH}?f=latest&tz=UTC"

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
        return self._search(query, movies_only=True)

    def _search(
        self, query: str, *, movies_only: bool = False
    ) -> list[IndexerQueryResult]:
        term = subsplease_query(query)
        if not term:
            return []
        params = {"f": "search", "tz": "UTC", "s": term}
        try:
            payload = self._fetch_over_mirrors(_API_PATH, params=params, as_json=True)
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.warning("SubsPlease search failed (%s)", type(exc).__name__)
            return []

        results = self._map_payload(payload, movies_only=movies_only)
        log.info("SubsPlease returned %s results", len(results))
        return results

    def latest(self) -> list[IndexerQueryResult]:
        return self._map_payload(
            self._fetch_over_mirrors(
                _API_PATH, params={"f": "latest", "tz": "UTC"}, as_json=True
            )
        )

    def _map_payload(
        self, payload: object, *, movies_only: bool = False
    ) -> list[IndexerQueryResult]:
        # No results come back as ``[]`` instead of an object.
        if not isinstance(payload, dict):
            return []

        results: list[IndexerQueryResult] = []
        for entry in payload.values():
            if not isinstance(entry, dict):
                continue
            entry = cast(dict[str, object], entry)
            is_movie = str(entry.get("episode", "")).strip().lower() == "movie"
            if movies_only and not is_movie:
                continue
            results.extend(self._map_entry(entry))
        return results

    def _map_entry(self, entry: dict[str, object]) -> list[IndexerQueryResult]:
        downloads = entry.get("downloads")
        if not isinstance(downloads, list):
            return []
        show = entry.get("show")
        if not usable_title(show):
            return []
        show = show.strip()
        episode = str(entry.get("episode") or "").strip()
        age = age_from_rfc822(entry.get("release_date"))

        results: list[IndexerQueryResult] = []
        for download in downloads:
            if not isinstance(download, dict):
                continue
            magnet = download.get("magnet")
            if not isinstance(magnet, str) or not (digest := public_btih(magnet)):
                continue
            query = parse_qs(urlparse(magnet).query)
            # The magnet's display name is the real file name; the composed
            # name is the same format the group uses, for magnets without one.
            display_names = query.get("dn") or []
            title = (
                _FILE_EXT_RE.sub("", display_names[0]).strip() if display_names else ""
            )
            if not title:
                res = str(download.get("res") or "").strip()
                title = f"[SubsPlease] {show} - {episode} ({res}p)"
            if not usable_title(title):
                continue
            rebuilt = build_magnet(digest, title)
            sizes = query.get("xl") or []
            size = optional_count(sizes[0]) if sizes else 0
            results.append(
                IndexerQueryResult(
                    title=title,
                    download_url=rebuilt,
                    seeders=None,
                    flags=[],
                    size=size,
                    usenet=False,
                    age=age,
                    indexer="subsplease",
                )
            )
        return results
