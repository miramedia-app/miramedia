"""BitSearch scopes both copies of a magnet to a single release card."""

from pathlib import Path
from unittest.mock import patch

import pytest

from miramedia.indexers.sites.bitsearch import BitSearchSite
from miramedia.movies.schemas import Movie

_FIXTURES = Path(__file__).parent / "fixtures/indexer_sites/bitsearch"
_SAMPLE = (_FIXTURES / "search.html").read_text()


def test_twenty_distinct_hashes_thirteen_relevant_results_one_search():
    card = _SAMPLE.partition('class="torrent-results">')[2].rpartition("</div></main>")[
        0
    ]
    cards = [
        card.replace("a" * 40, f"{n:040x}").replace(
            "2010", "2010" if n <= 13 else "1993"
        )
        for n in range(1, 21)
    ]
    page = _SAMPLE.replace(card, "".join(cards))
    assert page.count("magnet:?") == 40
    site = BitSearchSite()
    site.url = "https://owner.example"
    site.mirror_urls = []
    movie = Movie.model_construct(name="Sintel", year=2010)
    assert site.validate_probe(page) == 20
    with patch.object(site, "_fetch", return_value=page) as get:
        hits = site.search_movie("Sintel", movie)
    assert len({hit.download_url for hit in hits}) == 13
    assert all(hit.indexer == site.name and not hit.id_matched for hit in hits)
    assert all(hit.age and hit.seeders == 8 and hit.size == 1342177280 for hit in hits)
    assert all("UNTRUSTED" not in hit.download_url for hit in hits)
    assert get.call_count == 1
    assert get.call_args.args == ("https://owner.example/search",)
    assert get.call_args.kwargs["params"] == {"q": "Sintel"}


def test_unrelated_ad_is_ignored_and_conflicting_card_is_rejected():
    ad = f'<a href="magnet:?xt=urn:btih:{"b" * 40}">Ad</a>'
    site = BitSearchSite()
    with patch.object(site, "_fetch", return_value=ad + _SAMPLE):
        (hit,) = site.search("Sintel", "movies")
        assert "a" * 40 in hit.download_url
    with patch.object(
        site, "_fetch", return_value=_SAMPLE.replace("</h3>", "</h3>" + ad)
    ):
        assert site.search("Sintel", "movies") == []


def test_empty_marker_is_valid_but_missing_container_is_drift():
    assert BitSearchSite.validate_probe((_FIXTURES / "empty.html").read_text()) == 0
    for text in [
        (_FIXTURES / "invalid.html").read_text(),
        '<div class="torrent-results"></div>',
    ]:
        with pytest.raises(ValueError, match="BitSearch"):
            BitSearchSite.validate_probe(text)
