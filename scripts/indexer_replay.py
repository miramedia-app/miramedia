"""Compare a production parser with reviewed examples, without a live indexer."""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from unittest.mock import patch
from xml.etree.ElementTree import ParseError

from selectolax.lexbor import LexborHTMLParser

# Allow a direct script run in the non-packaged uv project.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from miramedia.indexers.contracts import PARSER_REVISION, inspect_body
from miramedia.indexers.release_identity import canonical_btih, public_btih
from miramedia.indexers.sites import get_candidate_sites, get_preloaded_sites
from miramedia.indexers.sites.nyaa import NyaaSite
from miramedia.indexers.sites.yts import YtsSite

ROOT = (
    Path(__file__).resolve().parents[1] / "tests/fixtures/indexer_sites/qualification"
)


@dataclass(frozen=True)
class Identity:
    site: str
    case: str
    operation: str = "search"
    category: str = "movies"
    format_version: int = 1
    parser_revision: int = 1


# Expectations are separate from the captured shape. A fixture edit cannot
# silently redefine which releases the production parser must identify.
CASES = {
    Identity("yts", "movie"): ("a" * 40,),
    Identity("yts", "empty"): (),
    Identity("nyaa", "table"): ("b" * 40,),
    Identity("therarbg", "movie"): ("a" * 40,),
    Identity("internetarchive", "movie"): ("d" * 40,),
    Identity("bitsearch", "movie"): ("a" * 40,),
    Identity("animetosho", "tv", category="tv"): ("a" * 40, "b" * 40, "c" * 40),
    Identity("bangumi", "tv", category="tv"): ("e" * 40, "f" * 40),
}

# Neither the method nor the query can come from a fixture.
_READS = {
    "therarbg": ("_fetch_json", "Sintel"),
    "internetarchive": ("_fetch_json", "Sintel"),
    "bitsearch": ("_fetch", "Sintel"),
    "animetosho": ("_fetch", "Caminandes"),
    "bangumi": ("_post_form_json", "水の星"),
}


def compare_case(expected: object, actual: object) -> str:
    return "matched" if expected == actual else "wrong_case"


def suggest_size(rows: list[dict], *, yts: bool = False) -> dict[str, str] | None:
    """Generate a reviewable, synthetic test without copying supplier content."""
    expected = "size_bytes" if yts else "size"
    if not rows or any(
        expected in row or not canonical_btih(row.get("hash")) for row in rows
    ):
        return None
    candidates = [
        key
        for key in ("size", "bytes", "size_bytes", "filesize")
        if all(type(row.get(key)) is int and 0 < row[key] < 2**63 for row in rows)
    ]
    if len(candidates) != 1:
        return None
    field = candidates[0]
    if yts:
        regression = (
            "def test_yts_renamed_size():\n"
            "    from miramedia.indexers.sites.yts import YtsSite\n"
            f"    item = {{'{field}': 1024, 'hash': 'a' * 40}}\n"
            "    movie = {'title': 'Open Movie', 'torrents': [item]}\n"
            "    rows = YtsSite()._map_movies({'status': 'ok', 'data': {'movies': [movie]}})\n"
            "    assert [row.size for row in rows] == [1024]"
        )
    else:
        regression = (
            "def test_renamed_size():\n"
            "    from miramedia.indexers.sites.thepiratebay import ThePirateBaySite\n"
            f"    item = {{'{field}': 1024, 'info_hash': 'a' * 40, 'name': 'Open Movie'}}\n"
            "    rows = ThePirateBaySite()._map_rows([item])\n"
            "    assert [row.size for row in rows] == [1024]"
        )
    return {
        "suggestion": f"Review {field} as a possible replacement for {expected}.",
        "regression": regression,
    }


def _yts_repair(body: object) -> dict[str, str] | None:
    data = body.get("data") if isinstance(body, dict) else None
    movies = data.get("movies") if isinstance(data, dict) else None
    if not isinstance(movies, list):
        return None
    rows = []
    for movie in movies:
        items = movie.get("torrents") if isinstance(movie, dict) else None
        if (
            not isinstance(items, list)
            or not items
            or not all(isinstance(x, dict) for x in items)
        ):
            return None
        rows.extend(items)
    return suggest_size(rows, yts=True)


def synthetic_table(page: str) -> str | None:
    """Copy only reviewed structural roles. Output never includes source text or URLs."""
    if len(page) > 256_000:
        return None
    tables = LexborHTMLParser(page).css("table.torrent-list")
    if len(tables) != 1:
        return None
    rebuilt = []
    for index, row in enumerate(tables[0].css("tbody tr")[:50]):
        columns = row.css("td")
        if not 7 <= len(columns) <= 12:
            return None
        cells = [
            "",
            "<a>Open Movie</a>" if columns[1].css_first("a") else "",
            f'<a href="magnet:?xt=urn:btih:{index + 1:040x}">Source</a>'
            if columns[2].css_first('a[href^="magnet:?"]')
            else "",
            "10 MB",
            "",
            "3",
            "",
        ] + [""] * (len(columns) - 7)
        rebuilt.append(
            "<tr>" + "".join(f"<td>{value}</td>" for value in cells) + "</tr>"
        )
    return '<table class="torrent-list"><tbody>' + "".join(rebuilt) + "</tbody></table>"


def _load(identity: Identity) -> object:
    root = ROOT.resolve(strict=True)
    path = (root / f"{identity.site}-{identity.case}.json").resolve(strict=True)
    if (
        not path.is_relative_to(root)
        or not path.is_file()
        or path.stat().st_size > 256_000
    ):
        raise ValueError
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise TypeError
    body = document.pop("body")
    expected = asdict(identity)
    if compare_case(expected, document) != "matched" or any(
        type(document[key]) is not type(value) for key, value in expected.items()
    ):
        raise ValueError
    return body


def _parse(identity: Identity, body: object) -> tuple[tuple[str, ...], str]:
    responses = [body]
    if identity.site == "internetarchive":
        if not isinstance(body, dict):
            raise TypeError
        responses = [body["search"], body["metadata"]]
        body = responses[0]
    report = inspect_body(identity.site, body)
    if identity.site == "yts" and isinstance(body, dict):
        rows = YtsSite()._map_movies(body)
    elif identity.site == "nyaa" and isinstance(body, str):
        parser = NyaaSite()
        tree = LexborHTMLParser(body)
        if len(tree.css("table.torrent-list")) != 1:
            raise ValueError
        rows = [
            hit
            for node in tree.css("table.torrent-list tbody tr")
            if (hit := parser._parse_row(node))
        ]
    elif identity.site in _READS:
        site = (get_preloaded_sites() | get_candidate_sites())[identity.site]()
        site.url = "https://fixture.example"
        site.mirror_urls = []
        method, query = _READS[identity.site]
        if not isinstance(body, str if method == "_fetch" else dict):
            raise TypeError
        with (
            patch.object(site, method, side_effect=responses),
            patch.object(site, "_mirror_succeeded"),
            patch.object(site, "_mirror_failed"),
        ):
            rows = site.search(query, identity.category)
    else:
        raise ValueError
    return tuple(
        sorted(public_btih(row.download_url) or "" for row in rows)
    ), report.status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--compare-revision", type=int)
    opts = parser.parse_args(argv)
    identity = next(
        (key for key in CASES if (key.site, key.case) == (opts.site, opts.case)), None
    )
    if (
        identity is None
        or (
            opts.compare_revision
            if opts.compare_revision is not None
            else identity.parser_revision
        )
        != PARSER_REVISION
    ):
        sys.stdout.write('{"status":"wrong_case"}\n')
        return 2
    expected = CASES[identity]
    started = time.monotonic()
    calls = 0

    def deny(*_args: object, **_kwargs: object) -> None:
        nonlocal calls
        calls += 1
        raise OSError

    try:
        with (
            patch("socket.socket.connect", deny),
            patch("socket.socket.connect_ex", deny),
            patch("socket.getaddrinfo", deny),
        ):
            body = _load(identity)
            actual, reason = _parse(identity, body)
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        RecursionError,
        ParseError,
        StopIteration,
    ):
        sys.stdout.write('{"status":"invalid_fixture"}\n')
        return 2
    baseline_reason = "valid" if expected else "empty"
    ok = actual == expected and reason == baseline_reason and not calls
    output = {
        "site": identity.site,
        "case": identity.case,
        "baseline_count": len(expected),
        "actual_count": len(actual),
        "baseline_reason": baseline_reason,
        "actual_reason": reason,
        "baseline_revision": identity.parser_revision,
        "parser_revision": PARSER_REVISION,
        "network_operations": calls,
        "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
        "status": "matched" if ok else "mismatch",
    }
    if (
        identity.site == "yts"
        and reason == "review"
        and not calls
        and (proposal := _yts_repair(body))
    ):
        output.update(proposal)
    sys.stdout.write(json.dumps(output) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
