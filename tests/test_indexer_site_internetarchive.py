"""Open-film search and item verification. Fixtures contain no media URLs."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from miramedia.indexers.sites.internetarchive import InternetArchiveSite
from miramedia.movies.schemas import Movie

_FIXTURES = Path(__file__).parent / "fixtures/indexer_sites/internetarchive"
_SEARCH = json.loads((_FIXTURES / "search.json").read_text())
_DOC = _SEARCH["response"]["docs"][0]
_DETAIL = json.loads((_FIXTURES / "metadata.json").read_text())


def test_confirm_open_film_without_reporting_downloads_as_seeders():
    site = InternetArchiveSite()
    site.url = "https://owner.example"
    site.mirror_urls = []
    with patch.object(site, "_fetch_json", side_effect=[_SEARCH, _DETAIL]) as fetch:
        (hit,) = site.search_movie(
            "Sintel", Movie.model_construct(name="Sintel", year=2010)
        )
    search, detail = fetch.call_args_list
    assert search.args[0] == site.url + "/advancedsearch.php"
    assert detail.args[0] == site.url + "/metadata/Sintel_Demo"
    assert detail.kwargs["deadline"] == search.kwargs["deadline"]
    assert hit.seeders is None
    assert hit.size == 5_000_000_000
    assert hit.age
    assert hit.indexer == site.name
    assert "d" * 40 in hit.download_url
    assert not hit.id_matched


def test_title_is_a_literal_and_cannot_alter_filters():
    site = InternetArchiveSite()
    with patch.object(
        site, "_fetch_json", return_value={"response": {"docs": []}}
    ) as fetch:
        assert site.search('水の星" OR (format:*)?', "movies") == []
    params = fetch.call_args.kwargs["params"]
    assert (
        params["q"]
        == r'mediatype:movies AND format:"Archive BitTorrent" AND title:"水の星\" OR \(format\:\*\)\?"'
    )
    assert params["rows"] <= 20
    assert params["output"] == "json"


@pytest.mark.parametrize(
    "fields",
    [
        {"identifier": "../item"},
        {"identifier": "%2e%2e%2fadmin"},
        {"identifier": "user:pass@foreign"},
        {"title": "  "},
        {"btih": None},
        {"btih": int("1" * 40)},
        {"item_size": -1},
        {"item_size": 2**63},
    ],
)
def test_malformed_page_cannot_be_promoted_or_trigger_details(fields):
    search = {"response": {"docs": [dict(_DOC, **fields)]}}
    with (
        patch.object(InternetArchiveSite, "_fetch_json", return_value=search) as fetch,
        pytest.raises(ValueError, match="response rows"),
    ):
        InternetArchiveSite().search("Sintel", "movies")
    assert fetch.call_count == 1


@pytest.mark.parametrize(
    "fields",
    [
        {"access-restricted-item": "true"},
        {"mediatype": "audio"},
        {"title": "Sintel soundtrack"},
        {"year": 1999},
        {"collection": ["unknown"]},
        {"licenseurl": ""},
        {"licenseurl": "https://creativecommons.org.foreign.example/licenses/by/3.0/"},
    ],
)
def test_untrusted_search_rows_never_trigger_details(fields):
    search = {"response": {"docs": [dict(_DOC, **fields)]}}
    with patch.object(InternetArchiveSite, "_fetch_json", return_value=search) as fetch:
        assert (
            InternetArchiveSite().search_movie(
                "Sintel", Movie.model_construct(year=2010)
            )
            == []
        )
    assert fetch.call_count == 1


def test_absent_or_ambiguous_descriptors_and_nonvideo_rejected():
    torrent, video, _, cover = _DETAIL["files"]
    for files in (
        [torrent, cover],
        [video],
        [video, torrent, torrent],
        [video, dict(torrent, btih="b" * 40)],
        [video, dict(torrent, size="-2")],
    ):
        with patch.object(
            InternetArchiveSite,
            "_fetch_json",
            side_effect=[_SEARCH, dict(_DETAIL, files=files)],
        ):
            assert InternetArchiveSite().search("Sintel", "movies") == []
    invalid = json.loads((_FIXTURES / "metadata_invalid.json").read_text())
    with patch.object(
        InternetArchiveSite, "_fetch_json", side_effect=[_SEARCH, invalid]
    ):
        assert InternetArchiveSite().search("Sintel", "movies") == []
    with pytest.raises(ValueError, match="response"):
        InternetArchiveSite.validate_probe((_FIXTURES / "invalid.json").read_text())


def test_numeric_descriptor_hash_cannot_confirm_a_text_hash():
    doc = dict(_DOC, btih="1" * 40)
    detail = json.loads((_FIXTURES / "metadata.json").read_text())
    detail["files"][0]["btih"] = int(doc["btih"])
    with patch.object(
        InternetArchiveSite,
        "_fetch_json",
        side_effect=[{"response": {"docs": [doc]}}, detail],
    ):
        assert InternetArchiveSite().search("Sintel", "movies") == []


def test_only_three_unique_finalists_get_a_metadata_request():
    docs = [dict(_DOC, identifier=f"Item_{i}", btih=f"{i:040x}") for i in range(1, 11)]
    with patch.object(
        InternetArchiveSite,
        "_fetch_json",
        side_effect=[{"response": {"docs": docs}}, *([_DETAIL] * 3)],
    ) as fetch:
        assert InternetArchiveSite().search("Sintel", "movies") == []
    assert fetch.call_count == 4


@pytest.mark.parametrize(
    "change",
    ["other_year", "extra_descriptor", "private_torrent", "wrong_size", "wrong_format"],
)
def test_metadata_rechecks_public_release_identity_and_content(change):
    detail = json.loads((_FIXTURES / "metadata.json").read_text())
    if change == "other_year":
        detail["metadata"]["date"] = "1992-04-01"
    elif change == "extra_descriptor":
        detail["files"].append({"name": "another.torrent", "format": "Other"})
    elif change == "private_torrent":
        detail["files"][0]["private"] = True
    elif change == "wrong_format":
        detail["files"] = detail["files"][:2]
        detail["files"][1]["format"] = "Text"
    else:
        detail["item_size"] = 75
    with patch.object(
        InternetArchiveSite, "_fetch_json", side_effect=[_SEARCH, detail]
    ):
        assert InternetArchiveSite().search("Sintel", "movies") == []


def test_rate_limit_on_a_detail_stops_pending_reads_and_records_retry_after():
    import httpx2

    from miramedia.indexers import health

    docs = [dict(_DOC, identifier=f"Item_{n}", btih=f"{n:040x}") for n in range(1, 4)]
    paths = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        paths.append(request.url.path)
        if request.url.path == "/advancedsearch.php":
            return httpx2.Response(200, json={"response": {"docs": docs}})
        return httpx2.Response(429, headers={"Retry-After": "180"})

    with (
        health.collect() as attempt,
        httpx2.Client(transport=httpx2.MockTransport(respond)) as client,
        patch("miramedia.indexers.sites.base._get_http_client", return_value=client),
    ):
        with pytest.raises(ValueError, match="rate_limit"):
            InternetArchiveSite().search("Sintel", "movies")
    assert paths == ["/advancedsearch.php", "/metadata/Item_1"]
    assert attempt.reason == "rate_limit"
    assert attempt.retry_after == 180
