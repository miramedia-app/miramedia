"""Torrents-CSV native indexer: JSON mapping and request shape (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from miramedia.indexers.sites.base import build_magnet
from miramedia.indexers.sites.torrentscsv import TorrentsCsvSite

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "indexer_sites"


def _payload() -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / "torrentscsv.json").read_text())


@pytest.fixture
def site() -> TorrentsCsvSite:
    return TorrentsCsvSite()


def test_maps_fixture_rows(site: TorrentsCsvSite) -> None:
    with patch.object(site, "_fetch_json", return_value=_payload()):
        results = site.search("severance", "tv")

    assert len(results) == 4
    first = results[0]
    assert first.title == "Severance - Season 1 - Mp4 x264 AC3 1080p"
    assert first.seeders == 775
    assert first.size == 10575330041
    assert first.indexer == "torrentscsv"
    assert first.age > 0
    assert first.download_url == build_magnet(
        "34ff1fae9661d72152fb1fc31e27c15297072654",
        "Severance - Season 1 - Mp4 x264 AC3 1080p",
    )


def test_drops_rows_without_valid_hash(site: TorrentsCsvSite) -> None:
    payload = _payload()
    payload["torrents"][0]["infohash"] = "short"
    payload["torrents"][1]["infohash"] = None
    with patch.object(site, "_fetch_json", return_value=payload):
        results = site.search_movie("severance", MagicMock())

    assert len(results) == 2


def test_request_params(site: TorrentsCsvSite) -> None:
    with patch.object(
        site, "_fetch_json", return_value={"torrents": [], "next": None}
    ) as fetch_json:
        assert site.search_show(" severance s01 ", MagicMock(), 1) == []

    fetch_json.assert_called_once()
    assert fetch_json.call_args.args == ("https://torrents-csv.com/service/search",)
    assert fetch_json.call_args.kwargs["params"] == {"q": "severance s01", "size": 100}


def test_blank_query_skips_request(site: TorrentsCsvSite) -> None:
    with patch.object(site, "_fetch_json") as fetch_json:
        assert site.search("  ", "tv") == []
    fetch_json.assert_not_called()


def test_malformed_envelope_returns_empty(site: TorrentsCsvSite) -> None:
    with patch.object(site, "_fetch_json", return_value=["not", "a", "dict"]):
        assert site.search("severance", "tv") == []


def test_request_error_returns_empty(site: TorrentsCsvSite) -> None:
    with patch.object(site, "_fetch_json", side_effect=RuntimeError("boom")):
        assert site.search("severance", "tv") == []
