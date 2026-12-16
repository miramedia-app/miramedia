"""Parsing, query and request tests for the SubsPlease native indexer site."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest

from miramedia.indexers.sites.subsplease import SubsPleaseSite, subsplease_query

FIXTURE = Path(__file__).parent / "fixtures" / "indexer_sites" / "subsplease.json"


def _payload() -> Any:
    return json.loads(FIXTURE.read_text())


@pytest.fixture
def site() -> SubsPleaseSite:
    return SubsPleaseSite()


def test_maps_one_result_per_resolution(site: SubsPleaseSite) -> None:
    with patch.object(site, "_fetch_json", return_value=_payload()):
        results = site.search("Sousou no Frieren", "tv")

    assert len(results) == 6
    episode = next(r for r in results if "S2 - 05 (1080p)" in r.title)
    assert episode.title == "[SubsPlease] Sousou no Frieren S2 - 05 (1080p) [6AAEC79A]"
    assert episode.seeders is None
    assert episode.size > 0
    assert episode.age > 0
    assert episode.indexer == "subsplease"
    magnet = parse_qs(urlparse(episode.download_url).query)
    assert magnet["dn"] == [episode.title]
    assert magnet["xt"][0].startswith("urn:btih:")


def test_falls_back_to_composed_title_without_dn(site: SubsPleaseSite) -> None:
    payload = {
        "Show - 03": {
            "show": "Show",
            "episode": "03",
            "release_date": "Fri, 13 Feb 2026 15:02:16 +0000",
            "downloads": [
                {
                    "res": "720",
                    "magnet": "magnet:?xt=urn:btih:"
                    "aabbccddeeff00112233445566778899aabbccdd",
                }
            ],
        }
    }
    with patch.object(site, "_fetch_json", return_value=payload):
        (result,) = site.search("Show", "tv")

    assert result.title == "[SubsPlease] Show - 03 (720p)"
    assert result.size == 0


def test_drops_invalid_hash(site: SubsPleaseSite) -> None:
    payload = _payload()
    entry = next(iter(payload.values()))
    entry["downloads"][0]["magnet"] = "magnet:?xt=urn:btih:short&dn=x"
    entry["downloads"][1]["magnet"] = "not a magnet"
    with patch.object(site, "_fetch_json", return_value=payload):
        results = site.search("Sousou no Frieren", "tv")

    assert len(results) == 4


def test_movie_search_keeps_movie_entries_only(site: SubsPleaseSite) -> None:
    with patch.object(site, "_fetch_json", return_value=_payload()):
        results = site.search_movie("Your Letter 2026", MagicMock())

    assert len(results) == 2
    assert all("Your Letter" in r.title for r in results)


@pytest.mark.parametrize("payload", [[], {}, "x", {"k": "not an entry"}])
def test_empty_or_malformed_payload_returns_empty(
    site: SubsPleaseSite, payload: object
) -> None:
    with patch.object(site, "_fetch_json", return_value=payload):
        assert site.search("Sousou no Frieren", "tv") == []


def test_fetch_error_returns_empty(site: SubsPleaseSite) -> None:
    with patch.object(site, "_fetch_json", side_effect=RuntimeError("boom")):
        assert site.search("Sousou no Frieren", "tv") == []


def test_search_uses_expected_params(site: SubsPleaseSite) -> None:
    with patch.object(site, "_fetch_json", return_value=[]) as fetch_json:
        site.search_show("Sousou no Frieren S02E05", MagicMock(), 2)

    fetch_json.assert_called_once()
    args, kwargs = fetch_json.call_args
    assert args == ("https://subsplease.org/api/",)
    assert kwargs["params"] == {
        "f": "search",
        "tz": "UTC",
        "s": "Sousou no Frieren S2 05",
    }


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Sousou no Frieren S02E05", "Sousou no Frieren S2 05"),
        ("Sousou no Frieren S01E05", "Sousou no Frieren 05"),
        ("Sousou no Frieren S02", "Sousou no Frieren S2"),
        ("Sousou no Frieren S01", "Sousou no Frieren"),
        ("[SubsPlease] Frieren 1080p", "Frieren"),
        ("Your Letter 2026", "Your Letter"),
        ("One Piece S01E1100", "One Piece 1100"),
    ],
)
def test_query_rewrite(query: str, expected: str) -> None:
    assert subsplease_query(query) == expected


def test_blank_query_skips_request(site: SubsPleaseSite) -> None:
    with patch.object(site, "_fetch_json") as fetch_json:
        assert site.search("[SubsPlease] 1080p", "tv") == []
    fetch_json.assert_not_called()
