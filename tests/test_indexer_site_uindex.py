"""Tests for the Uindex native site."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from miramedia.indexers.sites.uindex import UindexSite, _age_days

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "indexer_sites"


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text()


@pytest.fixture
def site() -> UindexSite:
    return UindexSite()


def test_parses_rows_and_skips_junk_rows(site: UindexSite) -> None:
    with patch.object(site, "_fetch", return_value=_load_fixture("uindex.html")):
        results = site.search("mobland", "tv")

    # 3 real rows; the header, the no-magnet ad row and the bad-hash row drop.
    assert [r.title for r in results] == [
        "MobLand S02E08 We Dont Talk Anymore REPACK 1080p AMZN WEB-DL DDP5 1 Atmos H 264-Kitsune",
        "Saturday Night Live S52E05 Druski 1080p WEB h264-GRACE",
        "VisionQuest S01E07 Immolation 2160p DSNP WEB-DL DDP5 1 Atmos DV HDR H 265-FLUX",
    ]
    first = results[0]
    assert first.seeders == 3134
    assert first.size == int(2.99 * 1024**3)
    assert first.age == 2
    assert first.indexer == "uindex"
    params = parse_qs(urlparse(first.download_url).query)
    assert params["xt"] == ["urn:btih:282b9ae9365f34c1bfd3eb8de08241e532a8c7da"]
    # The site's own "[ UIndex.org ]" display-name suffix is not kept.
    assert unquote(params["dn"][0]) == first.title
    assert results[1].age == 0  # "6.8 hours ago"


def test_empty_page_returns_no_results(site: UindexSite) -> None:
    with patch.object(site, "_fetch", return_value=_load_fixture("uindex_empty.html")):
        assert site.search("zzqxjvkwplmnb", "tv") == []


def test_fetch_error_returns_empty(site: UindexSite) -> None:
    # A Cloudflare challenge with no solver surfaces as a RuntimeError.
    with patch.object(site, "_fetch", side_effect=RuntimeError("challenged")):
        assert site.search("mobland", "tv") == []


def test_search_requests_all_categories(site: UindexSite) -> None:
    with patch.object(site, "_fetch", return_value="<html></html>") as fetch:
        site.search_show("mobland s02", None, 2)  # type: ignore[arg-type]

    assert fetch.call_args.args[0] == "https://uindex.org/search.php"
    assert fetch.call_args.kwargs["params"] == {"search": "mobland s02", "c": 0}


def test_site_is_cloudflare_protected_and_enabled() -> None:
    assert UindexSite.cloudflare_protected is True
    assert UindexSite.default_enabled is True
    assert UindexSite.test_path.startswith("/search.php?")


@pytest.mark.parametrize(
    ("label", "days"),
    [
        ("6.8 hours ago", 0),
        ("1 day ago", 1),
        ("2.3 days ago", 2),
        ("1.3 weeks ago", 9),
        ("1.1 months ago", 33),
        ("", 0),
    ],
)
def test_age_labels(label: str, days: int) -> None:
    assert _age_days(label) == days
