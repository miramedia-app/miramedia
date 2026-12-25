"""The command-line client against a small local server."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from scripts import miramedia_cli as cli


class _Server(HTTPServer):
    status = 200
    answer: Any = None
    location: str | None = None
    requests: list[tuple[str, str, str | None, bytes]]


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def _answer(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.requests.append(
            (self.command, self.path, self.headers.get("Authorization"), body)
        )
        data = json.dumps(self.server.answer).encode()
        self.send_response(self.server.status)
        if self.server.location:
            self.send_header("Location", self.server.location)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _answer  # noqa: N815 -- names of the base class

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Generator[_Server]:
    with _Server(("127.0.0.1", 0), _Handler) as httpd:
        httpd.requests = []
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        monkeypatch.setenv("MIRAMEDIA_URL", f"http://127.0.0.1:{httpd.server_port}")
        monkeypatch.setenv("MIRAMEDIA_TOKEN", "mm_test")
        yield httpd
        httpd.shutdown()


def test_search_lists_titles_of_both_kinds(server: _Server, capsys) -> None:
    server.answer = [{"id": "1", "name": "Metropolis\x1b[31m", "year": 1927}]
    assert cli.main(["search", "metro & polis"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out == "movie\t1\tMetropolis[31m\t1927\nshow\t1\tMetropolis[31m\t1927\n"
    assert [r[1] for r in server.requests] == [
        "/api/v1/movies?q=metro+%26+polis&limit=20",
        "/api/v1/shows?q=metro+%26+polis&limit=20",
    ]
    assert {r[2] for r in server.requests} == {"Bearer mm_test"}


def test_download_sends_the_chosen_release(server: _Server, capsys) -> None:
    server.answer = {"id": "t", "title": "Metropolis 1080p"}
    assert cli.main(["--json", "download", "movie", "m", "r"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out) == server.answer
    method, path, _token, body = server.requests[0]
    assert (method, path) == ("POST", "/api/v1/torrents/download")
    assert json.loads(body) == {
        "media_type": "movie",
        "media_id": "m",
        "indexer_result_id": "r",
    }


@pytest.mark.parametrize(
    ("status", "code"),
    [(401, cli.EXIT_AUTH), (403, cli.EXIT_AUTH), (404, cli.EXIT_API)],
)
def test_an_error_has_its_exit_code(
    server: _Server, capsys, status: int, code: int
) -> None:
    server.status, server.answer = status, {"detail": "Missing required scope"}
    assert cli.main(["scan"]) == code
    assert "mm_test" not in capsys.readouterr().err


def test_a_redirect_does_not_send_the_token_on(server: _Server, capsys) -> None:
    server.status = 302
    server.location = f"http://127.0.0.1:{server.server_port}/other"
    assert cli.main(["health"]) == cli.EXIT_API
    assert len(server.requests) == 1
    assert "redirect" in capsys.readouterr().err


def test_the_file_descriptor_wins_over_the_environment(server: _Server) -> None:
    server.answer = {"status": "ok"}
    source, target = os.pipe()
    os.write(target, b"mm_from_fd\n")
    os.close(target)
    assert cli.main(["--token-fd", str(source), "health", "--details"]) == cli.EXIT_OK
    assert server.requests[0][1:3] == ("/api/v1/health/details", "Bearer mm_from_fd")


def test_the_token_is_not_an_argument() -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--token", "mm_test", "health"])
    assert stopped.value.code == cli.EXIT_USAGE
