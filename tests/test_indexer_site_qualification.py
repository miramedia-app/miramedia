"""Inject the five native implementations into a DB-free, network-free search."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch
from uuid import uuid4

import httpx2
import pytest

from miramedia.cloudflare.bypass import CloudflareBypass
from miramedia.cloudflare.config import CloudflareConfig
from miramedia.cloudflare.session import CloudflareSession
from miramedia.indexers.backends import native
from miramedia.indexers.contracts import inspect_body
from miramedia.indexers.query_text import normalized_name_variants
from miramedia.indexers.release_identity import group_results, public_btih
from miramedia.indexers.relevance import (
    is_search_query_relevant,
    is_title_relevant,
    is_year_relevant,
)
from miramedia.indexers.schemas import IndexerSiteId, IndexerSiteRead
from miramedia.indexers.sites import get_candidate_sites, get_preloaded_sites
from miramedia.indexers.sites.base import BaseSite
from miramedia.indexers.sites.internetarchive import InternetArchiveSite
from miramedia.indexers.sites.therarbg import TheRarbgSite
from miramedia.movies.schemas import Movie
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository

_FIXTURES = Path(__file__).parent / "fixtures/indexer_sites"
_CASES = json.loads((_FIXTURES / "qualification/cases.json").read_text())
_APPROVED = ("therarbg", "internetarchive")
_CANDIDATES = ("bitsearch", "animetosho", "bangumi")


def _row(site: type[BaseSite], *, enabled: bool = True) -> IndexerSiteRead:
    now = datetime.now(UTC)
    return IndexerSiteRead(
        id=IndexerSiteId(uuid4()),
        name=site.name,
        site_type="native",
        url="https://owner.example",
        available_urls=["https://owner.example"],
        supports_tv=site.supports_tv,
        supports_movies=site.supports_movies,
        categories_movies="",
        categories_tv="",
        enabled=enabled,
        is_preloaded=True,
        cloudflare_protected=False,
        created_at=now,
        updated_at=now,
    )


def _offline_responses(sites, title, hashes, monkeypatch):
    """Provide the same answers, including known hashes, in both runs."""
    replies = {}
    for slug in sites:
        key = "x1337" if slug == "1337x" else slug
        path = next(_FIXTURES.glob(f"{key}.*"), None) or next(
            (_FIXTURES / key).glob("search.*")
        )
        replies[f"{slug}.example"] = path.read_text()
    replies["torrentscsv.example"] = json.dumps(
        {
            "torrents": [
                {
                    "infohash": h,
                    "name": title + " 1080p",
                    "size_bytes": 5000123,
                    "seeders": 2,
                }
                for h in hashes
            ]
        }
    )
    details = {
        "internetarchive.example": "internetarchive/metadata.json",
        "torrentdownloads.example": "torrentdownloads_detail.html",
        "1337x.example": "x1337_detail_dated.html",
    }

    def reply(_transport, request):
        host = request.url.host
        if host not in replies:
            pytest.fail("Unexpected destination")
        body = replies[host]
        if host in details and request.url.path.startswith(("/metadata/", "/torrent/")):
            body = (_FIXTURES / details[host]).read_text()
        return httpx2.Response(200, text=body, request=request)

    def browser_reply(session, method, url, **_kwargs):
        response = reply(session, httpx2.Request(method, url))
        return SimpleNamespace(url=url, status_code=200, text=response.text, headers={})

    def offline(*_args, **_kwargs):
        pytest.fail("Outbound request during qualification")

    for method in (
        "socket.socket.connect",
        "socket.socket.connect_ex",
        "socket.getaddrinfo",
    ):
        monkeypatch.setattr(method, offline)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", reply)
    monkeypatch.setattr(CloudflareSession, "request", browser_reply)
    monkeypatch.setattr(
        native,
        "get_cloudflare_bypass",
        lambda: CloudflareBypass(CloudflareConfig(enabled=False)),
    )


@pytest.mark.parametrize("case", _CASES)
def test_usable_hashes_added_to_the_existing_native_set(case, monkeypatch):
    """Compare the same permitted query with one candidate at a time."""
    sites = get_preloaded_sites() | get_candidate_sites()
    trials = {*_APPROVED, *_CANDIDATES}
    baseline = {name: cls for name, cls in sites.items() if name not in trials}
    tv = case["category"] == "tv"
    query = case["title"]
    if tv:
        query += f" S{case['season']:02}"
        if "episode" in case:
            query += f"E{case['episode']:02}"
    title = query if tv else f"{query} {case['year']}"
    _offline_responses(sites, title, case["baseline"], monkeypatch)

    def eligible(registry):
        rows = []
        for slug, cls in registry.items():
            origin = f"https://{slug}.example"
            rows.append(
                _row(cls).model_copy(update={"url": origin, "available_urls": [origin]})
            )
        with patch.object(native, "get_preloaded_sites", return_value=registry):
            backend = native.NativeIndexer(rows)
        names = normalized_name_variants(case["title"])
        year = case.get("year")
        matches = [
            row
            for row in backend.search(query, is_tv=tv)
            if row.size > 0
            and public_btih(row.download_url)
            and is_search_query_relevant(row, query)
            and is_title_relevant(row.title, names, year)
            and is_year_relevant(row.title, year)
        ]
        return {public_btih(hit.download_url) for hit in group_results(matches)}

    original = eligible(baseline)
    assert original == set(case["baseline"])
    for slug in sorted(trials):
        cls = sites[slug]
        supported = cls.supports_tv if tv else cls.supports_movies
        if supported:
            expected = set(case.get("extra", {}).get(slug, []))
            assert eligible({**baseline, slug: cls}) == original | expected, slug


@pytest.mark.parametrize("slug", [*_APPROVED, *_CANDIDATES])
def test_trial_uses_only_owner_destinations_and_rejects_broad_queries(slug):
    cls = (get_candidate_sites() | get_preloaded_sites())[slug]
    site = cls()
    site.url = "https://owner.example"
    site.mirror_urls = ["https://secondary.example", site.url]
    assert site._mirror_list() == (site.url, "https://secondary.example")
    with patch.object(
        site, "_fetch_over_mirrors", side_effect=AssertionError("unexpected request")
    ):
        for category in ("tv", "movies", "audio"):
            for query in ("", "!!!", "Go", "X S01", "ab 2010", "?" * 500):
                assert site.search(query, category) == []
        assert site.search("Sintel", "audio") == []
        if not site.supports_tv:
            assert site.search("Caminandes", "tv") == []
        if not site.supports_movies:
            assert site.search("Sintel", "movies") == []


@pytest.mark.parametrize("slug", _APPROVED)
def test_registry_movie_search_callback_background_and_existing_hash_block(slug):
    cls = get_preloaded_sites()[slug]
    row = _row(cls)
    backend = native.NativeIndexer([row, _row(cls, enabled=False)])
    (site,) = backend.sites
    assert isinstance(site, cls)
    baseline = next(case for case in _CASES if case["title"] == "Sintel")
    movie = Movie.model_construct(
        name=baseline["title"], year=baseline["year"], imdb_id=baseline["imdb"]
    )
    callbacks = []

    def fetch(url, **_kwargs):
        assert url.startswith("https://owner.example/")
        filename = "metadata.json" if "/metadata/" in url else "search.json"
        return json.loads((_FIXTURES / slug / filename).read_text())

    with (
        patch.object(site, "_fetch_json", side_effect=fetch),
        patch("miramedia.database.SessionLocalBackground", None),
    ):
        manual = backend.search(
            movie.name,
            is_tv=False,
            on_site_result=lambda name, hits: callbacks.append((name, hits)),
        )
        background = asyncio.run(
            backend.search_variants("search_movie", [movie.name], {"movie": movie})
        )
        assert backend.search(movie.name, is_tv=True) == []
    assert callbacks == [(slug, manual)]
    (hit,) = manual
    assert hit.indexer == slug
    assert hit.source_site_id == row.id
    assert [h.download_url for h in background] == [hit.download_url]
    digest = public_btih(hit.download_url)
    assert digest
    assert digest not in baseline["baseline"]
    repo = FakeTorrentRepository()
    repo.blocked_hashes = {digest}
    screening = TorrentService(torrent_repository=cast(TorrentRepository, repo))
    assert asyncio.run(screening.filter_deny_listed(background)) == []


@pytest.mark.parametrize(
    ("slug", "title", "is_tv"),
    [
        ("bitsearch", "Sintel", False),
        ("animetosho", "Caminandes", True),
        ("bangumi", "水の星", True),
    ],
)
def test_unqualified_class_works_only_in_an_injected_registry(slug, title, is_tv):
    cls = get_candidate_sites()[slug]
    row = _row(cls)
    assert not native.NativeIndexer([row]).sites
    with patch.object(native, "get_preloaded_sites", return_value={slug: cls}):
        backend = native.NativeIndexer([row])
    (site,) = backend.sites
    answer = next((_FIXTURES / slug).glob("search.*")).read_text()
    method = "_post_form_json" if slug == "bangumi" else "_fetch"
    data = json.loads(answer) if slug == "bangumi" else answer
    with patch.object(site, method, return_value=data):
        hits = backend.search(title, is_tv=is_tv)
    assert hits
    assert all(hit.indexer == slug for hit in hits)


@pytest.mark.parametrize(
    ("slug", "body"),
    [
        ("therarbg", {"results": [{"renamed_title": "Sintel"}]}),
        ("internetarchive", {"response": {"docs": [{"title": "Sintel"}]}}),
        ("bangumi", {"success": True, "torrents": [{"unrelated": True}]}),
    ],
)
def test_a_renamed_row_shape_is_not_a_good_probe(slug, body):
    assert inspect_body(slug, body).status in {"drift", "review"}


@pytest.mark.parametrize(
    ("adapter", "envelope", "broken", "other"),
    [
        (
            TheRarbgSite,
            lambda rows: {"results": rows},
            {"n": "", "h": "bad", "s": -1, "c": "Movies"},
            {"n": "Unrelated", "h": "a" * 40, "s": 123, "c": "TV"},
        ),
        (
            InternetArchiveSite,
            lambda rows: {"response": {"docs": rows}},
            {"identifier": "../x", "title": "", "btih": "bad"},
            {
                "identifier": "Example_1",
                "title": "Unrelated",
                "btih": "b" * 40,
                "item_size": 123,
                "mediatype": "audio",
            },
        ),
    ],
)
def test_native_probe_counts_structural_rows_before_eligibility(
    adapter, envelope, broken, other
):
    slug = adapter.name
    assert inspect_body(slug, {}).status == "drift"
    assert inspect_body(slug, envelope([])).status == "empty"
    assert adapter.validate_probe(json.dumps(envelope([]))) == 0

    malformed = envelope([broken])
    report = inspect_body(slug, malformed)
    assert (report.status, report.rows, report.accepted) == ("review", 1, 0)
    assert {"title", "size", "hash"} <= set(report.missing)
    with pytest.raises(ValueError, match="response rows"):
        adapter.validate_probe(json.dumps(malformed))

    mixed = json.dumps(envelope([broken, None, other]))
    report = inspect_body(slug, mixed)
    assert (report.status, report.rows, report.accepted) == ("valid", 3, 1)
    assert "Unrelated" not in report.model_dump_json()
    assert adapter.validate_probe(mixed) == 1

    site = adapter()
    site.url = "https://first.example"
    site.mirror_urls = ["https://second.example", "https://third.example"]
    with patch.object(
        site, "_fetch_json", side_effect=[malformed, envelope([other])]
    ) as fetch:
        assert site.search("Sintel", "movies") == []
    assert [call.args[0].split("/")[2] for call in fetch.call_args_list] == [
        "first.example",
        "second.example",
    ]
    assert site._ordered_mirrors()[0] == "https://second.example"


@pytest.mark.parametrize("slug", [*_APPROVED, *_CANDIDATES])
def test_credentials_and_expired_search_budget_never_reach_a_provider(slug):
    from miramedia.indexers import health

    site = (get_preloaded_sites() | get_candidate_sites())[slug]()
    category = "movies" if site.supports_movies else "tv"

    def no_io(_request: httpx2.Request) -> httpx2.Response:
        pytest.fail("Unsafe request reached the transport")

    with (
        httpx2.Client(transport=httpx2.MockTransport(no_io)) as client,
        patch("miramedia.indexers.sites.base._get_http_client", return_value=client),
    ):
        site.url = "https://user:private@owner.example"
        site.mirror_urls = []
        with pytest.raises(
            (ValueError, RuntimeError), match=r"unsafe_redirect|unconfigured origin"
        ):
            site.search("Sintel", category)
        site = (get_preloaded_sites() | get_candidate_sites())[slug]()
        with health.collect(deadline=1.0), pytest.raises(RuntimeError, match="budget"):
            site.search("Sintel", category)


def test_deferred_sources_fail_their_qualification_checks():
    from selectolax.lexbor import LexborHTMLParser

    from miramedia.indexers import health

    page = LexborHTMLParser((_FIXTURES / "torlock/unrelated.html").read_text() * 25)
    titles = [node.text(strip=True) for node in page.css("tr td a")]
    assert len(titles) == 25
    assert not any(is_year_relevant(name, 2010) for name in titles)
    for sample in ("missing.html", "missing_again.html"):
        body = (_FIXTURES / "torrentproject" / sample).read_text()
        assert inspect_body("torrentproject", body).status == "drift"
    denial = json.loads((_FIXTURES / "torrentbyte/challenge.json").read_text())
    assert (
        health.note_response(
            httpx2.Response(denial["status"], headers=denial["headers"])
        )
        == "challenge"
    )
    assert {"torrentproject", "torrentbyte", "torlock"}.isdisjoint(
        get_preloaded_sites()
    )
