"""BitSearch candidate. No requests outside the single search page."""

from __future__ import annotations

from datetime import UTC, datetime

from selectolax.lexbor import LexborHTMLParser, LexborNode

from miramedia.indexers.age import age_from_date
from miramedia.indexers.release_identity import public_btih
from miramedia.indexers.relevance import (
    is_search_query_relevant,
    is_year_relevant,
    looks_like_episode,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.sites._public import public_release, usable_query
from miramedia.indexers.sites.base import BaseSite
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show


def _field(card: LexborNode, selector: str) -> str:
    field = card.css_first(".torrent-result-meta " + selector)
    return field.text(strip=True) if field else ""


def _age(label: str) -> int | None:
    try:
        day = datetime.strptime(label, "%m/%d/%Y").replace(tzinfo=UTC).date()
    except ValueError:
        return None
    return age_from_date(day)


class BitSearchSite(BaseSite):
    name = "bitsearch"
    url = "https://bitsearch.eu"
    supports_tv = False
    test_path = "/search?q=Sintel"

    @classmethod
    def validate_probe(cls, text: str) -> int:
        return len(cls._cards(text))

    @classmethod
    def _cards(cls, text: str) -> list[IndexerQueryResult]:
        container = LexborHTMLParser(text).css_first(".torrent-results")
        cards = container.css(".torrent-result-card") if container else []
        if not cards:
            if container and any(
                node.text(strip=True) == "No results found"
                for node in container.css("h3")
            ):
                return []
            msg = "Missing BitSearch results"
            raise ValueError(msg)
        hits: dict[str, IndexerQueryResult] = {}
        for card in cards[:50]:
            titles = card.css("h3 a")
            if len(titles) != 1:
                continue
            # Mobile and desktop actions normally contain the same magnet.
            hashes = {
                public_btih(anchor.attributes.get("href") or "")
                for anchor in card.css('a[href^="magnet:"]')
            }
            if len(hashes) != 1 or not (digest := hashes.pop()) or digest in hits:
                continue
            release = public_release(
                cls.name,
                title=titles[0].text(strip=True),
                digest=digest,
                size=_field(card, ".fa-download + span"),
                seeders=_field(card, ".fa-arrow-up + span span"),
                age=_age(_field(card, ".fa-calendar + span")),
            )
            if release:
                hits[digest] = release
        return list(hits.values())

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        if not usable_query(query) or category not in {"tv", "movies"}:
            return []
        if category == "tv" and not self.supports_tv:
            return []
        rows = self._fetch_over_mirrors(
            "/search", params={"q": query.strip()}, parse_text=self._cards
        )
        return [
            row
            for row in rows
            if is_search_query_relevant(row, query)
            and looks_like_episode(row.title) == (category == "tv")
        ]

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        return [
            row
            for row in self.search(query, "movies")
            if is_year_relevant(row.title, movie.year)
        ]

    def search_show(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        return [row for row in self.search(query, "tv") if season_number in row.season]
