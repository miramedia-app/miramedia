"""A read-only form POST and a separate chronological feed trial."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from miramedia.indexers.sites.bangumi import BangumiSite
from miramedia.shows.schemas import Show

_FIXTURES = Path(__file__).parent / "fixtures/indexer_sites/bangumi"
_SEARCH = json.loads((_FIXTURES / "search.json").read_text())


def test_keyword_has_one_form_field_and_uses_owner_mirror():
    site = BangumiSite()
    site.url = "https://owner.example"
    site.mirror_urls = []
    with patch.object(site, "_post_form_json", return_value=_SEARCH) as post:
        hits = site.search_show("水の星", Show.model_construct(name="Caminandes"), 1)
    assert post.call_args.args == (
        "https://owner.example/api/v2/torrent/search",
        {"query": "水の星"},
    )
    assert post.call_args.kwargs["deadline"] is not None
    assert [h.size for h in hits] == [1610612736, 532152320]
    assert [h.seeders for h in hits] == [3, None]
    assert all(h.age and h.indexer == "bangumi" for h in hits)
    assert all("untrusted" not in h.model_dump_json() for h in hits)


def test_reject_nonvideo_rows_and_hash_or_magnet_conflicts():
    good = _SEARCH["torrents"][0]
    rows = [
        dict(good, magnet="magnet:?xt=urn:btih:" + "a" * 40),
        dict(good, infoHash=int("1" * 40), magnet=None),
        dict(good, category_tag_id="other"),
        dict(good, title="水の星 subtitles only"),
        dict(good, title="水の星.srt"),
        dict(good, size="-5 GB"),
        good,
    ]
    with patch.object(
        BangumiSite, "_post_form_json", return_value={"success": True, "torrents": rows}
    ):
        (hit,) = BangumiSite().search("水の星", "tv")
    assert hit.title == good["title"]
    with pytest.raises(ValueError, match="Bangumi"):
        BangumiSite.validate_probe((_FIXTURES / "invalid.json").read_text())


def test_post_failure_is_not_retried_as_get():
    site = BangumiSite()
    with (
        patch.object(
            site, "_post_form_json", side_effect=TimeoutError("private token")
        ),
        patch.object(site, "_fetch_json") as get,
    ):
        with pytest.raises(TimeoutError):
            site.search("Caminandes", "tv")
    assert get.call_count == 0


def test_latest_keeps_thirty_verified_rows_newest_first_without_duplicates():
    site = BangumiSite()
    template = json.loads((_FIXTURES / "latest.json").read_text())["torrents"][0]
    rows = [
        dict(template, infoHash=f"{n:040x}", publish_time=f"2020-05-{n:02}T02:00:00Z")
        for n in range(1, 31)
    ]
    with patch.object(
        site, "_fetch_json", return_value={"torrents": [*rows, rows[-1]]}
    ) as get:
        hits = site.latest()
    assert get.call_args.args[0] == site.url + "/api/torrent/latest"
    assert len(hits) == 30
    assert [hit.age for hit in hits] == sorted(
        hit.age for hit in hits if hit.age is not None
    )
    assert not site.has_latest
    with patch.object(site, "_fetch_json", return_value={"torrents": []}):
        assert site.latest() == []
    invalid = json.loads((_FIXTURES / "latest_invalid.json").read_text())
    with patch.object(site, "_fetch_json", return_value=invalid):
        with pytest.raises(ValueError, match="response"):
            site.latest()


def test_form_post_is_bounded_and_does_not_follow_a_redirect():
    from urllib.parse import parse_qs

    import httpx2

    requests = []

    def redirect(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(
            307, headers={"Location": "https://other.example/search"}
        )

    with (
        httpx2.Client(transport=httpx2.MockTransport(redirect)) as client,
        patch("miramedia.indexers.sites.base._get_http_client", return_value=client),
    ):
        with pytest.raises(ValueError, match="unsafe_redirect"):
            BangumiSite().search("水の星", "tv")
    (req,) = requests
    assert req.method == "POST"
    assert parse_qs(req.content.decode()) == {"query": ["水の星"]}
