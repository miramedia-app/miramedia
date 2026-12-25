"""Tests for DatabaseLogHandler shutdown drain and failed-write behavior."""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Self
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from miramedia.logs.handler import DatabaseLogHandler

_LOGGER_DRAIN_BEYOND_TICK = "miramedia.test.log_handler_shutdown.drain_beyond_tick"
_LOGGER_IDEMPOTENT = "miramedia.test.log_handler_shutdown.idempotent"
_LOGGER_FLUSH_PROGRESS = "miramedia.test.log_handler_shutdown.flush_progress"
_LOGGER_FLUSH_RECOVER = "miramedia.test.log_handler_shutdown.flush_recover"


def _count_rows(batches: list[list[dict]], logger_name: str) -> int:
    return sum(
        1 for batch in batches for row in batch if row.get("module") == logger_name
    )


class _RecordingSession:
    def __init__(self, batches: list[list[dict]]) -> None:
        self._batches = batches

    def execute(self, _statement: object, batch: list[dict]) -> None:
        self._batches.append(batch)

    def commit(self) -> None:
        pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass


class _RecordingSessionMaker:
    def __init__(self) -> None:
        self.batches: list[list[dict]] = []

    def __call__(self) -> _RecordingSession:
        return _RecordingSession(self.batches)


def test_close_drains_queue_beyond_single_flush_tick() -> None:
    """Shutdown must flush more than _DRAIN_PER_TICK queued records."""
    maker = _RecordingSessionMaker()
    handler = DatabaseLogHandler(level=logging.INFO)
    total = 2500

    with patch("miramedia.logs.handler._get_sync_session_maker", return_value=maker):
        for i in range(total):
            record = logging.LogRecord(
                name=_LOGGER_DRAIN_BEYOND_TICK,
                level=logging.INFO,
                pathname="test.py",
                lineno=1,
                msg="entry %s",
                args=(i,),
                exc_info=None,
            )
            handler.emit(record)

        handler.close()

    written = _count_rows(maker.batches, _LOGGER_DRAIN_BEYOND_TICK)
    assert written == total
    own_batches = [
        batch
        for batch in maker.batches
        if any(row.get("module") == _LOGGER_DRAIN_BEYOND_TICK for row in batch)
    ]
    assert len(own_batches) > 1


def test_close_is_idempotent() -> None:
    """Second close() must not raise or re-flush an empty queue."""
    maker = _RecordingSessionMaker()
    handler = DatabaseLogHandler(level=logging.INFO)

    with patch("miramedia.logs.handler._get_sync_session_maker", return_value=maker):
        handler.emit(
            logging.LogRecord(
                name=_LOGGER_IDEMPOTENT,
                level=logging.INFO,
                pathname="test.py",
                lineno=1,
                msg="once",
                args=(),
                exc_info=None,
            )
        )
        handler.close()
        handler.close()

    assert _count_rows(maker.batches, _LOGGER_IDEMPOTENT) == 1


def test_close_returns_promptly_when_flush_makes_no_progress() -> None:
    """If _flush cannot drain the queue, close() must not spin until deadline."""
    handler = DatabaseLogHandler(level=logging.INFO)

    for i in range(10):
        handler.emit(
            logging.LogRecord(
                name="miramedia.test",
                level=logging.INFO,
                pathname="test.py",
                lineno=1,
                msg="stuck %s",
                args=(i,),
                exc_info=None,
            )
        )

    with patch.object(handler, "_flush", return_value=None):
        start = time.monotonic()
        handler.close()
        elapsed = time.monotonic() - start

    assert elapsed < 1.0
    assert not handler._queue.empty()
    handler.drain()


def test_close_drains_queue_when_flush_progresses() -> None:
    """close() must empty the queue when _flush drains normally."""
    maker = _RecordingSessionMaker()
    handler = DatabaseLogHandler(level=logging.INFO)

    with patch("miramedia.logs.handler._get_sync_session_maker", return_value=maker):
        for i in range(5):
            handler.emit(
                logging.LogRecord(
                    name=_LOGGER_FLUSH_PROGRESS,
                    level=logging.INFO,
                    pathname="test.py",
                    lineno=1,
                    msg="entry %s",
                    args=(i,),
                    exc_info=None,
                )
            )
        handler.close()

    assert handler._queue.empty()
    assert _count_rows(maker.batches, _LOGGER_FLUSH_PROGRESS) == 5


def _emit_records(handler: DatabaseLogHandler, count: int, *, logger_name: str) -> None:
    for i in range(count):
        handler.emit(
            logging.LogRecord(
                name=logger_name,
                level=logging.INFO,
                pathname="test.py",
                lineno=1,
                msg="entry %s",
                args=(i,),
                exc_info=None,
            )
        )


def test_flush_retains_queue_when_session_maker_unavailable() -> None:
    """Records must stay queued when the sync session maker is unavailable."""
    handler = DatabaseLogHandler(level=logging.INFO)
    _emit_records(handler, 3, logger_name="miramedia.test.log_handler_shutdown.retain")

    with patch("miramedia.logs.handler._get_sync_session_maker", return_value=None):
        handler._flush()

    assert handler._queue.qsize() == 3
    handler.drain()
    handler.close()


def test_flush_writes_retained_records_after_session_maker_recovers() -> None:
    """Queued records must flush once the session maker becomes available."""
    maker = _RecordingSessionMaker()
    handler = DatabaseLogHandler(level=logging.INFO)
    _emit_records(handler, 4, logger_name=_LOGGER_FLUSH_RECOVER)

    with patch("miramedia.logs.handler._get_sync_session_maker", return_value=None):
        handler._flush()
    assert handler._queue.qsize() == 4

    with patch("miramedia.logs.handler._get_sync_session_maker", return_value=maker):
        handler._flush()

    assert handler._queue.empty()
    assert _count_rows(maker.batches, _LOGGER_FLUSH_RECOVER) == 4
    handler.close()


def test_close_returns_promptly_when_session_maker_unavailable() -> None:
    """close() must not hang when the session maker never becomes available."""
    handler = DatabaseLogHandler(level=logging.INFO)
    _emit_records(
        handler, 10, logger_name="miramedia.test.log_handler_shutdown.unavailable"
    )

    with patch("miramedia.logs.handler._get_sync_session_maker", return_value=None):
        start = time.monotonic()
        handler.close()
        elapsed = time.monotonic() - start

    assert elapsed < 6.0
    assert handler._queue.qsize() == 10
    handler.drain()


_LOGGER_FAILED_WRITE = "miramedia.test.log_handler_shutdown.failed_write"
_DOWN = "down"
_ANSWER_LOST = "answer lost"


class _Store:
    """A real SQL table whose next commits fail in the listed ways."""

    def __init__(self, path: Path) -> None:
        self.failures: list[str] = []
        self._engine = create_engine(f"sqlite:///{path}")
        with self._engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE activity_log (id CHAR(32) PRIMARY KEY, timestamp, "
                "level, module, message, correlation_id, extra)"
            )
        failures = self.failures

        class _FailingSession(Session):
            def commit(self) -> None:
                failure = failures.pop(0) if failures else None
                if failure != _DOWN:
                    super().commit()
                if failure is not None:
                    raise OperationalError(failure, {}, Exception(failure))

        self.session_maker = sessionmaker(self._engine, class_=_FailingSession)

    def messages(self, module: str = _LOGGER_FAILED_WRITE) -> list[str]:
        with self._engine.connect() as connection:
            return list(
                connection.exec_driver_sql(
                    "SELECT message FROM activity_log WHERE module = ? ORDER BY rowid",
                    (module,),
                ).scalars()
            )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[_Store]:
    store = _Store(tmp_path / "logs.sqlite")
    with patch(
        "miramedia.logs.handler._get_sync_session_maker",
        return_value=store.session_maker,
    ):
        yield store


@pytest.fixture
def ticked_handler(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DatabaseLogHandler]:
    """A small handler that the test ticks itself, and that sees its own warnings."""
    monkeypatch.setenv("MIRAMEDIA_LOG_QUEUE_MAX", "5")
    handler = DatabaseLogHandler(level=logging.INFO)
    handler._shutdown.set()
    handler._thread.join()
    own_logger = logging.getLogger("miramedia.logs.handler")
    own_logger.addHandler(handler)
    yield handler
    own_logger.removeHandler(handler)
    store.failures.clear()
    handler.close()


def _emit_message(handler: DatabaseLogHandler, message: str) -> None:
    handler.emit(
        logging.LogRecord(
            _LOGGER_FAILED_WRITE, logging.INFO, "test.py", 1, message, (), None
        )
    )


def _dropped_total(caplog: pytest.LogCaptureFixture) -> int:
    return sum(
        record.args[0]
        for record in caplog.records
        if "dropped" in record.getMessage()
        and isinstance(record.args, tuple)
        and isinstance(record.args[0], int)
    )


@pytest.mark.parametrize("failed_writes", [1, 5])
def test_records_survive_failed_writes(
    store: _Store, ticked_handler: DatabaseLogHandler, failed_writes: int
) -> None:
    _emit_records(ticked_handler, 3, logger_name=_LOGGER_FAILED_WRITE)
    store.failures.extend([_DOWN] * failed_writes)

    for _ in range(failed_writes):
        ticked_handler._flush()
    assert store.messages() == []
    ticked_handler._flush()

    assert store.messages() == ["entry 0", "entry 1", "entry 2"]


def test_retry_after_lost_commit_answer_writes_each_record_once(
    store: _Store, ticked_handler: DatabaseLogHandler
) -> None:
    _emit_records(ticked_handler, 3, logger_name=_LOGGER_FAILED_WRITE)
    store.failures.append(_ANSWER_LOST)

    ticked_handler._flush()
    _emit_message(ticked_handler, "after")
    ticked_handler._flush()
    ticked_handler._flush()

    assert store.messages() == ["entry 0", "entry 1", "entry 2", "after"]


def test_long_outage_is_bounded_and_reported_without_a_loop(
    store: _Store,
    ticked_handler: DatabaseLogHandler,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ticks, per_tick = 20, 20
    store.failures.extend([_DOWN] * ticks)

    warnings_per_tick = []
    for _ in range(ticks):
        _emit_records(ticked_handler, per_tick, logger_name=_LOGGER_FAILED_WRITE)
        ticked_handler._flush()
        warnings_per_tick.append(len(caplog.records))
    for _ in range(5):
        ticked_handler._flush()

    assert warnings_per_tick[0] == warnings_per_tick[-1]
    # One batch in the handler plus one full queue, each limited to 5 here.
    assert 5 <= len(store.messages()) <= 10
    assert len(store.messages()) + _dropped_total(caplog) == ticks * per_tick
    # The operator finds every warning in the log viewer too.
    warnings = [record.getMessage() for record in caplog.records]
    assert sum("write failed" in warning for warning in warnings) == 1
    assert store.messages("miramedia.logs.handler") == warnings


def test_one_unwritable_record_does_not_take_its_batch_along(
    store: _Store,
    ticked_handler: DatabaseLogHandler,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _emit_message(ticked_handler, "before")
    _emit_message(ticked_handler, "undecodable file name \udc80")
    _emit_message(ticked_handler, "after")

    ticked_handler._flush()
    _emit_message(ticked_handler, "later")
    ticked_handler._flush()

    assert store.messages() == ["before", "after", "later"]
    assert _dropped_total(caplog) == 1


def test_drain_discards_records_kept_after_a_failed_write(
    store: _Store, ticked_handler: DatabaseLogHandler
) -> None:
    """Clearing the logs must not let kept records come back afterwards."""
    _emit_records(ticked_handler, 3, logger_name=_LOGGER_FAILED_WRITE)
    store.failures.append(_DOWN)
    ticked_handler._flush()

    ticked_handler.drain()
    _emit_message(ticked_handler, "new")
    ticked_handler._flush()

    assert store.messages() == ["new"]


def test_close_writes_records_kept_after_a_failed_write(
    store: _Store, ticked_handler: DatabaseLogHandler
) -> None:
    _emit_records(ticked_handler, 3, logger_name=_LOGGER_FAILED_WRITE)
    store.failures.append(_DOWN)
    ticked_handler._flush()

    ticked_handler.close()

    assert store.messages() == ["entry 0", "entry 1", "entry 2"]


def test_suite_gives_the_handler_no_database() -> None:
    """A handler that a test forgets must not reach a developer's database."""
    handler = DatabaseLogHandler(level=logging.INFO)
    _emit_message(handler, "forgotten")

    with patch("miramedia.logs.handler.create_engine") as create:
        handler.close()

    create.assert_not_called()


@pytest.mark.parametrize("stream_closed", [True, False])
def test_outage_warning_at_exit_skips_a_closed_stream(
    store: _Store, capsys: pytest.CaptureFixture[str], *, stream_closed: bool
) -> None:
    stream = io.StringIO()
    console = logging.StreamHandler(stream)
    root = logging.getLogger()
    root.addHandler(console)
    handler = DatabaseLogHandler(level=logging.INFO)
    store.failures.extend([_DOWN] * 5)
    try:
        if stream_closed:
            stream.close()
        _emit_message(handler, "last words")
        handler.close()
    finally:
        root.removeHandler(console)

    assert "Logging error" not in capsys.readouterr().err
    if not stream_closed:
        assert "write failed" in stream.getvalue()
