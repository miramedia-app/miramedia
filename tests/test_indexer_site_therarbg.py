"""TheRARBG JSON search, category and identity boundaries."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from miramedia.indexers.sites.therarbg import TheRarbgSite
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

_FIXTURES = Path(__file__).parent / "fixtures/indexer_sites/therarbg"
_PAYLOAD = json.loads((_FIXTURES / "search.json").read_text())


def test_search_uses_one_owner_origin_and_one_encoded_segment():
    site = TheRarbgSite()
    site.url = "https://owner.example"
    site.mirror_urls = []
    with patch.object(site, "_fetch_json", return_value=_PAYLOAD) as fetch:
        (result,) = site.search("Sintel", "movies")
        assert fetch.call_args.args[0] == site.url + site.test_path
        assert result.size == 76543210
        assert result.age is not None
        assert result.seeders is None
        assert result.indexer == site.name
        assert not result.id_matched
        site.search("Sintel:/a?category:TV#b%2F", "movies")
        assert fetch.call_args.args[0] == (
            "https://owner.example/get-posts/order:-a:category:Movies:"
            "keywords:Sintel%20a%20category%20TV%20b%202F:paginate_by:50:format:json/"
        )


def test_movie_remake_conflict_and_malformed_neighbor():
    site = TheRarbgSite()
    movie = Movie(
        name="Night of the Living Dead",
        year=1968,
        overview="",
        external_id="1",
        metadata_provider="tmdb",
        imdb_id="tt0063350",
    )
    original, remake, unrelated = _PAYLOAD["results"]
    good = [dict(original, h=f"{n:040x}") for n in range(1, 7)]
    rows = [
        remake,
        unrelated,
        None,
        dict(original, i="tt0100258"),
        dict(original, c="Apps"),
        dict(original, s=-2),
        dict(original, s=2**63),
        dict(original, h="broken"),
        *good,
    ]
    with patch.object(site, "_fetch_json", return_value={"results": rows}):
        hits = site.search_movie(movie.name, movie)
    assert len(hits) == 6
    assert all(not hit.id_matched and hit.seeders == 12 for hit in hits)
    assert all(hit.size == 5_000_000_000 for hit in hits)
    with patch.object(
        site,
        "_fetch_json",
        return_value={"results": [dict(original, i=None), dict(remake, i=None)]},
    ):
        (hit,) = site.search_movie(movie.name, movie)
    assert "1968" in hit.title


def test_misses_are_not_replaced_by_first_ranked_result():
    with patch.object(
        TheRarbgSite,
        "_fetch_json",
        return_value={"results": _PAYLOAD["results"][:1] * 50},
    ):
        assert TheRarbgSite().search("Big Buck Bunny", "movies") == []


@pytest.mark.parametrize(
    "fields",
    [
        {"n": " "},
        {"n": "Sintel\0"},
        {"n": "Sintel\ud800"},
        {"h": "0" * 40},
        {"s": False},
        {"s": 2**63},
        {"c": []},
        {"c": " "},
    ],
)
def test_malformed_page_cannot_be_promoted(fields):
    page = {"results": [dict(_PAYLOAD["results"][-1], **fields)]}
    with (
        patch.object(TheRarbgSite, "_fetch_json", return_value=page),
        pytest.raises(ValueError, match="response rows"),
    ):
        TheRarbgSite().search("Sintel", "movies")


def test_tv_trial_excludes_wrong_season():
    site = TheRarbgSite()
    site.supports_tv = True
    show = Show.model_construct(name="Caminandes", imdb_id=None)
    rows = [
        dict(_PAYLOAD["results"][0], c="TV", n=f"Caminandes.S0{n}E02.720p", i=None)
        for n in (1, 2)
    ]
    with patch.object(site, "_fetch_json", return_value={"results": rows}):
        (result,) = site.search_show("Caminandes S01", show, 1)
    assert result.season == [1]


def test_invalid_envelope_rolls_to_next_mirror_and_empty_stops():
    site = TheRarbgSite()
    site.url = "https://owner.example"
    site.mirror_urls = ["https://backup.example", "https://unused.example"]
    invalid = json.loads((_FIXTURES / "invalid.json").read_text())
    with patch.object(
        site, "_fetch_json", side_effect=[invalid, {"results": []}]
    ) as fetch:
        assert site.search("Sintel", "movies") == []
    assert [c.args[0] for c in fetch.call_args_list] == [
        site.url + site.test_path,
        site.mirror_urls[0] + site.test_path,
    ]
    with pytest.raises(ValueError, match="response"):
        site.validate_probe(json.dumps(invalid))
