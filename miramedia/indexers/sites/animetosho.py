"""Anime Tosho public Torznab. The feed labels many items as both TV and movies."""

from __future__ import annotations

from urllib.parse import urlsplit
from xml.etree.ElementTree import Element, ParseError

from miramedia import xml_safety
from miramedia.indexers.backends.torznab_mixin import (
    TorznabMixin,
    parse_torznab_item,
    torznab_attrs,
    torznab_channel,
    torznab_values,
)
from miramedia.indexers.release_identity import canonical_btih, public_btih
from miramedia.indexers.relevance import (
    is_search_query_relevant,
    is_year_relevant,
    looks_like_episode,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.sites._public import imdb_number, usable_query
from miramedia.indexers.sites.base import BaseSite, build_magnet
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

_FEED = "/api/torznab"
_LIMIT = 50
_CATEGORIES = {"tv": "5070", "movies": "2020"}


def _identifiers(media: Movie | Show, *, tv: bool) -> dict[str, str]:
    ids = {}
    if imdb := imdb_number(media.imdb_id):
        ids["imdbid"] = imdb
    if media.metadata_provider == "tmdb" or (tv and media.metadata_provider == "tvdb"):
        value = media.external_id
        if value.isascii() and value.isdecimal() and len(value) <= 10:
            ids[media.metadata_provider + "id"] = value
    return ids


def _accept_download(item: Element, hit: IndexerQueryResult) -> bool:
    hashes: set[str | None] = {
        canonical_btih(s) for s in torznab_values(item, "infohash", "info_hash")
    }
    hashes.update(public_btih(s) for s in torznab_values(item, "magneturl"))
    if hit.download_url.startswith("magnet:"):
        hashes.add(public_btih(hit.download_url))
    else:
        url = urlsplit(hit.download_url)
        if (
            url.scheme != "https"
            or url.netloc != "storage.animetosho.net"
            or not url.path.endswith(".torrent")
            or (url.query and not hashes)
            or url.fragment
        ):
            return False
    if hashes:
        if len(hashes) != 1 or not (digest := hashes.pop()):
            return False
        hit.download_url = build_magnet(digest, hit.title)
    return True


def _map_item(
    item: Element, params: dict, year: int | None
) -> IndexerQueryResult | None:
    attrs = torznab_attrs(item)
    hit = parse_torznab_item(item, attrs)
    if (
        not hit
        or hit.usenet
        or hit.size <= 0
        or not (item.findtext("title") or "").strip()
    ):
        return None
    categories = set(torznab_values(item, "category"))
    if params["cat"] not in categories or not _accept_download(item, hit):
        return None
    tv = params["cat"] == "5070"
    series = looks_like_episode(hit.title) or bool(attrs.get("episode"))
    if (not tv and series) or (tv and "2020" in categories and not series):
        return None
    if year and any(value != str(year) for value in torznab_values(item, "year")):
        return None
    if "season" in params:
        season = params["season"]
        if hit.season and season not in hit.season:
            return None
        if attrs.get("season") and attrs["season"].lstrip("0") != str(season).lstrip(
            "0"
        ):
            return None
    for key in ("imdbid", "tvdbid", "tmdbid"):
        if key not in params:
            continue
        for value in torznab_values(item, key, key.removesuffix("id")):
            reported = imdb_number(value) if key == "imdbid" else value
            if reported != params[key]:
                return None
            hit.id_matched = True
    if not hit.id_matched and not is_search_query_relevant(hit, params.get("q", "")):
        return None
    return hit


class AnimeToshoSite(BaseSite, TorznabMixin):
    name = "animetosho"
    url = "https://feed.animetosho.net"
    supports_movies = False
    test_path = _FEED + "?t=caps"

    @classmethod
    def validate_probe(cls, text: str) -> int:
        msg = "Invalid Anime Tosho capabilities"
        try:
            caps = xml_safety.fromstring(text)
        except ParseError:
            raise ValueError(msg) from None
        modes = {
            node.tag
            for node in caps.findall("searching/*")
            if node.get("available") == "yes"
        }
        categories = {node.get("id") for node in caps.findall("categories/category")}
        if (
            caps.tag != "caps"
            or not {"search", "tv-search"} <= modes
            or "5070" not in categories
        ):
            raise ValueError(msg)
        return len(modes)

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search(query, category, {"t": "search"})

    def search_show(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        return self._search(
            query,
            "tv",
            {"t": "tvsearch", "season": season_number, **_identifiers(show, tv=True)},
        )

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        if not self.supports_movies:
            return []
        rows = self._search(
            query,
            "movies",
            {"t": "movie", **_identifiers(movie, tv=False)},
            year=movie.year,
        )
        return [row for row in rows if is_year_relevant(row.title, movie.year)]

    def _search(
        self, query: str, category: str, params: dict, *, year: int | None = None
    ) -> list[IndexerQueryResult]:
        if category not in _CATEGORIES or (
            category == "movies" and not self.supports_movies
        ):
            return []
        if usable_query(query):
            params["q"] = query.strip()
        elif not any(c.isalnum() for c in query) or not {
            "tmdbid",
            "tvdbid",
            "imdbid",
        }.intersection(params):
            return []
        params.update(cat=_CATEGORIES[category], limit=_LIMIT)

        def parse(text: str) -> list[IndexerQueryResult]:
            results = []
            for item in torznab_channel(text).findall("item")[:_LIMIT]:
                if hit := _map_item(item, params, year):
                    hit.indexer = self.name
                    results.append(hit)
            return results

        return self._fetch_over_mirrors(_FEED, params=params, parse_text=parse)
