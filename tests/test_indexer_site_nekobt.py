"""Parsing and request tests for the nekoBT native indexer site."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from miramedia.indexers.sites.base import build_magnet
from miramedia.indexers.sites.nekobt import NekoBtSite

FIXTURE = Path(__file__).parent / "fixtures" / "indexer_sites" / "nekobt.json"


def _payload() -> Any:
    return json.loads(FIXTURE.read_text())


@pytest.fixture
def site() -> NekoBtSite:
    return NekoBtSite()


def test_maps_fixture_rows(site: NekoBtSite) -> None:
    with patch.object(site, "_fetch_json", return_value=_payload()):
        results = site.search("frieren", "tv")

    assert len(results) == 4
    first = results[0]
    assert first.title.startswith("[Ironclad] Frieren: Beyond Journey's End - S02")
    assert first.seeders == 25
    assert first.size == 6107202578
    assert first.indexer == "nekobt"
    assert first.age > 0
    assert first.download_url == build_magnet(
        "07a748304e430ed0367e293cab7c3f0d8d89175e", first.title
    )


def test_drops_invalid_hash_and_moderated_rows(site: NekoBtSite) -> None:
    payload = _payload()
    rows = payload["data"]["results"]
    rows[0]["infohash"] = "not-a-hash"
    rows[1]["hidden"] = True
    rows[2]["deleted"] = "2026-01-01"
    with patch.object(site, "_fetch_json", return_value=payload):
        results = site.search("frieren", "tv")

    assert [r.title for r in results] == [rows[3]["title"]]


def test_unknown_seeders_and_size(site: NekoBtSite) -> None:
    payload = _payload()
    row = payload["data"]["results"][0]
    row["seeders"] = None
    row["filesize"] = "oops"
    payload["data"]["results"] = [row]
    with patch.object(site, "_fetch_json", return_value=payload):
        (result,) = site.search("frieren", "tv")

    assert result.seeders is None
    assert result.size == 0


@pytest.mark.parametrize(
    "payload",
    [{"error": False, "data": {"results": []}}, {"data": "nope"}, [], "x"],
)
def test_empty_or_malformed_envelope_returns_empty(
    site: NekoBtSite, payload: object
) -> None:
    with patch.object(site, "_fetch_json", return_value=payload):
        assert site.search("frieren", "tv") == []


def test_fetch_error_returns_empty(site: NekoBtSite) -> None:
    with patch.object(site, "_fetch_json", side_effect=RuntimeError("boom")):
        assert site.search("frieren", "tv") == []


def test_blank_query_skips_request(site: NekoBtSite) -> None:
    with patch.object(site, "_fetch_json") as fetch_json:
        assert site.search("   ", "tv") == []
    fetch_json.assert_not_called()


def test_search_uses_expected_params(site: NekoBtSite) -> None:
    with patch.object(site, "_fetch_json", return_value=_payload()) as fetch_json:
        site.search(" Sousou no Frieren S02E05 ", "tv")

    fetch_json.assert_called_once()
    args, kwargs = fetch_json.call_args
    assert args == ("https://nekobt.to/api/v1/torrents/search",)
    assert kwargs["params"] == {"query": "Sousou no Frieren S02E05", "limit": 100}
