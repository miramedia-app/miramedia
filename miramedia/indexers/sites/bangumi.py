"""Bangumi Moe. Keyword search and the unfiltered latest page are separate APIs."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import ClassVar

from miramedia.indexers.age import age_from_iso
from miramedia.indexers.http_retry import indexer_fanout_deadline
from miramedia.indexers.release_identity import canonical_btih, public_btih
from miramedia.indexers.relevance import (
    is_search_query_relevant,
    is_year_relevant,
    looks_like_episode,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.sites._public import json_rows, public_release, usable_query
from miramedia.indexers.sites.base import BaseSite
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

_SEARCH = "/api/v2/torrent/search"
_LATEST = "/api/torrent/latest"
_TV = {"549ef207fe682f7549f1ea90", "54967e14ff43b99e284d0bf7"}
_MOVIES = {"549cc9369310bc7d04cddf9f"}
_SUBTITLES = re.compile(
    r"\.(?:srt|ass|ssa|vtt|sub)$|\bsub(?:title)?s?[ ._-]+only\b|字幕檔|字幕档",
    re.IGNORECASE,
)


def _rows(payload: object) -> list[dict]:
    if isinstance(payload, dict) and payload.get("success", True) is not True:
        msg = "Bangumi search rejected"
        raise ValueError(msg)
    return json_rows(
        payload,
        "torrents",
        limit=50,
        required=("title", "category_tag_id", "infoHash", "size"),
    )


def _published(row: dict) -> datetime:
    try:
        timestamp = datetime.fromisoformat(str(row.get("publish_time")))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=UTC)


class BangumiSite(BaseSite):
    name = "bangumi"
    url = "https://bangumi.moe"
    supports_movies = False
    test_path = _SEARCH
    test_data: ClassVar[dict[str, str]] = {"query": "Sintel"}

    @classmethod
    def validate_probe(cls, text: str) -> int:
        return len(_rows(json.loads(text)))

    def _hits(self, rows: list[dict], category: str) -> list[IndexerQueryResult]:
        allowed = _TV if category == "tv" else _MOVIES
        hits: dict[str, IndexerQueryResult] = {}
        for row in rows:
            tag = row.get("category_tag_id")
            if not isinstance(tag, str) or tag not in allowed:
                continue
            digest = canonical_btih(row.get("infoHash"))
            if not digest or digest in hits:
                continue
            if row.get("magnet") and public_btih(str(row["magnet"])) != digest:
                continue
            hit = public_release(
                self.name,
                title=row.get("title"),
                digest=digest,
                size=row.get("size"),
                seeders=row.get("seeders"),
                age=age_from_iso(row.get("publish_time")),
            )
            if hit and not _SUBTITLES.search(hit.title):
                hits[digest] = hit
        return list(hits.values())

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        if category not in {"tv", "movies"} or not usable_query(query):
            return []
        if category == "movies" and not self.supports_movies:
            return []
        deadline = indexer_fanout_deadline()

        def post(url: str, params: dict) -> dict | list:
            payload = self._post_form_json(url, params, deadline=deadline)
            _rows(payload)
            return payload

        payload = self._fetch_over_mirrors(
            _SEARCH, params={"query": query.strip()}, fetch=post, deadline=deadline
        )
        return [
            hit
            for hit in self._hits(_rows(payload), category)
            if is_search_query_relevant(hit, query)
        ]

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        return [
            hit
            for hit in self.search(query, "movies")
            if is_year_relevant(hit.title, movie.year)
            and not looks_like_episode(hit.title)
        ]

    def search_show(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        return [
            hit
            for hit in self.search(query, "tv")
            if not hit.season or season_number in hit.season
        ]

    def latest(self) -> list[IndexerQueryResult]:
        rows = self._fetch_over_mirrors(_LATEST, parse_json=_rows)
        return self._hits(sorted(rows, key=_published, reverse=True), "tv")
