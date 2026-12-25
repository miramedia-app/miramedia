"""Knaben native indexer: JSON mapping and request shape (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx2
import pytest

from miramedia.indexers.sites.base import build_magnet
from miramedia.indexers.sites.knaben import KnabenSite

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "indexer_sites"


def _payload() -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / "knaben.json").read_text())


@pytest.fixture
def site() -> KnabenSite:
    return KnabenSite()


def _client_returning(payload: object) -> MagicMock:
    client = MagicMock()
    response = httpx2.Response(
        200,
        json=payload,
        request=httpx2.Request("POST", "https://api.knaben.org/v1"),
    )
    client.post.return_value = response
    return client


def test_maps_fixture_hits(site: KnabenSite) -> None:
    client = _client_returning(_payload())
    with patch("miramedia.indexers.sites.knaben._get_http_client", return_value=client):
        results = site.search_show("severance s02e01", MagicMock(), 2)

    assert len(results) == 4
    first = results[0]
    assert first.title == "Severance S02E01 1080p WEB H264-SuccessfulCrab"
    assert first.seeders == 206
    assert first.size == 3962107330
    assert first.indexer == "knaben"
    assert first.age > 0
    assert first.download_url == build_magnet(
        "A762217EA6A1D6E64FA297259DC14AB53F75D6C7",
        "Severance S02E01 1080p WEB H264-SuccessfulCrab",
    )


def test_drops_rows_without_valid_hash(site: KnabenSite) -> None:
    payload = _payload()
    payload["hits"][0]["hash"] = None  # proxy-link only row
    payload["hits"][1]["hash"] = "not-a-hash"
    client = _client_returning(payload)
    with patch("miramedia.indexers.sites.knaben._get_http_client", return_value=client):
        results = site.search("severance", "tv")

    assert len(results) == 2


def test_request_body_uses_category_per_search_type(site: KnabenSite) -> None:
    client = _client_returning({"hits": []})
    with patch("miramedia.indexers.sites.knaben._get_http_client", return_value=client):
        site.search_movie("  dune part two  ", MagicMock())
        site.search("severance", "tv")

    movie_call, tv_call = client.post.call_args_list
    assert movie_call.args == ("https://api.knaben.org/v1",)
    body = movie_call.kwargs["json"]
    assert body["query"] == "dune part two"
    assert body["search_field"] == "title"
    assert body["order_by"] == "seeders"
    assert body["order_direction"] == "desc"
    assert body["hide_unsafe"] is True
    assert body["hide_xxx"] is True
    assert body["categories"] == [3000000]
    assert tv_call.kwargs["json"]["categories"] == [2000000, 6000000]


def test_blank_query_skips_request(site: KnabenSite) -> None:
    client = _client_returning({"hits": []})
    with patch("miramedia.indexers.sites.knaben._get_http_client", return_value=client):
        assert site.search("   ", "tv") == []
    client.post.assert_not_called()


def test_malformed_envelope_returns_empty(site: KnabenSite) -> None:
    client = _client_returning({"hits": "nope"})
    with patch("miramedia.indexers.sites.knaben._get_http_client", return_value=client):
        assert site.search("severance", "tv") == []


def test_request_error_returns_empty(site: KnabenSite) -> None:
    client = MagicMock()
    client.post.side_effect = httpx2.ConnectError("boom")
    with patch("miramedia.indexers.sites.knaben._get_http_client", return_value=client):
        assert site.search("severance", "tv") == []


def test_http_error_returns_empty(site: KnabenSite) -> None:
    client = MagicMock()
    client.post.return_value = httpx2.Response(
        503, request=httpx2.Request("POST", "https://api.knaben.org/v1")
    )
    with patch("miramedia.indexers.sites.knaben._get_http_client", return_value=client):
        assert site.search("severance", "tv") == []


@pytest.mark.parametrize(
    ("location", "found"),
    [
        ("https://parked.example/v1", False),
        ("https://api2.knaben.example/v1", True),
    ],
)
def test_redirected_answer_counts_only_from_a_configured_mirror(
    site: KnabenSite, location: str, found: bool
) -> None:
    site.mirror_urls = [site.url, "https://api2.knaben.example"]

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "api.knaben.org":
            return httpx2.Response(307, headers={"location": location})
        if request.url.host == "api2.knaben.example" and not found:
            return httpx2.Response(503)
        return httpx2.Response(200, json=_payload())

    client = httpx2.Client(
        transport=httpx2.MockTransport(handler), follow_redirects=True
    )
    with patch("miramedia.indexers.sites.knaben._get_http_client", return_value=client):
        assert bool(site.search("severance", "tv")) is found
