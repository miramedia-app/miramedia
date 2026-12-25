"""SPA fallback must never answer an asset request, and documents must revalidate.

Production symptom: after a deploy the browser still held the previous build's
HTML for one route. That HTML names hashed chunks that no longer exist, the
request for a missing chunk was answered with the SPA shell (200, text/html),
the browser failed to parse HTML as JavaScript, and Next's chunk-load recovery
reloaded the page — forever, on that route only.
"""

from __future__ import annotations

import asyncio
import gzip
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient


@pytest.mark.parametrize(
    "path",
    [
        "/_next/static/chunks/1kk3cj7pt07fi.js",
        "/_next/static/chunks/main.css",
        "/dashboard/imports/index.txt",
        "/favicon.ico",
        "/logo.svg",
        "/site.webmanifest",
        "/sourcemap.js.map",
    ],
)
def test_asset_shaped_paths_are_not_spa_routes(path: str) -> None:
    from miramedia.main import _is_static_asset_request

    assert _is_static_asset_request(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "/dashboard/imports/",
        "/dashboard/imports",
        "/dashboard/shows/0189a1f0-0000-7000-8000-000000000000/",
        "/login",
        "/",
    ],
)
def test_route_paths_still_reach_the_spa_shell(path: str) -> None:
    from miramedia.main import _is_static_asset_request

    assert _is_static_asset_request(path) is False


@pytest.mark.parametrize(
    ("path", "media_type", "expected"),
    [
        ("", None, True),
        ("dashboard/imports/", None, True),
        ("dashboard/imports/index.html", None, True),
        ("dashboard/imports/index.txt", None, True),
        ("some/route", "text/html; charset=utf-8", True),
        ("_next/static/chunks/abc.js", "text/javascript", False),
        ("logo.svg", "image/svg+xml", False),
    ],
)
def test_spa_document_detection(path: str, media_type: str | None, expected) -> None:
    from miramedia.main import _is_spa_document

    assert _is_spa_document(path, media_type) is expected


@pytest.fixture(autouse=True)
def frontend_dir(tmp_path, monkeypatch):
    from miramedia import main

    (tmp_path / "index.html").write_text("<!doctype html><html></html>")
    (tmp_path / "404.html").write_text("<!doctype html><html>export 404</html>")
    (tmp_path / "_not-found").mkdir()
    (tmp_path / "_not-found" / "index.html").write_text(
        "<!doctype html><html>not found</html>"
    )
    shell = tmp_path / "dashboard" / "shows" / "_shell"
    (shell / "_shell").mkdir(parents=True)
    (shell / "index.html").write_text("<!doctype html><html>shell</html>")
    (shell / "__next._tree.txt").write_text('1:"$Sreact.fragment"')
    (shell / "_shell" / "__next._tree.txt").write_text('1:"season"')
    monkeypatch.setattr(main, "FRONTEND_FILES_DIR", str(tmp_path))
    monkeypatch.setattr(main, "DISABLE_FRONTEND_MOUNT", False)
    return tmp_path


def _not_found(path: str, root_path: str = ""):
    """Drive the 404 handler directly.

    The app's static mount is constructed at import time from an env var that
    is unset under test, so a TestClient request would die in the mount before
    ever reaching the handler under test.
    """
    from starlette.requests import Request

    from miramedia.main import not_found_handler

    scope = {
        "type": "http",
        "method": "GET",
        "path": root_path + path,
        "raw_path": (root_path + path).encode(),
        "query_string": b"",
        "headers": [],
        "scheme": "http",
        "server": ("testserver", 80),
        "root_path": root_path,
    }
    return asyncio.run(not_found_handler(Request(scope), Exception()))


def test_missing_chunk_404s_instead_of_returning_html() -> None:
    resp = _not_found("/_next/static/chunks/does-not-exist-abc123.js")

    assert resp.status_code == 404
    assert "text/html" not in resp.headers.get("content-type", "")


def test_missing_route_payload_404s() -> None:
    """Stale RSC payload requests must fail cleanly, not return the shell."""
    resp = _not_found("/dashboard/imports/index.txt")

    assert resp.status_code == 404


def test_unknown_route_gets_the_not_found_page_and_revalidates() -> None:
    resp = _not_found("/dashboard/imports/deep/link")

    assert resp.status_code == 404
    assert Path(resp.path).parent.name == "_not-found"
    assert resp.media_type == "text/html"
    # Without this the browser keeps a build-specific shell across deploys.
    assert resp.headers["cache-control"] == "no-cache"


def test_dynamic_route_payload_serves_the_shell_payload() -> None:
    """The reload loop: this must be the RSC payload, never HTML."""
    resp = _not_found(
        "/dashboard/shows/67f6ee6d-6225-48a7-8753-0b52e77404a3/__next._tree.txt"
    )

    assert resp.status_code == 200
    assert resp.media_type == "text/plain"
    assert resp.headers["cache-control"] == "no-cache"


def test_nested_dynamic_route_payload_uses_the_season_shell() -> None:
    resp = _not_found(
        "/dashboard/shows/67f6ee6d-6225-48a7-8753-0b52e77404a3"
        "/77f6ee6d-6225-48a7-8753-0b52e77404a3/__next._tree.txt"
    )

    assert resp.status_code == 200
    assert resp.media_type == "text/plain"


def test_dynamic_route_document_still_gets_the_shell_html() -> None:
    resp = _not_found("/dashboard/shows/67f6ee6d-6225-48a7-8753-0b52e77404a3/")

    assert resp.status_code == 200
    assert resp.media_type == "text/html"


@pytest.mark.parametrize(
    ("path", "media_type"),
    [
        ("/dashboard/shows/67f6ee6d-6225-48a7-8753-0b52e77404a3/", "text/html"),
        (
            "/dashboard/shows/67f6ee6d-6225-48a7-8753-0b52e77404a3/__next._tree.txt",
            "text/plain",
        ),
    ],
)
def test_detail_pages_work_below_a_url_prefix(path: str, media_type: str) -> None:
    resp = _not_found(path, root_path="/media")

    assert resp.status_code == 200
    assert resp.media_type == media_type


def test_api_404_is_json_below_a_url_prefix() -> None:
    resp = _not_found("/api/v1/nope", root_path="/media")

    assert resp.media_type == "application/json"


def test_mount_gives_unknown_paths_to_the_404_handler(tmp_path: Path) -> None:
    """The exported 404.html must not hide the detail pages."""
    from starlette.responses import PlainTextResponse

    from miramedia.main import CachedStaticFiles

    app = Starlette(
        routes=[Mount("/", CachedStaticFiles(directory=tmp_path, html=True))],
        exception_handlers={404: lambda *_: PlainTextResponse("handler")},
    )

    assert TestClient(app).get("/dashboard/shows/any/").text == "handler"


@pytest.mark.parametrize("encoding", ["gzip", "identity"])
def test_svg_has_the_same_cache_time_with_compression(
    tmp_path: Path, encoding: str
) -> None:
    (tmp_path / "logo.svg").write_text("<svg/>")
    (tmp_path / "logo.svg.gz").write_bytes(gzip.compress(b"<svg/>"))

    response = _static_client(tmp_path).get(
        "/logo.svg", headers={"Accept-Encoding": encoding}
    )

    assert response.headers["cache-control"] == "public, max-age=604800"


def test_dynamic_payload_rewrite_refuses_traversal() -> None:
    from miramedia.main import _dynamic_shell_payload

    assert (
        _dynamic_shell_payload(
            "/dashboard/shows/67f6ee6d-6225-48a7-8753-0b52e77404a3/..%2Findex.html"
        )
        is None
    )


def test_unknown_dynamic_payload_falls_through_to_404() -> None:
    resp = _not_found(
        "/dashboard/movies/67f6ee6d-6225-48a7-8753-0b52e77404a3/__next._tree.txt"
    )

    assert resp.status_code == 404


_SECRET = b"outside the web folder"


@pytest.fixture
def static_site(tmp_path: Path) -> Path:
    site = tmp_path / "site"
    site.mkdir()
    # The sibling shares the name prefix of the web folder.
    for folder in (tmp_path / "outside", tmp_path / "site-backup"):
        folder.mkdir()
        (folder / "dump.sql.gz").write_bytes(gzip.compress(_SECRET))
        (folder / "dump.sql.br").write_bytes(_SECRET)
    return site


def _static_client(site: Path, *, follow_symlink: bool = False) -> TestClient:
    from miramedia.main import CachedStaticFiles

    static = CachedStaticFiles(directory=site, html=True, follow_symlink=follow_symlink)
    return TestClient(Starlette(routes=[Mount("/", static)]))


@pytest.mark.parametrize("encoding", ["gzip", "br"])
@pytest.mark.parametrize(
    "path",
    [
        "/%2e%2e/outside/dump.sql",
        "/..%2Foutside%2Fdump.sql",
        "/missing/%2e%2e/%2e%2e/outside/dump.sql",
        "/%2e%2e/site-backup/dump.sql",
    ],
)
@pytest.mark.parametrize("follow_symlink", [False, True])
def test_compressed_variant_refuses_traversal(
    static_site: Path, path: str, encoding: str, follow_symlink: bool
) -> None:
    client = _static_client(static_site, follow_symlink=follow_symlink)

    response = client.get(path, headers={"Accept-Encoding": encoding})

    assert response.status_code == 404


@pytest.mark.parametrize("encoding", ["gzip", "br"])
def test_compressed_variant_refuses_absolute_path(
    static_site: Path, encoding: str
) -> None:
    from starlette.exceptions import HTTPException

    from miramedia.main import CachedStaticFiles

    static = CachedStaticFiles(directory=static_site, html=True)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(b"accept-encoding", encoding.encode())],
    }
    outside = static_site.parent / "outside" / "dump.sql"

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(static.get_response(str(outside), scope))

    assert exc_info.value.status_code == 404


@pytest.mark.parametrize(("encoding", "suffix"), [("gzip", ".gz"), ("br", ".br")])
@pytest.mark.parametrize(("follow_symlink", "status"), [(False, 404), (True, 200)])
def test_compressed_variant_symlink_obeys_follow_symlink(
    static_site: Path, encoding: str, suffix: str, follow_symlink: bool, status: int
) -> None:
    """FRONTEND_FOLLOW_SYMLINKS is the documented opt-in for links that leave."""
    target = static_site.parent / "outside" / f"dump.sql{suffix}"
    (static_site / f"linked.txt{suffix}").symlink_to(target)
    client = _static_client(static_site, follow_symlink=follow_symlink)

    with client.stream(
        "GET", "/linked.txt", headers={"Accept-Encoding": encoding}
    ) as response:
        assert response.status_code == status


@pytest.mark.parametrize(("encoding", "suffix"), [("gzip", ".gz"), ("br", ".br")])
def test_compressed_variant_inside_the_web_folder_is_served(
    static_site: Path, encoding: str, suffix: str
) -> None:
    (static_site / "app.js").write_text("plain")
    (static_site / f"app.js{suffix}").write_bytes(b"compressed bytes")
    client = _static_client(static_site)

    # The repeat request takes the memoized lookup.
    for _ in range(2):
        with client.stream(
            "GET", "/app.js", headers={"Accept-Encoding": encoding}
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-encoding"] == encoding
            assert b"".join(response.iter_raw()) == b"compressed bytes"

    plain = client.get("/app.js", headers={"Accept-Encoding": "identity"})
    assert plain.text == "plain"
    assert "content-encoding" not in plain.headers


@pytest.mark.parametrize("path", ["/bad%00name.js", f"/{'a' * 254}"])
def test_unusable_file_name_is_not_found(static_site: Path, path: str) -> None:
    client = _static_client(static_site)

    response = client.get(path, headers={"Accept-Encoding": "gzip, br"})

    assert response.status_code == 404
