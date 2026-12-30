"""Bounded, value-free diagnostics. Never serialize a provider's text or field names."""

from __future__ import annotations

import json
import re
from typing import Literal
from xml.etree.ElementTree import ParseError

from pydantic import BaseModel, ConfigDict, Field
from selectolax.lexbor import LexborHTMLParser

from miramedia import xml_safety
from miramedia.indexers.release_identity import (
    canonical_btih,
    public_btih,
    usable_title,
)

type Shape = Literal["valid", "empty", "drift", "review"]
type Operation = Literal["search", "latest"]
type Category = Literal["movies", "tv", "all"]
type Missing = Literal["container", "title", "size", "hash", "download", "row", "mode"]
type Container = Literal[
    "rss",
    "capabilities",
    "results table",
    "movies",
    "torrents",
    "hits",
    "results",
    "downloads",
]
type Mode = Literal["search", "tv-search", "movie-search"]
PARSER_REVISION = 1
_MAX_ROWS = 100_000


class ReadReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    site: str = Field(pattern="^[a-z0-9]{1,32}$")
    operation: Operation = "search"
    category: Category = "all"
    format_version: Literal[1] = 1
    parser_revision: int = PARSER_REVISION
    response: Literal["xml", "json", "html"]
    container: Container
    status: Shape
    rows: int = Field(ge=0, le=_MAX_ROWS)
    accepted: int = Field(ge=0, le=_MAX_ROWS)
    missing: list[Missing] = Field(default_factory=list, max_length=7)
    modes: list[Mode] = Field(default_factory=list, max_length=3)
    categories: list[int] = Field(default_factory=list, max_length=64)


class InvalidResponseError(ValueError):
    """A read failed a known structural or protocol check."""

    def __init__(self, reason: str = "drift") -> None:
        self.reason = reason
        super().__init__(reason)


def shape_status(*, container: bool, rows: int, accepted: int) -> Shape:
    if not container:
        return "drift"
    if not rows:
        return "empty"
    return "valid" if accepted else "review"


def _report(
    site: str,
    container: Container,
    rows: int | None = None,
    accepted: int = 0,
    missing: set[Missing] | None = None,
) -> ReadReport:
    status = shape_status(container=rows is not None, rows=rows or 0, accepted=accepted)
    if status == "drift":
        missing = {"container"}
    elif status == "review" and not missing:
        missing = {"row"}
    return ReadReport(
        site=site,
        response="xml"
        if container in ("rss", "capabilities")
        else "html"
        if container == "results table"
        else "json",
        container=container,
        status=status,
        rows=min(rows or 0, _MAX_ROWS),
        accepted=min(accepted, _MAX_ROWS),
        missing=sorted(missing or set()),
    )


def _hash(value: object) -> bool:
    return isinstance(value, str) and canonical_btih(value.strip()) is not None


def _movies(data: object) -> ReadReport:
    container = (
        data.get("data")
        if isinstance(data, dict) and data.get("status") == "ok"
        else None
    )
    if not isinstance(container, dict):
        return _report("yts", "movies")
    movies = container.get("movies")
    if movies is None and container.get("movie_count") == 0:
        movies = []
    if not isinstance(movies, list):
        return _report("yts", "movies")
    rows = valid = 0
    missing: set[Missing] = set()
    for movie in movies:
        torrents = movie.get("torrents") if isinstance(movie, dict) else None
        if not isinstance(torrents, list) or not torrents:
            rows += 1
            missing.add("download")
            continue
        for entry in torrents:
            rows += 1
            if not isinstance(entry, dict):
                missing.add("row")
                continue
            errors: set[Missing] = set()
            if not usable_title(movie.get("title_long") or movie.get("title")):
                errors.add("title")
            if not _hash(entry.get("hash")):
                errors.add("hash")
            size = entry.get("size_bytes")
            if type(size) is not int or not 0 < size < 2**63:
                errors.add("size")
            missing.update(errors)
            valid += int(not errors)
    return _report("yts", "movies", rows, valid, missing)


_JSON: dict[str, tuple[Container, str, str]] = {
    "eztv": ("torrents", "filename", "hash"),
    "torrentscsv": ("torrents", "name", "infohash"),
    "nekobt": ("results", "title", "infohash"),
    "knaben": ("hits", "title", "hash"),
    "thepiratebay": ("results", "name", "info_hash"),
    "subsplease": ("downloads", "show", "downloads"),
}


def _json_report(site: str, data: object) -> ReadReport:
    if site == "yts":
        return _movies(data)
    container, title, key = _JSON[site]
    if site == "thepiratebay":
        rows = data
        if (
            isinstance(rows, list)
            and len(rows) == 1
            and isinstance(rows[0], dict)
            and str(rows[0].get("id")) == "0"
        ):
            rows = []
    elif site == "subsplease":
        rows = list(data.values()) if isinstance(data, dict) else data
    else:
        if site == "nekobt" and isinstance(data, dict):
            data = data.get("data")
        rows = data.get(container) if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return _report(site, container)
    missing: set[Missing] = set()
    valid = 0
    eztv = None
    if site == "eztv":
        from miramedia.indexers.sites.eztv import EztvSite

        eztv = EztvSite()
    for entry in rows:
        if not isinstance(entry, dict):
            missing.add("row")
        elif not usable_title(
            name := entry.get(title) or (entry.get("title") if site == "eztv" else None)
        ):
            missing.add("title")
        elif eztv is not None:
            if eztv.download_link(entry, name):
                valid += 1
            else:
                missing.add(
                    "download"
                    if entry.get("magnet_url") or entry.get("torrent_url")
                    else "hash"
                )
        elif site == "thepiratebay" and str(entry.get("id")) == "0":
            missing.add("row")
        elif site == "subsplease":
            links = entry.get(key)
            if isinstance(links, list) and any(
                isinstance(item, dict)
                and isinstance(item.get("magnet"), str)
                and public_btih(item["magnet"])
                for item in links
            ):
                valid += 1
            else:
                missing.add("download")
        elif _hash(entry.get(key)):
            valid += 1
        else:
            missing.add("hash")
    return _report(site, container, len(rows), valid, missing)


_TABLES = {
    "nyaa": ("table.torrent-list", 'a[href^="magnet:?"]'),
    "limetorrents": ("table.table2", "div.tt-name a"),
    "torrentdownload": ("table.table2", "div.tt-name a"),
    "torrentdownloads": ("div.grey_bar3", 'a[href^="/torrent/"]'),
    "1337x": ("table.table-list", 'a[href*="/torrent/"]'),
    "ext": ("table.search-table", "a.torrent-title-link"),
    "uindex": ("table.sr-table", 'a[href^="/details.php?id="]'),
}


def _html_report(site: str, body: str) -> ReadReport:
    tree = LexborHTMLParser(body)
    selector, link = _TABLES[site]
    if tree.css_first('input[type="password"]') and not tree.css_first(selector):
        raise InvalidResponseError(reason="authentication")
    containers = tree.css(selector)
    if site == "torrentdownload":
        # This site puts an advertising table before both hits and misses.
        containers = [
            table
            for table in containers
            if not (
                (heading := table.css_first("th"))
                and heading.text(strip=True).casefold() == "fast links"
            )
        ]
    rows = containers
    if site != "torrentdownloads":
        rows = [
            row
            for table in containers
            for row in table.css("tr")
            if row.css_first("td") and not row.css_first('a[href^="/td.php?"]')
        ]
    if not rows:
        explicit = any(
            re.match(
                r"no (?:results|torrents) (?:returned|found)",
                n.text(strip=True),
                re.IGNORECASE,
            )
            for n in tree.css("h1,h2,h3,p")
        )
        intact = any(table.css_first("tbody,th") for table in containers)
        return _report(site, "results table", 0 if explicit or intact else None)
    from miramedia.indexers.sites import get_preloaded_sites

    # Run the same offline row parser that will consume this page. Detail
    # adapters expose a metadata-only step, so validation never performs I/O.
    adapter = get_preloaded_sites()[site]()
    parse = getattr(
        adapter,
        "_parse_row_metadata"
        if site in {"1337x", "torrentdownloads"}
        else "_parse_row",
    )
    valid = 0
    missing: set[Missing] = set()
    for row in rows:
        try:
            parsed = parse(row)
        except (
            IndexError,
            KeyError,
            ValueError,
            TypeError,
            OverflowError,
            AttributeError,
        ):
            parsed = None
        if parsed is None:
            missing.add("row" if row.css_first(link) else "title")
        elif isinstance(parsed, dict):
            if usable_title(parsed.get("title")):
                valid += 1
            else:
                missing.add("title")
        elif not usable_title(parsed.title):
            missing.add("title")
        elif parsed.download_url.startswith("magnet:") and not public_btih(
            parsed.download_url
        ):
            missing.add("hash")
        else:
            valid += 1
    return _report(site, "results table", len(rows), valid, missing)


def _xml_report(site: str, body: str, *, caps: bool = False) -> ReadReport:
    root = xml_safety.fromstring(body)
    error = root if root.tag == "error" else root.find(".//error")
    if error is not None:
        code = error.get("code", "")
        if code in {"100", "101", "102", "103", "104"}:
            raise InvalidResponseError(reason="authentication")
        if code in {"429", "910"}:
            raise InvalidResponseError(reason="rate_limit")
        raise InvalidResponseError(reason="api_error")
    if caps and root.tag == "caps":
        known: tuple[Mode, ...] = ("search", "tv-search", "movie-search")
        modes = [
            mode
            for mode in known
            if any(
                tag.get("available", "").lower() in {"yes", "1", "true"}
                for tag in root.findall(f"searching/{mode}")
            )
        ]
        categories = sorted(
            {
                int(cat.get("id", ""))
                for cat in root.findall("categories//category")
                if re.fullmatch("[0-9]{1,5}", cat.get("id", ""))
            }
        )[:64]
        return _report(
            site, "capabilities", len(known), len(modes), None if modes else {"mode"}
        ).model_copy(update={"modes": modes, "categories": categories})
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        return _report(site, "capabilities" if caps else "rss")
    rows = channel.findall("item")
    valid = 0
    missing: set[Missing] = set()
    for item in rows:
        title = (item.findtext("title") or "").strip()
        if site == "showrss":
            from miramedia.indexers.sites.showrss import release_fields

            title, info_hash = release_fields(item)
            if not usable_title(title):
                missing.add("title")
            elif not _hash(info_hash):
                missing.add("hash")
            else:
                valid += 1
        elif not usable_title(title):
            missing.add("title")
        elif site == "tokyotosho":
            from miramedia.indexers.sites.tokyotosho import magnet_hash

            if magnet_hash(item.findtext("description") or ""):
                valid += 1
            else:
                missing.add("hash")
        elif site in ("torznab", "animetosho"):
            from miramedia.indexers.backends.torznab_mixin import (
                parse_torznab_item,
                torznab_attrs,
            )

            if parse_torznab_item(item, torznab_attrs(item)) is None:
                missing.add("download" if item.find("enclosure") is None else "size")
            else:
                valid += 1
        else:
            valid += 1
    return _report(site, "rss", len(rows), valid, missing)


def inspect_body(site: str, body: object, *, caps: bool = False) -> ReadReport:
    """The site identifier comes only from the built-in registry or 'torznab'."""
    if site in _TABLES:
        return _html_report(site, body if isinstance(body, str) else "")
    if site in ("torznab", "tokyotosho", "showrss", "animetosho"):
        try:
            return _xml_report(site, body if isinstance(body, str) else "", caps=caps)
        except InvalidResponseError:
            raise
        except (ParseError, ValueError, LookupError, OverflowError):
            return _report(site, "capabilities" if caps else "rss")
    if site in _JSON or site in ("yts", "therarbg", "internetarchive"):
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except (ValueError, RecursionError):
                body = None
        if site in ("therarbg", "internetarchive"):
            from miramedia.indexers.sites import internetarchive, therarbg

            provider = therarbg if site == "therarbg" else internetarchive
            try:
                checked = provider.inspect_rows(body)
            except ValueError:
                return _report(site, "results")
            return _report(
                site, "results", checked.count, len(checked.accepted), checked.missing
            )
        return _json_report(site, body)
    from miramedia.indexers import sites

    registry = {
        **sites.get_preloaded_sites(),
        **sites.get_candidate_sites(),
    }
    validator = getattr(registry.get(site), "validate_probe", None)
    if validator is None:
        return _report("custom", "results")
    kind: Container = "results table" if site == "bitsearch" else "results"
    try:
        count = validator(body if isinstance(body, str) else json.dumps(body))
    except (ValueError, TypeError, ParseError, RecursionError):
        return _report(site, kind)
    return _report(site, kind, count, count)
