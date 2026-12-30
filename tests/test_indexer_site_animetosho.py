"""Public Torznab with repeated category attributes and a dedicated file host."""

from pathlib import Path
from unittest.mock import patch
from xml.etree.ElementTree import ParseError

import pytest

from miramedia.indexers.sites.animetosho import AnimeToshoSite
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

_FIXTURES = Path(__file__).parent / "fixtures/indexer_sites/animetosho"
_XML = (_FIXTURES / "search.xml").read_text()


def test_search_uses_category_and_attributes_without_an_api_key():
    site = AnimeToshoSite()
    site.url = "https://owner.example"
    site.mirror_urls = []
    with patch.object(site, "_fetch", return_value=_XML) as get:
        hits = site.search("Caminandes", "tv")
    assert get.call_args.args == ("https://owner.example/api/torznab",)
    assert get.call_args.kwargs["params"] == {
        "t": "search",
        "q": "Caminandes",
        "cat": "5070",
        "limit": 50,
    }
    assert [hit.size for hit in hits] == [5000000000, 450000000, 470000000]
    assert [hit.seeders for hit in hits] == [42, None, 0]
    assert all(hit.indexer == "animetosho" and not hit.id_matched for hit in hits)
    assert hits[0].download_url.startswith("magnet:?xt=urn:btih:" + "a" * 40)


def test_tv_lookup_requires_consistent_explicit_identifier():
    show = Show.model_construct(
        name="Caminandes", external_id="12345", metadata_provider="tvdb", imdb_id=None
    )
    with patch.object(AnimeToshoSite, "_fetch", return_value=_XML) as get:
        hits = AnimeToshoSite().search_show("Caminandes S01", show, 1)
        params = get.call_args.kwargs["params"]
        assert params["t"] == "tvsearch"
        assert params["tvdbid"] == "12345"
        assert params["season"] == 1
        assert [hit.id_matched for hit in hits] == [True, False, False]
        show.external_id = "99999"
        assert len(AnimeToshoSite().search_show("Caminandes S01", show, 1)) == 2
        show.external_id = "12345"
        (hit,) = AnimeToshoSite().search_show("Go", show, 1)
        assert hit.id_matched
        assert "q" not in get.call_args.kwargs["params"]


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ("application/x-bittorrent", "application/x-nzb"),
        ("storage.animetosho.net", "storage.animetosho.net.example"),
        ("storage.animetosho.net", "token@storage.animetosho.net"),
        ("S01E01", "2010"),
        ('name="category" value="5070"', 'name="category" value="2020"'),
        (
            'name="infohash" value="' + "a" * 40 + '"',
            'name="infohash" value="not a hash"',
        ),
    ],
)
def test_reject_unsafe_or_cross_category_first_row(original, replacement):
    with patch.object(
        AnimeToshoSite, "_fetch", return_value=_XML.replace(original, replacement, 1)
    ):
        hits = AnimeToshoSite().search("Caminandes", "tv")
    assert [hit.size for hit in hits] == [450000000, 470000000]


def test_caps_empty_and_upstream_errors_are_different():
    site = AnimeToshoSite()
    assert site.validate_probe((_FIXTURES / "caps.xml").read_text()) > 0
    with pytest.raises(ValueError, match="capabilities"):
        site.validate_probe((_FIXTURES / "caps_invalid.xml").read_text())
    with patch.object(site, "_fetch", return_value="<rss><channel/></rss>"):
        assert site.search("Caminandes", "tv") == []
    with patch.object(
        site, "_fetch", return_value=(_FIXTURES / "invalid.xml").read_text()
    ):
        with pytest.raises(ValueError, match="Torznab"):
            site.search("Caminandes", "tv")
    with patch.object(site, "_fetch", return_value="<rss>"):
        with pytest.raises(ParseError):
            site.search("Caminandes", "tv")


def test_movie_request_only_in_a_trial_and_without_tvdb_id():
    site = AnimeToshoSite()
    movie = Movie.model_construct(
        name="Sintel",
        year=2010,
        metadata_provider="tvdb",
        external_id="567",
        imdb_id=None,
    )
    with patch.object(site, "_fetch", return_value=_XML) as get:
        assert site.search_movie("Sintel", movie) == []
        assert get.call_count == 0
        site.supports_movies = True
        assert site.search_movie("Sintel", movie) == []
        params = get.call_args.kwargs["params"]
        assert params == {"t": "movie", "cat": "2020", "limit": 50, "q": "Sintel"}


def test_provider_query_is_never_forwarded_and_movie_year_must_agree():
    site = AnimeToshoSite()
    site.supports_movies = True
    movie = Movie.model_construct(
        name="Namakura Gatana",
        year=1917,
        metadata_provider="local",
        external_id="",
        imdb_id=None,
    )
    data = (
        _XML.replace("Caminandes.S01E01.1080p", "Namakura Gatana")
        .replace("open.torrent", "open.torrent?temporary=value")
        .replace(
            '<t:attr name="tvdbid" value="12345"/>',
            '<t:attr name="year" value="1917"/>',
        )
    )
    with patch.object(site, "_fetch", return_value=data):
        (hit,) = site.search_movie("Namakura Gatana", movie)
        assert hit.download_url.startswith("magnet:?xt=urn:btih:" + "a" * 40)
        assert "temporary" not in hit.download_url
        movie.year = 1996
        assert site.search_movie("Namakura Gatana", movie) == []
