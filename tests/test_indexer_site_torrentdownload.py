"""Tests for the TorrentDownload (torrentdownload.info) native site."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from miramedia.indexers.sites.torrentdownload import TorrentDownloadSite, _age_days

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "indexer_sites"


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text()


@pytest.fixture
def site() -> TorrentDownloadSite:
    return TorrentDownloadSite()


def test_parses_result_rows_and_skips_fast_link_rows(
    site: TorrentDownloadSite,
) -> None:
    with patch.object(
        site, "_fetch", return_value=_load_fixture("torrentdownload.html")
    ):
        results = site.search("severance", "tv")

    # 5 real rows; the 3 "Fast Links" ad rows (td.php / limetorrents links,
    # "KB/Sec" in the seed cell) and the header row are dropped.
    assert len(results) == 5
    first = results[0]
    assert first.title == "Severance S02E10 1080p WEB H264 SuccessfulCrab"
    assert first.seeders == 9455
    assert first.size == int(5.69 * 1024**3)
    assert first.age == 365
    assert first.indexer == "torrentdownload"
    params = parse_qs(urlparse(first.download_url).query)
    assert params["xt"] == ["urn:btih:F66008699DBEE820082B4DE1CE59C560D9D6DD85"]
    assert unquote(params["dn"][0]) == first.title
    assert results[2].title == "Severance S02E04 1080p WEB H264 SuccessfulCrab[TGx]"


def test_empty_page_returns_no_results(site: TorrentDownloadSite) -> None:
    with patch.object(
        site, "_fetch", return_value=_load_fixture("torrentdownload_empty.html")
    ):
        assert site.search("zzqxjvkwplmnb", "tv") == []


def test_fetch_error_returns_empty(site: TorrentDownloadSite) -> None:
    with patch.object(site, "_fetch", side_effect=RuntimeError("boom")):
        assert site.search("severance", "tv") == []


def test_search_requests_peer_sorted_search_path(site: TorrentDownloadSite) -> None:
    with patch.object(site, "_fetch", return_value="<html></html>") as fetch:
        site.search_movie("the matrix 1999", None)  # type: ignore[arg-type]

    url = fetch.call_args.args[0]
    assert url == "https://www.torrentdownload.info/search"
    assert fetch.call_args.kwargs["params"] == {"q": "the matrix 1999"}


def test_site_flags() -> None:
    assert TorrentDownloadSite.cloudflare_protected is False
    assert TorrentDownloadSite.default_enabled is True
    assert TorrentDownloadSite.supports_tv is True
    assert TorrentDownloadSite.supports_movies is True


@pytest.mark.parametrize(
    ("label", "days"),
    [
        ("5 hours ago", 0),
        ("Yesterday", 1),
        ("22 days ago", 22),
        ("Last Month", 30),
        ("3 months ago", 90),
        ("1 Year+", 365),
        ("", 0),
        ("unknown", 0),
    ],
)
def test_age_labels(label: str, days: int) -> None:
    assert _age_days(label) == days
