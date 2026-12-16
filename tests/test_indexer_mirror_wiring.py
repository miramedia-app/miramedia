"""The live failover mirror list must come from the DB list (UI-managed),
not the hardcoded class seed."""

from __future__ import annotations

import threading
from unittest.mock import patch

import httpx2
import pytest

from miramedia.indexers.sites.nyaa import NyaaSite


def test_map_bounded_preserves_input_order_when_later_items_finish_first() -> None:
    site = NyaaSite()
    first_started = threading.Event()
    later_finished = threading.Event()

    def work(item: int) -> int:
        if item == 0:
            first_started.set()
            assert later_finished.wait(timeout=5)
        elif item == 2:
            assert first_started.wait(timeout=5)
            later_finished.set()
        return item

    assert site._map_bounded(work, [0, 1, 2]) == [0, 1, 2]


def test_map_bounded_limits_concurrency() -> None:
    site = NyaaSite()
    lock = threading.Lock()
    barrier = threading.Barrier(3, timeout=5)
    running = 0
    max_seen = 0

    def work(item: int) -> int:
        nonlocal running, max_seen
        with lock:
            running += 1
            max_seen = max(max_seen, running)
        barrier.wait()
        with lock:
            running -= 1
        return item

    assert site._map_bounded(work, list(range(9)), max_workers=3) == list(range(9))
    assert max_seen == 3


def test_map_bounded_contains_item_errors() -> None:
    site = NyaaSite()

    def work(item: int) -> int:
        if item == 1:
            raise ValueError
        return item * 2

    assert site._map_bounded(work, [0, 1, 2]) == [0, None, 4]


def test_map_bounded_runs_inline_with_one_worker() -> None:
    site = NyaaSite()
    caller = threading.current_thread()
    threads: list[threading.Thread] = []

    assert site._map_bounded(
        lambda item: threads.append(threading.current_thread()) or item,
        [1],
        max_workers=1,
    ) == [1]
    assert threads == [caller]


def test_map_bounded_empty_input() -> None:
    assert NyaaSite()._map_bounded(lambda item: item, []) == []


def test_mirror_list_defaults_to_class_seed() -> None:
    site = NyaaSite()

    mirrors = site._mirror_list()

    # url first, then the seeded class mirrors (deduped).
    assert mirrors[0] == "https://nyaa.si"
    assert "https://nyaa.land" in mirrors


def test_db_override_drives_live_mirror_list() -> None:
    site = NyaaSite()
    # Simulate what the native backend does with the DB (UI-edited) column:
    # user removed the seed mirrors and added a custom one.
    site.mirror_urls = ["https://nyaa.si", "https://my-mirror.example"]

    mirrors = site._mirror_list()

    assert mirrors == ("https://nyaa.si", "https://my-mirror.example")
    # A seed mirror the user removed must no longer be tried.
    assert "https://nyaa.land" not in mirrors


def test_failover_prefers_first_working_db_mirror() -> None:
    site = NyaaSite()
    site.url = "https://dead.example"
    site.mirror_urls = ["https://dead.example", "https://live.example"]
    calls: list[str] = []

    def fake_fetch(url: str, params: dict | None = None) -> str:  # noqa: ARG001
        calls.append(url)
        if url.startswith("https://dead.example"):
            msg = "connection refused"
            raise ConnectionError(msg)
        return "<ok/>"

    result = site._fetch_over_mirrors("/", fetch=fake_fetch)

    assert result == "<ok/>"
    assert calls == ["https://dead.example/", "https://live.example/"]
    # The working mirror is promoted for the next search.
    assert site._get_mirror_pref().ordered()[0] == "https://live.example"


def test_shared_fetch_retries_off_origin_redirect_on_next_mirror() -> None:
    site = NyaaSite()
    site.url = "https://first.example"
    site.mirror_urls = [site.url, "https://second.example"]
    responses = [
        httpx2.Response(
            200, text="bad", request=httpx2.Request("GET", "https://evil.example/")
        ),
        httpx2.Response(
            200, text="good", request=httpx2.Request("GET", "https://second.example/")
        ),
    ]
    with patch("miramedia.indexers.sites.base.indexer_get", side_effect=responses):
        assert site._fetch_over_mirrors("/") == "good"
    assert site._get_mirror_pref().ordered()[0] == "https://second.example"


def test_shared_fetch_accepts_httpx_canonical_default_https_port() -> None:
    site = NyaaSite()
    site.url = "https://example.org:443"
    site.mirror_urls = [site.url]
    response = httpx2.Response(
        200,
        text="ok",
        request=httpx2.Request("GET", "https://example.org/search"),
    )
    assert str(response.url) == "https://example.org/search"
    with patch("miramedia.indexers.sites.base.indexer_get", return_value=response):
        assert site._fetch_over_mirrors("/search") == "ok"


def test_shared_fetch_raises_when_all_final_origins_are_unconfigured() -> None:
    site = NyaaSite()
    site.url = "https://first.example"
    site.mirror_urls = [site.url, "https://second.example"]
    response = httpx2.Response(
        200, text="bad", request=httpx2.Request("GET", "https://evil.example/")
    )
    with patch("miramedia.indexers.sites.base.indexer_get", return_value=response):
        with pytest.raises(RuntimeError, match="unconfigured origin"):
            site._fetch_over_mirrors("/")


def test_fetch_without_allowed_origins_accepts_other_final_origin() -> None:
    site = NyaaSite()
    site.url = "http://private.example"
    response = httpx2.Response(
        200, text="ok", request=httpx2.Request("GET", "https://other.example/")
    )
    with patch("miramedia.indexers.sites.base.indexer_get", return_value=response):
        assert site._fetch("http://private.example") == "ok"


def test_mirror_attempts_share_one_deadline() -> None:
    site = NyaaSite()
    site.url = "https://one.example"
    site.mirror_urls = [site.url, "https://two.example", "https://three.example"]
    received: list[float] = []

    def fail(
        url: str,
        *,
        params: dict | None,
        allowed_origins: tuple[str, ...],
        deadline: float,
    ) -> str:
        del params, allowed_origins
        received.append(deadline)
        raise ConnectionError(url)

    with patch("miramedia.indexers.sites.base.time.monotonic", return_value=1000.0):
        with patch.object(site, "_fetch", side_effect=fail):
            with pytest.raises(ConnectionError):
                site._fetch_over_mirrors("/", deadline=1060.0)
    assert len(received) == 3
    assert all(value <= 1060.0 for value in received)
    assert received[-1] == 1060.0


def test_mirror_slice_is_remaining_budget_divided_by_mirrors_left() -> None:
    site = NyaaSite()
    site.url = "https://one.example"
    site.mirror_urls = [site.url, "https://two.example", "https://three.example"]
    with patch("miramedia.indexers.sites.base.time.monotonic", return_value=1000.0):
        with patch.object(
            site, "_fetch", side_effect=ConnectionError("offline")
        ) as fetch:
            with pytest.raises(ConnectionError):
                site._fetch_over_mirrors("/", deadline=1090.0)
    assert fetch.call_args_list[0].kwargs["deadline"] == 1030.0


def test_mirror_slice_has_five_second_floor() -> None:
    site = NyaaSite()
    site.url = "https://one.example"
    site.mirror_urls = [site.url, "https://two.example", "https://three.example"]
    with patch("miramedia.indexers.sites.base.time.monotonic", return_value=1000.0):
        with patch.object(
            site, "_fetch", side_effect=ConnectionError("offline")
        ) as fetch:
            with pytest.raises(ConnectionError):
                site._fetch_over_mirrors("/", deadline=1006.0)
    assert fetch.call_args_list[0].kwargs["deadline"] == 1005.0


def test_exhausted_budget_stops_trying_mirrors() -> None:
    site = NyaaSite()
    with patch("miramedia.indexers.sites.base.time.monotonic", return_value=1001.0):
        with patch.object(site, "_fetch") as fetch:
            with pytest.raises(RuntimeError, match="budget exhausted"):
                site._fetch_over_mirrors("/", deadline=1000.0)
    fetch.assert_not_called()


def test_custom_fetch_is_called_without_deadline() -> None:
    site = NyaaSite()

    def fake_fetch(url: str, params: dict | None = None) -> str:
        del params
        return url

    assert site._fetch_over_mirrors("/", fetch=fake_fetch) == "https://nyaa.si/"


def test_as_json_routes_to_fetch_json_with_deadline() -> None:
    site = NyaaSite()
    with patch.object(site, "_fetch_json", return_value={}) as fetch_json:
        with patch.object(site, "_fetch") as fetch:
            assert site._fetch_over_mirrors("/x", as_json=True) == {}
    assert "deadline" in fetch_json.call_args.kwargs
    fetch.assert_not_called()


def test_torrentdownloads_detail_fetch_uses_search_deadline() -> None:
    from pathlib import Path

    from miramedia.indexers.sites.torrentdownloads import TorrentDownloadsSite

    site = TorrentDownloadsSite()
    list_html = (
        Path(__file__).parent / "fixtures/indexer_sites/torrentdownloads.html"
    ).read_text()
    with patch(
        "miramedia.indexers.sites.torrentdownloads.indexer_fanout_deadline",
        return_value=1200.0,
    ):
        with patch(
            "miramedia.indexers.sites.torrentdownloads.time.monotonic",
            return_value=1000.0,
        ):
            with patch.object(
                site, "_fetch_over_mirrors", return_value=list_html
            ) as list_fetch:
                with patch.object(site, "_fetch", return_value="") as detail_fetch:
                    site._search("Inception")
    assert list_fetch.call_args.kwargs["deadline"] == 1200.0
    assert detail_fetch.call_count > 0
    assert all(
        call.kwargs["deadline"] == 1200.0 for call in detail_fetch.call_args_list
    )
