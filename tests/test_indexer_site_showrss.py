"""Parsing and request tests for the showRSS native site (no network)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from miramedia.indexers.sites.base import build_magnet
from miramedia.indexers.sites.showrss import ShowRssSite, _age_days

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "indexer_sites"


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text()


@pytest.fixture
def site() -> ShowRssSite:
    return ShowRssSite()


class TestShowRssParsing:
    def test_maps_matching_items(self, site: ShowRssSite) -> None:
        xml = _load_fixture("showrss.xml")
        with patch.object(site, "_fetch", return_value=xml):
            results = site.search("Harbor Night Live S52E05", "tv")

        assert [r.title for r in results] == [
            "harbor night live s52e05 720p web h264 sample",
            "Harbor Night Live S52E05 Guest 1080p WEB h264 Sample",
        ]
        first = results[0]
        assert first.download_url == build_magnet(
            "ABCDEF01ABCDEF01ABCDEF01ABCDEF01ABCDEF01", first.title
        )
        dn = parse_qs(urlparse(first.download_url).query)["dn"][0]
        assert unquote(dn) == first.title
        assert first.seeders is None
        assert first.size == 0
        assert first.indexer == "showrss"
        assert first.usenet is False

    def test_season_query_matches_episode_releases(self, site: ShowRssSite) -> None:
        xml = _load_fixture("showrss.xml")
        with patch.object(site, "_fetch", return_value=xml):
            results = site.search("Harbor News S72", "tv")

        assert [r.title for r in results] == ["Harbor News S72E09 720p WEB H264 Sample"]

    def test_every_query_word_must_match(self, site: ShowRssSite) -> None:
        xml = _load_fixture("showrss.xml")
        with patch.object(site, "_fetch", return_value=xml):
            assert site.search("Harbor Night Fever", "tv") == []
            # Prefix match on words: "live" must not match inside "Delivery".
            assert site.search("Post Live", "tv") == []

    def test_matches_display_title_form(self, site: ShowRssSite) -> None:
        xml = _load_fixture("showrss.xml")
        with patch.object(site, "_fetch", return_value=xml):
            results = site.search("Harbor Post 2x01", "tv")

        assert len(results) == 1
        assert results[0].title == "Harbor Post 2023 S02E01 720p HEVC x265 Sample"

    def test_drops_item_with_invalid_hash(self, site: ShowRssSite) -> None:
        xml = _load_fixture("showrss.xml").replace(
            "<tv:info_hash>ABCDEF01ABCDEF01ABCDEF01ABCDEF01ABCDEF01</tv:info_hash>",
            "<tv:info_hash>not-a-hash</tv:info_hash>",
        )
        with patch.object(site, "_fetch", return_value=xml):
            results = site.search("Harbor Night Live", "tv")

        assert [r.title for r in results] == [
            "Harbor Night Live S52E05 Guest 1080p WEB h264 Sample"
        ]

    def test_movie_search_returns_empty_without_request(
        self, site: ShowRssSite
    ) -> None:
        with patch.object(site, "_fetch") as fetch:
            assert site.search_movie("Inception", movie=None) == []  # type: ignore[arg-type]
            assert site.search("Inception", "movies") == []
        fetch.assert_not_called()

    def test_empty_query_skips_request(self, site: ShowRssSite) -> None:
        with patch.object(site, "_fetch") as fetch:
            assert site.search("  ", "tv") == []
        fetch.assert_not_called()

    def test_malformed_xml_returns_empty(self, site: ShowRssSite) -> None:
        with patch.object(site, "_fetch", return_value="<rss><channel><item>"):
            assert site.search("Harbor Night Live", "tv") == []

    def test_fetch_error_returns_empty(self, site: ShowRssSite) -> None:
        with patch.object(site, "_fetch", side_effect=RuntimeError("boom")):
            assert site.search("Harbor Night Live", "tv") == []

    def test_requests_global_feed(self, site: ShowRssSite) -> None:
        with patch.object(
            site, "_fetch", return_value=_load_fixture("showrss.xml")
        ) as fetch:
            site.search_show("Harbor Night Live S52", show=None, season_number=52)  # type: ignore[arg-type]

        fetch.assert_called_once()
        assert fetch.call_args.args == ("https://showrss.info/other/all.rss",)
        assert fetch.call_args.kwargs["params"] is None


class TestShowRssAge:
    def test_age_from_pub_date(self) -> None:
        three_days_ago = datetime.now(UTC) - timedelta(days=3, hours=1)
        assert _age_days(format_datetime(three_days_ago)) == 3

    def test_unknown_age_is_zero(self) -> None:
        assert _age_days(None) == 0
        assert _age_days("not a date") == 0
