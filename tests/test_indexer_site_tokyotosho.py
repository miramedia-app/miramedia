"""Parsing and request tests for the Tokyo Toshokan native site (no network)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from miramedia.indexers.sites.base import build_magnet
from miramedia.indexers.sites.tokyotosho import TokyoToshoSite, _age_days

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "indexer_sites"


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text()


@pytest.fixture
def site() -> TokyoToshoSite:
    return TokyoToshoSite()


class TestTokyoToshoParsing:
    def test_maps_feed_items(self, site: TokyoToshoSite) -> None:
        xml = _load_fixture("tokyotosho.xml")
        with patch.object(site, "_fetch", return_value=xml):
            results = site.search("harbor lanterns", "tv")

        assert len(results) == 4
        first = results[0]
        assert first.title == "Harbor Lanterns S01 [1080p VVC xHE-AAC]"
        assert first.download_url == build_magnet(
            "TEST2222TEST2222TEST2222TEST2222", first.title
        )
        assert first.size == int(5.29 * 1024**3)
        assert first.seeders is None
        assert first.indexer == "tokyotosho"
        assert first.age > 0
        assert results[3].size == int(105.66 * 1024**3)

    def test_drops_item_with_invalid_hash(self, site: TokyoToshoSite) -> None:
        xml = _load_fixture("tokyotosho.xml").replace(
            "btih:TEST2222TEST2222TEST2222TEST2222", "btih:SHORT"
        )
        with patch.object(site, "_fetch", return_value=xml):
            results = site.search("harbor lanterns", "tv")

        assert len(results) == 3
        assert "Harbor Lanterns S01 [1080p VVC xHE-AAC]" not in {
            r.title for r in results
        }

    def test_drops_item_without_magnet(self, site: TokyoToshoSite) -> None:
        xml = _load_fixture("tokyotosho.xml").replace(
            "magnet:?xt=urn:btih:TEST3333TEST3333TEST3333TEST3333",
            "https://video.example/",
        )
        with patch.object(site, "_fetch", return_value=xml):
            assert len(site.search("harbor lanterns", "tv")) == 3

    def test_short_query_skips_request(self, site: TokyoToshoSite) -> None:
        with patch.object(site, "_fetch") as fetch:
            assert site.search("a", "tv") == []
        fetch.assert_not_called()

    def test_malformed_xml_returns_empty(self, site: TokyoToshoSite) -> None:
        with patch.object(site, "_fetch", return_value="<rss><channel><item>"):
            assert site.search("harbor lanterns", "tv") == []

    def test_fetch_error_returns_empty(self, site: TokyoToshoSite) -> None:
        with patch.object(site, "_fetch", side_effect=RuntimeError("boom")):
            assert site.search("harbor lanterns", "tv") == []

    def test_requests_rss_with_video_filter(self, site: TokyoToshoSite) -> None:
        with patch.object(
            site, "_fetch", return_value=_load_fixture("tokyotosho.xml")
        ) as fetch:
            site.search_movie("Harbor Lanterns", movie=None)  # type: ignore[arg-type]

        fetch.assert_called_once()
        assert fetch.call_args.args == ("https://www.tokyotosho.info/rss.php",)
        assert fetch.call_args.kwargs["params"] == {
            "terms": "Harbor Lanterns",
            "filter": "1,7,8,10,11",
        }

    def test_falls_back_to_next_mirror(self, site: TokyoToshoSite) -> None:
        xml = _load_fixture("tokyotosho.xml")
        with patch.object(
            site, "_fetch", side_effect=[RuntimeError("down"), xml]
        ) as fetch:
            results = site.search("harbor lanterns", "tv")

        assert len(results) == 4
        assert fetch.call_args_list[1].args == ("https://www.tokyotosho.se/rss.php",)


class TestTokyoToshoAge:
    def test_age_from_pub_date(self) -> None:
        two_days_ago = datetime.now(UTC) - timedelta(days=2, hours=1)
        assert _age_days(format_datetime(two_days_ago, usegmt=True)) == 2

    def test_unknown_age_is_zero(self) -> None:
        assert _age_days(None) == 0
        assert _age_days("garbage") == 0
