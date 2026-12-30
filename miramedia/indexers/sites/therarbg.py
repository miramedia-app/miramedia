"""TheRARBG keyword search. The provider uses colon-separated path controls."""

from __future__ import annotations

import json
import re
from urllib.parse import quote

from miramedia.indexers.age import age_from_unix
from miramedia.indexers.relevance import (
    is_search_query_relevant,
    is_year_relevant,
    looks_like_episode,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.sites._public import (
    PublicRows,
    imdb_number,
    public_release,
    public_rows,
    usable_query,
)
from miramedia.indexers.sites.base import BaseSite
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

_LIMIT = 50
_CATEGORIES = {"movies": "Movies", "tv": "TV"}


def _path(query: str, category: str) -> str:
    keywords = quote(re.sub(r"[\W_]+", " ", query).strip(), safe="")
    return f"/get-posts/order:-a:category:{_CATEGORIES[category]}:keywords:{keywords}:paginate_by:{_LIMIT}:format:json/"


def inspect_rows(payload: object) -> PublicRows:
    return public_rows(
        payload,
        "results",
        limit=_LIMIT,
        title="n",
        digest="h",
        size="s",
        valid_row=lambda row: isinstance(row.get("c"), str) and bool(row["c"].strip()),
    )


def _rows(payload: object) -> list[dict]:
    return inspect_rows(payload).validated()


class TheRarbgSite(BaseSite):
    name = "therarbg"
    url = "https://therarbg.to"
    supports_tv = False
    test_path = _path("Sintel", "movies")

    @classmethod
    def validate_probe(cls, text: str) -> int:
        return len(_rows(json.loads(text)))

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search(query, category)

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        return self._search(query, "movies", imdb_id=movie.imdb_id, year=movie.year)

    def search_show(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        return self._search(query, "tv", imdb_id=show.imdb_id, season=season_number)

    def _search(
        self,
        query: str,
        category: str,
        *,
        imdb_id: str | None = None,
        year: int | None = None,
        season: int | None = None,
    ) -> list[IndexerQueryResult]:
        if category not in _CATEGORIES or not usable_query(query):
            return []
        if category == "tv" and not self.supports_tv:
            return []
        rows = self._fetch_over_mirrors(
            _path(query, category), as_json=True, parse_json=_rows
        )
        results: list[IndexerQueryResult] = []
        expected = imdb_number(imdb_id)
        for row in rows:
            if row.get("c") != _CATEGORIES[category]:
                continue
            reported = imdb_number(row.get("i"))
            if expected and row.get("i") and reported != expected:
                continue
            hit = public_release(
                self.name,
                title=row.get("n"),
                digest=row.get("h"),
                size=row.get("s"),
                age=age_from_unix(row.get("a")),
                seeders=row.get("se"),
            )
            if not hit or not is_search_query_relevant(hit, query):
                continue
            if category == "movies":
                if looks_like_episode(hit.title) or not is_year_relevant(
                    hit.title, year
                ):
                    continue
                if (
                    year
                    and not (expected and expected == reported)
                    and not re.search(rf"\b{year}\b", hit.title)
                ):
                    continue
            if season is not None and hit.season and season not in hit.season:
                continue
            # This was a text lookup. A matching IMDb field cannot waive relevance.
            results.append(hit)
        return results
