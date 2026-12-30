"""Replay the optional remote Torznab path. No real crawler or torrent clients."""

from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

import httpx2
import pytest

from miramedia.config import MiraMediaConfig
from miramedia.feeds.poller import FeedPoller
from miramedia.indexers.backends.native import NativeIndexer
from miramedia.indexers.schemas import IndexerSiteId, IndexerSiteRead
from miramedia.indexers.scoring import evaluate_indexer_query_results
from miramedia.logging import UrlRedactionFilter
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

_URL = "https://owner.example/indexes/private/torznab"
_HASH = "ab" * 20
_XML = f"""<rss xmlns:t="http://torznab.com/schemas/2015/feed">
  <channel><title>bitmagnet</title>
    <item><title>Sintel.2010.1080p</title><size>5000000000</size>
      <enclosure url="magnet:?xt=urn:btih:{_HASH}"
        type="application/x-bittorrent;x-scheme-handler/magnet"/>
      <t:attr name="seeders" value="12"/>
      <t:attr name="infohash" value="{_HASH}"/>
    </item>
  </channel>
</rss>"""


def _row(*, enabled: bool = True) -> IndexerSiteRead:
    now = datetime.now(UTC)
    return IndexerSiteRead(
        id=IndexerSiteId(uuid4()),
        name="Owner discovery",
        site_type="torznab",
        url=_URL,
        available_urls=[_URL, "https://other.example/torznab"],
        enabled=enabled,
        api_key="example-key",
        supports_movies=True,
        supports_tv=True,
        categories_movies="2040",
        categories_tv="5040",
        cloudflare_protected=False,
        is_preloaded=False,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.parametrize(
    ("mode", "category"), [("search", "2040"), ("movie", "2040"), ("tvsearch", "5040")]
)
def test_custom_path_parameters_and_client_selection(mode, category):
    site = _row()
    requests = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        body = (
            _XML.replace("Sintel.2010", "Caminandes.S02E02")
            if mode == "tvsearch"
            else _XML
        )
        return httpx2.Response(200, text=body)

    backend = NativeIndexer([site])
    with (
        httpx2.Client(transport=httpx2.MockTransport(respond)) as client,
        patch("miramedia.indexers.sites.base._get_http_client", return_value=client),
    ):
        if mode == "search":
            (hit,) = backend.search("Sintel", is_tv=False)
        elif mode == "movie":
            movie = Movie.model_construct(
                name="Sintel",
                year=2010,
                imdb_id="tt1727587",
                external_id="45745",
                metadata_provider="tmdb",
            )
            (hit,) = backend.search_movie("Sintel", movie)
        else:
            show = Show.model_construct(
                name="Caminandes",
                imdb_id=None,
                metadata_provider="manual",
                external_id="",
            )
            (hit,) = backend.search_season("Caminandes", show, 2)
    (req,) = requests
    assert str(req.url).partition("?")[0] == _URL
    params = dict(req.url.params)
    assert params["t"] == mode
    assert params["cat"] == category
    assert params["apikey"] == site.api_key
    if mode == "movie":
        assert params["imdbid"] == "tt1727587"
        assert params["tmdbid"] == "45745"
    if mode == "tvsearch":
        assert params["season"] == "2"
        assert hit.season == [2]
        assert not {"tvdbid", "imdbid", "tmdbid"}.intersection(params)
    assert hit.source_site_id == site.id
    assert hit.indexer == site.name
    assert not hit.id_matched
    assert not hit.usenet
    assert hit.seeders is None
    assert "estimated-seeders:12" in hit.flags


def test_api_key_cannot_leave_the_configured_origin(caplog):
    requests = []

    def redirect(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(
            302, headers={"Location": "https://foreign.example/torznab"}
        )

    with (
        caplog.filtering(UrlRedactionFilter()),
        httpx2.Client(transport=httpx2.MockTransport(redirect)) as client,
        patch("miramedia.indexers.sites.base._get_http_client", return_value=client),
    ):
        assert NativeIndexer([_row()]).search("Sintel", is_tv=False) == []
    (req,) = requests
    assert req.url.host == "owner.example"
    assert "example-key" not in caplog.text


def test_estimate_does_not_satisfy_verified_seeder_minimum():
    backend = NativeIndexer([_row()])
    with patch.object(backend.sites[0], "_fetch", return_value=_XML):
        (hit,) = backend.search("Sintel", is_tv=False)
    movie = Movie.model_construct(name="Sintel", year=2010)
    with patch.object(MiraMediaConfig().indexers, "minimum_seeders", 1):
        assert evaluate_indexer_query_results([hit], movie, is_tv=False) == []


def test_latest_uses_the_configured_path_and_only_supported_categories():
    row = _row()
    site = row.model_copy(update={"supports_tv": False})
    with patch(
        "miramedia.feeds.poller._fetch", return_value=(200, _XML.encode())
    ) as get:
        page = FeedPoller().poll_torznab_site(site)
    assert get.call_args.args[0] == row.url
    params = get.call_args.kwargs["params"]
    assert params["t"] == "search"
    assert params["cat"] == "2040"
    assert "q" not in params
    (entry,) = page.envelopes
    assert entry.info_hash == _HASH
    assert entry.result.seeders is None
    assert "estimated-seeders:12" in entry.result.flags
    assert not entry.result.usenet


def test_disabled_discovery_has_no_search_or_poll():
    row = _row(enabled=False)
    with patch(
        "miramedia.feeds.poller._fetch", side_effect=AssertionError("Unexpected poll")
    ):
        assert not NativeIndexer([row]).search("Sintel", is_tv=False)
        assert not FeedPoller().poll_torznab_site(row).envelopes
