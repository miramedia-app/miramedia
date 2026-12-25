"""URLs in HTTP client and access logs must not carry credentials."""

from __future__ import annotations

import io
import json
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

import httpx2
import pytest
from uvicorn.logging import AccessFormatter

from miramedia import logging as mm_logging
from miramedia.logs import handler as db_logs

_SECRET = "FAKESECRET123"


class _RecordingSession:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def execute(self, _statement: object, batch: list[dict]) -> None:
        self._rows.extend(batch)

    def commit(self) -> None:
        pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass


@dataclass
class _LogOutputs:
    console_stream: io.StringIO
    log_file: Path
    activity_rows: list[dict]

    def console(self) -> str:
        return self.console_stream.getvalue()

    def file_messages(self) -> list[str]:
        lines = self.log_file.read_text(encoding="utf-8").splitlines()
        return [json.loads(line)["message"] for line in lines]

    def wait_for_activity(self, text: str) -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if any(text in row["message"] for row in self.activity_rows):
                return
            time.sleep(0.02)
        pytest.fail(f"{text!r} did not reach the activity log")

    def assert_logged_without_secret(self, expected: str) -> None:
        assert expected in self.console()
        assert any(expected in message for message in self.file_messages())
        assert _SECRET not in self.console()
        assert _SECRET not in self.log_file.read_text(encoding="utf-8")


def _all_loggers() -> list[logging.Logger]:
    named = logging.root.manager.loggerDict.values()
    return [logging.root, *(x for x in named if isinstance(x, logging.Logger))]


@pytest.fixture
def log_outputs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[_LogOutputs]:
    """Run the real logging setup against temporary outputs."""
    outputs = _LogOutputs(io.StringIO(), tmp_path / "miramedia.log", [])
    config: dict[str, Any] = mm_logging.LOGGING_CONFIG
    handlers = config["handlers"]
    monkeypatch.setitem(handlers["console"], "stream", outputs.console_stream)
    monkeypatch.setitem(handlers["file"], "filename", str(outputs.log_file))
    monkeypatch.setattr(
        db_logs,
        "_get_sync_session_maker",
        lambda: lambda: _RecordingSession(outputs.activity_rows),
    )
    before = {
        lg: (lg.handlers[:], lg.level, lg.propagate, lg.disabled)
        for lg in _all_loggers()
    }
    mm_logging.setup_logging()
    mm_logging.attach_db_handler()
    try:
        yield outputs
    finally:
        installed = {h for lg in _all_loggers() for h in lg.handlers}
        original = {h for state in before.values() for h in state[0]}
        for lg in _all_loggers():
            state = before.get(lg, ([], logging.NOTSET, True, False))
            lg.handlers[:], level, lg.propagate, lg.disabled = state
            lg.setLevel(level)
        for handler in installed - original:
            handler.close()


@pytest.mark.parametrize(
    "query",
    [
        {"t": "movie", "apikey": _SECRET},
        {"code": _SECRET, "state": _SECRET},
        # SABnzbd receives the NZB link, with its own key, as a parameter value.
        {"mode": "addurl", "name": f"https://nzb.example/get?r={_SECRET}"},
        {"mode": "addurl", "password": _SECRET},
    ],
)
def test_http_client_log_keeps_host_and_path_only(
    log_outputs: _LogOutputs, query: dict[str, str]
) -> None:
    received: list[httpx2.URL] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        received.append(request.url)
        return httpx2.Response(200)

    with httpx2.Client(transport=httpx2.MockTransport(respond)) as client:
        client.get(f"http://admin:{_SECRET}@sab.example:8080/api", params=query)

    assert dict(received[0].params) == query
    log_outputs.assert_logged_without_secret(
        'HTTP Request: GET http://sab.example:8080/api?[redacted] "HTTP/1.1 200 OK"'
    )


def test_http_client_log_without_query_is_unchanged(log_outputs: _LogOutputs) -> None:
    transport = httpx2.MockTransport(lambda _request: httpx2.Response(404))
    with httpx2.Client(transport=transport) as client:
        client.get("https://api.example/v1/items")

    log_outputs.assert_logged_without_secret(
        'HTTP Request: GET https://api.example/v1/items "HTTP/1.1 404 Not Found"'
    )


@pytest.mark.parametrize(
    "path",
    ["/login/reset-password", "/api/v1/auth/oidc/callback"],
)
def test_access_log_keeps_path_and_status(log_outputs: _LogOutputs, path: str) -> None:
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d',
        "192.0.2.1:5000",
        "GET",
        f"{path}?token={_SECRET}&code={_SECRET}",
        "1.1",
        200,
    )

    log_outputs.assert_logged_without_secret(
        f'192.0.2.1:5000 - "GET {path}?[redacted] HTTP/1.1" 200'
    )


@pytest.mark.usefixtures("log_outputs")
def test_redacted_access_record_still_works_with_uvicorn_formatter() -> None:
    stream = io.StringIO()
    uvicorn_handler = logging.StreamHandler(stream)
    uvicorn_handler.setFormatter(
        AccessFormatter("%(request_line)s %(status_code)s", use_colors=False)
    )
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.addHandler(uvicorn_handler)

    access_logger.info(
        '%s - "%s %s HTTP/%s" %d',
        "192.0.2.1:5000",
        "GET",
        f"/api/v1/health?token={_SECRET}",
        "1.1",
        200,
    )

    assert stream.getvalue() == "GET /api/v1/health?[redacted] HTTP/1.1 200 OK\n"


def test_websocket_and_urllib3_lines_are_redacted(log_outputs: _LogOutputs) -> None:
    logging.getLogger("uvicorn.error").info(
        '%s - "WebSocket %s" [accepted]', "192.0.2.1:5000", f"/ws?token={_SECRET}"
    )
    logging.getLogger("urllib3.connectionpool").warning(
        "Retrying (%r) after connection broken by '%r': %s",
        2,
        ConnectionError("reset"),
        f"/api?apikey={_SECRET}",
    )

    log_outputs.assert_logged_without_secret('"WebSocket /ws?[redacted]" [accepted]')
    log_outputs.assert_logged_without_secret(
        "Retrying (2) after connection broken by 'ConnectionError('reset')': "
        "/api?[redacted]"
    )


@pytest.mark.parametrize(
    ("message", "args"),
    [
        ("GET %(url)s took 100%%", ({"url": f"https://x.example/?key={_SECRET}"},)),
        (f"GET https://admin:{_SECRET}@x.example/?key={_SECRET} took 100%", ()),
    ],
    ids=["dict-arguments", "message-only"],
)
def test_url_outside_tuple_arguments_is_redacted(
    log_outputs: _LogOutputs, message: str, args: tuple[object, ...]
) -> None:
    logging.getLogger("httpx2").info(message, *args)

    log_outputs.assert_logged_without_secret(
        "GET https://x.example/?[redacted] took 100%"
    )


def test_malformed_client_record_does_not_raise(log_outputs: _LogOutputs) -> None:
    message = f"GET /api?key={_SECRET} %(missing)s"
    logging.getLogger("httpx2").info(message, {"url": _SECRET})

    log_outputs.assert_logged_without_secret("GET /api?[redacted] %(missing)s")


def test_activity_log_gets_no_client_or_access_lines(
    log_outputs: _LogOutputs,
) -> None:
    logging.getLogger("httpx2").info("client line")
    logging.getLogger("uvicorn.access").info("access line")
    logging.getLogger("miramedia.test").info("application line")

    log_outputs.wait_for_activity("application line")
    messages = {row["message"] for row in log_outputs.activity_rows}
    assert messages.isdisjoint({"client line", "access line"})


def test_all_outputs_redact_paths_tracebacks_and_addresses(
    log_outputs: _LogOutputs,
) -> None:
    key = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
    try:
        httpx2.Response(
            500,
            request=httpx2.Request(
                "GET",
                f"https://user:{_SECRET}@tracker.example/{key}/get/12?r={_SECRET}",
            ),
        ).raise_for_status()
    except httpx2.HTTPStatusError:
        logging.getLogger("miramedia.sample").exception(
            "Failed for jane.doe@example.com with apikey=%s", _SECRET
        )
    log_outputs.wait_for_activity("Failed for [email] with apikey=[redacted]")
    log_outputs.assert_logged_without_secret("Failed for [email]")
    entry = json.loads(log_outputs.log_file.read_text().splitlines()[-1])
    for text in (
        log_outputs.console(),
        entry["exc_info"],
        str(log_outputs.activity_rows),
    ):
        assert "https://tracker.example/[redacted]/get/12?[redacted]" in text
        assert key not in text
        assert _SECRET not in text
        assert "jane.doe" not in text


@pytest.mark.parametrize(
    "text",
    [
        "Imported /data/shows/The.Show.2024.S01E02.1080p.WEB.H264-GRP.mkv",
        "Moved torrent 0f1e2d3c4b5a69788796a5b4c3d2e1f0a1b2c3d4 to the library",
        "HTTP Request: GET https://api.tvmaze.com/shows/82/episodes",
        "Provider page https://site.example/the-great-movie-2024-1080p-web-dl/",
        "keyboard=1 monkey=2 max_tokens: 5",
    ],
)
def test_ordinary_text_stays(text: str) -> None:
    assert mm_logging.redact_log_text(text) == text
