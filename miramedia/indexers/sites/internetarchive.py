"""Open-film pilot on the Internet Archive search and item metadata APIs."""

from __future__ import annotations

import json
import re
from urllib.parse import urlencode

from miramedia.indexers.age import age_from_iso
from miramedia.indexers.http_retry import indexer_fanout_deadline
from miramedia.indexers.query_text import normalized_name_variants
from miramedia.indexers.release_identity import canonical_btih
from miramedia.indexers.relevance import (
    is_title_relevant,
    is_year_relevant,
    looks_like_episode,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.sites._public import (
    PublicRows,
    byte_count,
    public_release,
    public_rows,
    usable_query,
)
from miramedia.indexers.sites.base import BaseSite
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

_SEARCH = "/advancedsearch.php"
_FIELDS = "identifier,title,publicdate,btih,item_size,collection,licenseurl,year,mediatype,access-restricted-item"
_ROWS = 15
_COLLECTIONS = {
    "opensource_movies",
    "more_animation",
    "animationandcartoons",
    "feature_films",
    "prelinger",
}
_OPEN_LICENSE = re.compile(
    r"https?://creativecommons\.org/(?:licenses/(?:by|by-sa)/[1-4]\.0/(?:[a-z]{2}/)?|publicdomain/(?:zero|mark)/1\.0/?)"
)
_IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}")
_VIDEO = re.compile(r".+\.(?:mp4|mkv|ogv|webm|avi|mov|mpe?g|m4v)", re.IGNORECASE)
_VIDEO_FORMATS = {
    "cinepack",
    "matroska",
    "mpeg4",
    "512kb mpeg4",
    "mpeg2",
    "mpeg1",
    "ogg video",
    "webm",
    "h.264",
    "h.264 ia",
    "quicktime",
}


def _params(query: str) -> dict:
    literal = re.sub(r'([+\-!(){}\[\]^"~*?:\\/&|])', r"\\\1", " ".join(query.split()))
    return {
        "q": f'mediatype:movies AND format:"Archive BitTorrent" AND title:"{literal}"',
        "fl[]": _FIELDS,
        "output": "json",
        "rows": _ROWS,
    }


def inspect_rows(payload: object) -> PublicRows:
    response = payload.get("response") if isinstance(payload, dict) else None
    return public_rows(
        response,
        "docs",
        limit=_ROWS,
        title="title",
        digest="btih",
        size="item_size",
        valid_row=lambda row: (
            isinstance(row.get("identifier"), str)
            and bool(_IDENTIFIER.fullmatch(row["identifier"]))
        ),
    )


def _docs(payload: object) -> list[dict]:
    return inspect_rows(payload).validated()


def _open_film(item: dict) -> bool:
    collections = item.get("collection")
    if isinstance(collections, str):
        collections = [collections]
    return (
        item.get("mediatype") == "movies"
        and item.get("access-restricted-item") in (None, False, "false", "0")
        and not item.get("dark")
        and isinstance(collections, list)
        and any(isinstance(c, str) and c in _COLLECTIONS for c in collections)
        and bool(_OPEN_LICENSE.fullmatch(str(item.get("licenseurl"))))
    )


def _eligible(doc: dict, names: list[str], year: int | None) -> bool:
    title = doc["title"]
    return (
        _open_film(doc)
        and not looks_like_episode(title)
        and is_title_relevant(title, names, year)
        and is_year_relevant(title, year)
        and (not year or str(doc.get("year")) == str(year))
    )


def _verified(doc: dict, detail: dict | list) -> bool:
    if (
        not isinstance(detail, dict)
        or detail.get("is_dark")
        or detail.get("is_restricted")
    ):
        return False
    metadata = detail.get("metadata")
    if not isinstance(metadata, dict) or not _open_film(metadata):
        return False
    if any(doc[k] != metadata.get(k) for k in ("identifier", "title")):
        return False
    for key in ("year", "date"):
        if (
            metadata.get(key)
            and doc.get("year")
            and str(metadata[key])[:4] != str(doc["year"])
        ):
            return False
    if byte_count(detail.get("item_size")) != byte_count(doc["item_size"]):
        return False
    files = detail.get("files")
    if (
        not isinstance(files, list)
        or len(files) > 1000
        or not all(isinstance(f, dict) for f in files)
    ):
        return False
    torrents = [
        file
        for file in files
        if file.get("format") == "Archive BitTorrent"
        or str(file.get("name")).casefold().endswith(".torrent")
    ]
    if len(torrents) != 1:
        return False
    torrent = torrents[0]
    if (
        torrent.get("name") != f"{doc['identifier']}_archive.torrent"
        or torrent.get("format") != "Archive BitTorrent"
        or torrent.get("private")
        or not byte_count(torrent.get("size"))
        or canonical_btih(torrent.get("btih")) != canonical_btih(doc["btih"])
    ):
        return False
    return any(
        _VIDEO.fullmatch(str(file.get("name")))
        and str(file.get("format")).casefold() in _VIDEO_FORMATS
        and not file.get("private")
        and byte_count(file.get("size"))
        for file in files
    )


class InternetArchiveSite(BaseSite):
    name = "internetarchive"
    url = "https://archive.org"
    supports_tv = False
    test_path = _SEARCH + "?" + urlencode(_params("Sintel"))

    @classmethod
    def validate_probe(cls, text: str) -> int:
        return len(_docs(json.loads(text)))

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search(query) if category == "movies" else []

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        return self._search(query, year=movie.year)

    def search_show(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        return []

    def _search(
        self, query: str, *, year: int | None = None
    ) -> list[IndexerQueryResult]:
        names = normalized_name_variants(query)
        if not names or not usable_query(query):
            return []
        deadline = indexer_fanout_deadline()
        docs = self._fetch_over_mirrors(
            _SEARCH,
            params=_params(query),
            as_json=True,
            parse_json=_docs,
            deadline=deadline,
        )
        finalists: dict[str, dict] = {}
        for doc in docs:
            digest = canonical_btih(doc.get("btih"))
            if digest and _eligible(doc, names, year):
                finalists.setdefault(digest, doc)
            if len(finalists) == 3:
                break

        origin = self._ordered_mirrors()[0]

        # Use the search worker so a denial or Retry-After reaches the site
        # health collector before another metadata request can start.
        results: list[IndexerQueryResult] = []
        for doc in finalists.values():
            detail = self._fetch_json(
                f"{origin}/metadata/{doc['identifier']}", deadline=deadline
            )
            if _verified(doc, detail):
                # The torrent covers the item. A video track or descriptor is smaller.
                hit = public_release(
                    self.name,
                    title=doc["title"],
                    digest=doc["btih"],
                    size=doc["item_size"],
                    age=age_from_iso(doc.get("publicdate")),
                )
                if hit:
                    results.append(hit)
        return results
