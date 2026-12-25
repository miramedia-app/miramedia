"""Small rules of the log, the volume probe, and the browser reports."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from asgi_correlation_id import correlation_id
from cachetools import TTLCache
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from miramedia import logging as app_logging
from miramedia.logs.handler import DatabaseLogHandler
from miramedia.logs.repository import LogRepository
from miramedia.observability import router as observability
from miramedia.storage.volumes import probe_volume
from tests.fakes.services import run_async


def test_volume_probe_reports_a_path_that_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _denied(_self: Path) -> bool:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "exists", _denied)

    volume = probe_volume("Shows", "/mnt/shows")

    assert volume.error == "Permission denied"
    assert volume.total_bytes is None


def test_report_limit_starts_again_after_one_minute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 0.0
    monkeypatch.setattr(
        observability, "_rate_counts", TTLCache(maxsize=9, ttl=60, timer=lambda: now)
    )
    monkeypatch.setattr(observability, "_RATE_LIMIT_PER_MIN", 5)
    request = SimpleNamespace(client=SimpleNamespace(host="192.0.2.1"))

    # One report each 15 seconds is always below the limit.
    for _ in range(20):
        observability._check_rate(request)  # type: ignore[arg-type]
        now += 15
    now += 60
    for _ in range(5):
        observability._check_rate(request)  # type: ignore[arg-type]
    with pytest.raises(HTTPException):
        observability._check_rate(request)  # type: ignore[arg-type]


def test_log_search_does_not_use_wildcards() -> None:
    statements: list[str] = []

    class _Session:
        async def scalar(self, _stmt: object) -> int:
            return 0

        async def scalars(self, stmt: object) -> SimpleNamespace:
            compiled = stmt.compile(  # type: ignore[attr-defined]
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
            statements.append(str(compiled))
            return SimpleNamespace(all=list)

    repository = LogRepository(_Session())  # type: ignore[arg-type]
    run_async(repository.get_paginated(search="100%", module="a_b"))

    assert "100/%%" in statements[0]
    assert "a/_b" in statements[0]


def test_whole_correlation_id_is_in_the_log() -> None:
    options = dict(app_logging.LOGGING_CONFIG["filters"]["correlation_id"])  # type: ignore[index]
    options.pop("()")
    from asgi_correlation_id import CorrelationIdFilter

    sent = str(uuid4())
    token = correlation_id.set(sent)
    try:
        record = logging.LogRecord("x", logging.INFO, "f", 1, "m", None, None)
        CorrelationIdFilter(**options).filter(record)
    finally:
        correlation_id.reset(token)
    assert record.correlation_id == sent  # type: ignore[attr-defined]


def test_development_mode_changes_the_level_in_both_directions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = logging.RootLogger(logging.NOTSET)
    handler = DatabaseLogHandler()
    root.addHandler(handler)
    monkeypatch.setattr(app_logging.logging, "getLogger", lambda *_: root)
    monkeypatch.setattr(app_logging, "LOG_LEVEL", "INFO")

    levels = []
    for development in (True, False):
        app_logging.apply_development_log_level(development)
        levels.append((root.level, handler.level))
    handler.drain()
    handler.close()

    assert levels == [
        (logging.DEBUG, logging.DEBUG),
        (logging.INFO, logging.INFO),
    ]


def test_close_does_not_wait_for_a_database_that_hangs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()
    handler = DatabaseLogHandler()
    handler._shutdown.set()
    handler._thread.join()
    handler._batch = [{"id": 1}]
    monkeypatch.setattr(handler, "_flush", lambda: release.wait(30))
    real_join = threading.Thread.join
    monkeypatch.setattr(
        threading.Thread,
        "join",
        lambda thread, timeout=None: real_join(thread, min(timeout or 0.2, 0.2)),
    )

    started = time.monotonic()
    handler.close()
    release.set()

    assert time.monotonic() - started < 2
