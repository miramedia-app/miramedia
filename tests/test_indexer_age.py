"""Release age in days, and its effect on the result order and score."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from miramedia.config import MiraMediaConfig
from miramedia.indexers.age import (
    age_from_iso,
    age_from_label,
    age_from_rfc822,
    age_from_unix,
)
from miramedia.indexers.backends.torznab_mixin import TorznabMixin
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.scoring import evaluate_indexer_query_results
from miramedia.movies.schemas import Movie

_ITEM = """\
<rss xmlns:torznab="http://torznab.com/schemas/2015/feed"
     xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/">
  <channel><item>
    <title>Some Movie 2024 1080p x264</title><size>1000</size>
    {pub_date}
    <enclosure url="http://example.com/file" type="{mime}" length="1000"/>
    {attrs}
  </item></channel>
</rss>
"""
_TORRENT = "application/x-bittorrent"
_NZB = "application/x-nzb"


def _parse(*, mime: str, attrs: str = "", pub_date: str = "") -> IndexerQueryResult:
    xml = _ITEM.format(mime=mime, attrs=attrs, pub_date=pub_date)
    [result] = TorznabMixin().process_search_result(xml)
    return result


@pytest.mark.parametrize(
    ("label", "days"),
    [
        ("just now", 0),
        ("5 hours ago", 0),
        ("6.8 hours ago", 0),
        ("an hour ago", 0),
        ("Yesterday", 1),
        ("a day ago", 1),
        ("2.3 days ago", 2),
        ("1.3 weeks ago", 9),
        ("Last Month", 30),
        ("1.1 months ago", 33),
        ("1 Year+", 365),
        ("", None),
        ("unknown", None),
    ],
)
def test_age_from_label(label: str, days: int | None) -> None:
    assert age_from_label(label) == days


def test_age_from_dates() -> None:
    published = datetime.now(UTC) - timedelta(days=3, hours=1)
    assert age_from_rfc822(format_datetime(published)) == 3
    assert age_from_iso(published.isoformat()) == 3
    assert age_from_unix(published.timestamp()) == 3
    assert age_from_unix(str(int(published.timestamp()))) == 3
    assert age_from_unix((datetime.now(UTC) + timedelta(hours=2)).timestamp()) == 0


@pytest.mark.parametrize("value", [None, "", "garbage", 0, -5, True, 1e30])
def test_missing_or_bad_dates_are_unknown(value: object) -> None:
    assert age_from_rfc822(value) is None
    assert age_from_iso(value) is None
    assert age_from_unix(value) is None


@pytest.mark.parametrize("prefix", ["torznab", "newznab"])
def test_usenet_age_is_in_days_for_both_namespaces(prefix: str) -> None:
    posted = format_datetime(datetime.now(UTC) - timedelta(days=5, hours=1))
    result = _parse(
        mime=_NZB, attrs=f'<{prefix}:attr name="usenetdate" value="{posted}"/>'
    )
    assert result.usenet is True
    assert result.age == 5


def test_torrent_age_comes_from_the_publication_date() -> None:
    published = format_datetime(datetime.now(UTC) - timedelta(days=9, hours=1))
    assert _parse(mime=_TORRENT, pub_date=f"<pubDate>{published}</pubDate>").age == 9
    assert _parse(mime=_TORRENT).age is None


def test_decimal_volume_factors_keep_the_item() -> None:
    result = _parse(
        mime=_TORRENT,
        attrs='<torznab:attr name="uploadvolumefactor" value="2.0"/>'
        '<torznab:attr name="downloadvolumefactor" value="0.5"/>',
    )
    assert result.flags == ["halfleech", "doubleupload"]
    neutral = _parse(
        mime=_TORRENT, attrs='<torznab:attr name="uploadvolumefactor" value="1.0"/>'
    )
    assert neutral.flags == []


def _result(**changes: object) -> IndexerQueryResult:
    values: dict = {
        "title": "Some Movie 2024 1080p x264",
        "download_url": "magnet:?xt=urn:btih:" + "a" * 40,
        "seeders": 5,
        "flags": [],
        "size": 2_000,
        "usenet": False,
        "indexer": "x",
    }
    return IndexerQueryResult(**(values | changes))


def test_smaller_size_decides_between_equal_results() -> None:
    small, large = _result(size=1_000), _result(size=2_000)
    assert small > large
    assert large < small
    assert sorted([large, small], reverse=True) == [small, large]
    assert _result(seeders=9, size=9_000) > small


def _movie() -> Movie:
    return Movie(
        name="Some Movie",
        year=2024,
        overview="",
        external_id="tt1",
        metadata_provider="native",
    )


def _score(result: IndexerQueryResult, **options: object) -> list[int]:
    kept = evaluate_indexer_query_results([result], _movie(), is_tv=False, **options)
    return [item.score for item in kept]


def test_any_quality_and_codec_keep_a_result_with_score_zero() -> None:
    options = {"quality_allowed": [], "codec_allowed": []}
    assert _score(_result(), **options) == [0]
    assert _score(_result(title="Some Movie 2024 1080p x264 CAMRip"), **options) == []


def test_unknown_age_gets_no_recency_bonus(monkeypatch: pytest.MonkeyPatch) -> None:
    config = MiraMediaConfig().indexers
    monkeypatch.setattr(config, "recency_bonus", 100)
    [unknown] = _score(_result(age=None))
    [today] = _score(_result(age=0))
    [old] = _score(_result(age=400))
    assert today == unknown + 100
    assert old == unknown
