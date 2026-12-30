"""Only canonical structural evidence can enter persisted site health."""

import json

import pytest

from miramedia.indexers.contracts import inspect_body, shape_status


def test_empty_is_not_drift():
    assert shape_status(container=True, rows=0, accepted=0) == "empty"
    assert shape_status(container=False, rows=0, accepted=0) == "drift"
    assert shape_status(container=True, rows=7, accepted=0) == "review"


def _body(**row):
    return {
        "status": "ok",
        "data": {"movies": [{"title": "Private title", "torrents": [row]}]},
    }


@pytest.mark.parametrize(
    ("row", "missing"),
    [
        ({"hash": "a" * 40, "size_bytes": "huge"}, "size"),
        ({"renamed_key": "b" * 40, "size_bytes": 50}, "hash"),
    ],
)
def test_required_field_changes(row, missing):
    report = inspect_body("yts", _body(**row))
    assert report.status == "review"
    assert report.missing == [missing]
    assert all(
        x not in report.model_dump_json() for x in ("Private", "renamed_key", "huge")
    )


def test_optional_values_and_raw_text_never_persist():
    data = _body(hash="f" * 40, size_bytes=30, token="Private")
    report = inspect_body("yts", json.dumps(data))
    assert report.status == "valid"
    assert report.accepted == 1
    assert "Private" not in report.model_dump_json()
    del data["data"]["movies"][0]["title"]
    assert inspect_body("yts", data).missing == ["title"]


def test_explicit_empty_and_error():
    assert (
        inspect_body("yts", {"status": "ok", "data": {"movie_count": 0}}).status
        == "empty"
    )
    assert inspect_body("yts", {"status": "ok", "data": {}}).status == "drift"
    assert (
        inspect_body("yts", {"status": "error", "message": "secret"}).status == "drift"
    )
    assert (
        inspect_body(
            "nyaa", "<table class='torrent-list'><tbody></tbody></table>"
        ).status
        == "empty"
    )
    assert inspect_body("nyaa", "<h1>Error</h1>").status == "drift"


def test_browser_fixture_ids_match_native_rows_without_network(monkeypatch):
    import socket
    from pathlib import Path

    import httpx2
    from selectolax.lexbor import LexborHTMLParser

    from miramedia.indexers.health import collect, note_response
    from miramedia.indexers.release_identity import public_btih
    from miramedia.indexers.sites.nyaa import NyaaSite

    def forbidden(*_args, **_kwargs):
        pytest.fail("The native fixture reader cannot open a socket")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    cases = json.loads(
        (
            Path(__file__).parent / "fixtures/indexer_sites/qualification/browser.json"
        ).read_text()
    )
    parser = NyaaSite()
    for sample in cases:
        with collect():
            if sample.get("challenge"):
                assert (
                    note_response(
                        httpx2.Response(200, headers={"cf-mitigated": "challenge"})
                    )
                    == "challenge"
                )
                continue
            report = inspect_body("nyaa", sample["ready"])
            assert report.accepted == len(sample["ids"])
            assert "synthetic-private" not in report.model_dump_json()
            tree = LexborHTMLParser(sample["ready"])
            rows = [
                parser._parse_row(row)
                for row in tree.css("table.torrent-list tbody tr")
            ]
            assert [
                (public_btih(row.download_url), row.title, row.seeders, row.size)
                for row in rows
                if row
            ] == [(digest, "Open Movie", 3, 10 * 1024**2) for digest in sample["ids"]]


def test_link_alone_does_not_prove_a_usable_search_page():
    sample = (
        '<table class="torrent-list"><tbody><tr><td><a href="magnet:?xt=urn:btih:'
        + "d" * 40
        + '">Link</a></td></tr></tbody></table>'
    )
    report = inspect_body("nyaa", sample)
    assert report.status == "review"
    assert report.accepted == 0
    assert report.rows == 1


def test_placeholder_hash_is_invalid_even_with_an_intact_container():
    assert inspect_body("yts", _body(hash="0" * 40, size_bytes=32)).status == "review"


def test_mixed_api_bay_page_keeps_usable_rows(monkeypatch):
    from miramedia.indexers.sites.thepiratebay import ThePirateBaySite

    good = {"name": "Movie", "category": "201", "info_hash": "a" * 40, "size": "34"}
    page = [
        None,
        {**good, "info_hash": 7},
        {**good, "name": []},
        {**good, "info_hash": "0" * 40},
        {**good, "name": "Bad\0name"},
        good,
    ]
    site = ThePirateBaySite()
    monkeypatch.setattr(site, "_fetch_over_mirrors", lambda *_args, **_kwargs: page)
    report = inspect_body(site.name, page)
    assert report.accepted == 1
    for rows in (site.latest(), site.search("Movie", "movies")):
        assert [(row.title, row.size) for row in rows] == [("Movie", 34)]


def test_eztv_ignores_broken_or_conflicting_links_and_keeps_other_rows():
    from miramedia.indexers.sites.eztv import EztvSite

    site = EztvSite()
    good = {"filename": "Show S01E02", "hash": "a" * 40}
    rows = [
        {**good, "filename": 3},
        {**good, "hash": 42},
        {**good, "magnet_url": ["bad"]},
        {**good, "magnet_url": "magnet:?xt=bad"},
        {**good, "magnet_url": "magnet:?xt=urn:btih:" + "b" * 40},
        {"filename": "Example", "torrent_url": "file:///tmp/example"},
        {"filename": "Example", "torrent_url": "https://x@eztvx.to/file.torrent"},
        {"filename": "Example", "torrent_url": "https://outside.invalid/one.torrent"},
        good,
    ]
    report = inspect_body(site.name, {"torrents": rows})
    assert report.accepted == 1
    assert [hit.title for row in rows if (hit := site._map_row(row))] == ["Show S01E02"]


def test_subsplease_validates_the_whole_link():
    from miramedia.indexers.sites.subsplease import SubsPleaseSite

    base = "magnet:?xt=urn:btih:" + "a" * 40
    page = {
        "episode": {
            "show": "Example",
            "downloads": [{"magnet": base + "&xt=urn:btih:" + "b" * 40}],
        }
    }
    assert inspect_body("subsplease", page).status == "review"
    assert SubsPleaseSite()._map_payload(page) == []


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 2**80, -8])
def test_unusable_optional_counts_cannot_abort_a_page_or_overflow_storage(value):
    from miramedia.indexers.sites.knaben import KnabenSite
    from miramedia.indexers.sites.nekobt import NekoBtSite
    from miramedia.indexers.sites.torrentscsv import TorrentsCsvSite

    common = {
        "title": "Movie",
        "seeders": value,
        "hash": "a" * 40,
        "infohash": "a" * 40,
    }
    rows = [
        KnabenSite()._map_hit({**common, "bytes": value}),
        NekoBtSite()._map_row({**common, "filesize": value, "uploaded_at": value}),
        TorrentsCsvSite()._map_row({**common, "name": "Movie", "size_bytes": value}),
    ]
    for row in rows:
        assert row is not None
        assert row.size == 0
        assert row.seeders is None or row.seeders <= 2_147_483_647


def test_every_registered_site_accepts_its_known_search_response():
    from pathlib import Path

    from miramedia.indexers.sites import get_preloaded_sites

    root = Path(__file__).parent / "fixtures/indexer_sites"
    for name in get_preloaded_sites():
        stem = "x1337" if name == "1337x" else name
        path = (
            root / stem / "search.json"
            if (root / stem).is_dir()
            else next(root.glob(f"{stem}.*"))
        )
        report = inspect_body(name, path.read_text())
        assert report.status == "valid", name
        assert report.accepted > 0, name


def test_known_empty_pages_do_not_trip_health_and_advertising_alone_is_not_empty():
    from pathlib import Path

    root = Path(__file__).parent / "fixtures/indexer_sites"
    for page in root.glob("*_empty.*"):
        name = page.stem.removesuffix("_empty").replace("x1337", "1337x")
        assert inspect_body(name, page.read_text()).status == "empty", name
    ad_only = '<table class="table2"><tr><th>Fast Links</th></tr><tr><td><a href="/td.php?ad">Ad</a></td></tr></table>'
    assert inspect_body("torrentdownload", ad_only).status == "drift"


def test_html_wrapper_and_extra_column_do_not_change_verified_fields():
    from pathlib import Path

    path = (
        Path(__file__).parent / "fixtures/indexer_sites/qualification/nyaa-table.json"
    )
    page = json.loads(path.read_text())["body"]
    wrapped = (
        "<section>"
        + page.replace("</tr>", "<td>Additional column</td></tr>")
        + "</section>"
    )
    assert inspect_body("nyaa", wrapped) == inspect_body("nyaa", page)
    assert inspect_body("nyaa", wrapped.replace("Open Movie", " ")).status == "review"


def test_tokyotosho_validates_the_same_base32_magnets_as_search(monkeypatch):
    from miramedia.indexers import health
    from miramedia.indexers.sites.tokyotosho import TokyoToshoSite

    digest = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
    body = f"<rss><channel><item><title>Example</title><description>magnet:?xt=urn:btih:{digest}</description></item></channel></rss>"
    site = TokyoToshoSite()
    monkeypatch.setattr(site, "_fetch", lambda *_args, **_kwargs: body)
    with health.collect() as read:
        assert len(site.search("Example", "tv")) == 1
    assert read.report is not None
    assert read.report.accepted == 1
    conflict = body.replace(digest, digest + "&amp;xt=urn:btih:" + "a" * 40)
    assert inspect_body(site.name, conflict).status == "review"
    assert site._parse_feed(conflict) == []
    assert (
        inspect_body(
            site.name, body.replace("magnet:?xt=", "").replace(digest, "c" * 40)
        ).status
        == "review"
    )


def test_showrss_checks_the_same_namespaced_fields_as_search():
    body = f"""<rss xmlns:tv="https://showrss.info"><channel><item>
        <tv:raw_title>Open Series S01E01</tv:raw_title><tv:info_hash>{"a" * 40}</tv:info_hash>
    </item></channel></rss>"""
    assert inspect_body("showrss", body).accepted == 1
    wrong_namespace = body.replace("showrss.info", "example.invalid").replace(
        "<item>", "<item><title>Title</title>"
    )
    assert inspect_body("showrss", wrong_namespace).accepted == 0
