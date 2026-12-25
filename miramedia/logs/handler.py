from __future__ import annotations

import atexit
import logging
import os
import queue
import threading
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session, sessionmaker

from miramedia.database.config import DbConfig

log = logging.getLogger(__name__)

_sync_engine: Engine | None = None
_sync_session_maker: sessionmaker[Session] | None = None


def _get_sync_session_maker() -> sessionmaker[Session] | None:
    """Build a dedicated sync psycopg engine for the log handler.

    Decoupled from the app's async engine: the handler runs on its own
    background thread, so mixing it into the main asyncpg pool causes
    "Future attached to a different loop" errors. A small dedicated pool
    keeps logging fire-and-forget safe.
    """
    global _sync_engine, _sync_session_maker
    if _sync_session_maker is not None:
        return _sync_session_maker
    try:
        from miramedia.config import MiraMediaConfig
        from miramedia.database import build_db_url

        db_config: DbConfig = MiraMediaConfig().database
        # Sync engine — build_db_url defaults to asyncpg, which create_engine()
        # can't drive ("asyncio extension requires an async driver"). The handler
        # runs on its own thread with no event loop, so it needs the sync driver.
        url = build_db_url(
            user=db_config.user,
            password=db_config.password,
            host=db_config.host,
            port=db_config.port,
            dbname=db_config.dbname,
            driver="psycopg",
        )
        pool_size = int(os.getenv("MIRAMEDIA_LOG_POOL_SIZE", "5"))
        _sync_engine = create_engine(
            url, pool_size=pool_size, max_overflow=0, pool_recycle=1800, echo=False
        )
        _sync_session_maker = sessionmaker(
            _sync_engine, autocommit=False, autoflush=False
        )
    except Exception:  # noqa: BLE001
        return None
    else:
        return _sync_session_maker


# The record itself cannot be stored (NUL, too long, lone surrogate), so a retry
# cannot help. Every other error counts as a database outage.
_RECORD_ERRORS = (DataError, UnicodeError)


def _write(session_maker: sessionmaker[Session], entries: list[dict]) -> None:
    from miramedia.logs.models import ActivityLog

    # A commit can succeed although its answer is lost. The retry then finds the ids.
    statement = insert(ActivityLog).on_conflict_do_nothing(index_elements=["id"])
    with session_maker() as db:
        db.execute(statement, entries)
        db.commit()


class DatabaseLogHandler(logging.Handler):
    """Custom logging handler that batches log records into PostgreSQL.

    Uses a background thread + queue so emit() never blocks request threads.
    Writes via a dedicated sync psycopg engine — the app's async engine
    can't be safely used from a thread that isn't running an event loop.

    A batch stays in memory until the database accepts it. During an outage the
    handler holds at most that batch plus the bounded queue.
    """

    # Drain ceiling per tick. Must exceed the steady-state miramedia.* record
    # rate or the queue grows unbounded under load (DEBUG/dev mode). 100/s was
    # the old ceiling and a dev-mode log storm outran it → queue + memory grew
    # without bound and never recovered.
    _DRAIN_PER_TICK = 1000

    def __init__(self, level: int = logging.INFO) -> None:
        super().__init__(level)
        # Bounded so a log storm can't OOM the process. On overflow emit() drops
        # the record (logs are best-effort) instead of growing forever.
        maxsize = int(os.getenv("MIRAMEDIA_LOG_QUEUE_MAX", "20000"))
        self._queue: queue.Queue[dict] = queue.Queue(maxsize=maxsize)
        self._dropped = 0
        self._batch: list[dict] = []
        self._outage = False
        self._shutdown = threading.Event()
        self._suppress_until_ts: float = 0.0
        self._thread = threading.Thread(target=self._flush_loop, daemon=True)
        self._thread.start()
        atexit.register(self.close)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = {
                "id": uuid4(),
                "timestamp": datetime.fromtimestamp(record.created, tz=UTC),
                "level": record.levelname,
                "module": record.name,
                "message": self.format(record),
                "correlation_id": getattr(record, "correlation_id", None),
            }
            try:
                self._queue.put_nowait(entry)
            except queue.Full:
                # Queue saturated — drop. Never block the calling (request)
                # thread, and never call handleError here: a storm would turn
                # into a stderr storm. The flush loop surfaces the drop count.
                self._dropped += 1
        except Exception:  # noqa: BLE001
            self.handleError(record)

    def _flush_loop(self) -> None:
        while not self._shutdown.is_set():
            self._shutdown.wait(timeout=1.0)
            self._flush()

    def _flush(self) -> None:
        session_maker = _get_sync_session_maker()
        if session_maker is None:
            return

        if not self._batch:
            self._batch = self._take_batch()
            if self._dropped:
                # Surface overflow once per new batch: the queue has room for the
                # warning now, and an outage takes no new batch.
                # Read-and-reset first so this warning's own record can't skew it.
                dropped, self._dropped = self._dropped, 0
                self._warn(
                    "DatabaseLogHandler dropped %d log record(s): queue full", dropped
                )
        # drain() can replace self._batch from another thread.
        batch = self._batch
        if not batch:
            return

        rejected = 0
        try:
            try:
                _write(session_maker, batch)
            except _RECORD_ERRORS:
                rejected = self._write_one_by_one(session_maker, batch)
        except Exception as exc:  # noqa: BLE001
            # One warning per outage: this logger also feeds this handler.
            if not self._outage:
                self._outage = True
                self._warn(
                    "Database log write failed (%s). Records wait in memory, and "
                    "new records are dropped when the queue is full",
                    type(exc).__name__,
                )
            return

        self._batch = []
        self._outage = False
        if rejected:
            self._warn(
                "DatabaseLogHandler dropped %d log record(s): not storable", rejected
            )

    def _warn(self, message: str, *args: object) -> None:
        # At interpreter exit the stream of another handler can already be closed.
        if self._shutdown.is_set() and any(
            getattr(getattr(handler, "stream", None), "closed", False)
            for handler in logging.getLogger().handlers
        ):
            return
        log.warning(message, *args)

    def _take_batch(self) -> list[dict]:
        batch: list[dict] = []
        while len(batch) < self._DRAIN_PER_TICK:
            try:
                batch.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return batch

    def _write_one_by_one(
        self, session_maker: sessionmaker[Session], batch: list[dict]
    ) -> int:
        """Write what the database accepts and return the number of rejected records."""
        rejected = 0
        for entry in batch:
            try:
                _write(session_maker, [entry])
            except _RECORD_ERRORS:
                rejected += 1
        return rejected

    def drain(self) -> None:
        """Discard all pending log entries."""
        self._batch = []
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def close(self) -> None:
        self._shutdown.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5.0)
        # A thread that is still writing owns the batch, and its database hangs.
        if not self._thread.is_alive() and self._pending():
            # One write can block, so the process must not wait for the thread.
            last = threading.Thread(target=self._write_rest, daemon=True)
            last.start()
            last.join(timeout=5.0)
        super().close()

    def _write_rest(self) -> None:
        while pending := self._pending():
            self._flush()
            if self._pending() >= pending:
                return

    def _pending(self) -> int:
        return len(self._batch) + self._queue.qsize()
