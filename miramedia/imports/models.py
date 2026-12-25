"""ORM models for the imports feature.

* ``scan_result_cache`` — persisted output of the last library scan so the imports
  page does not re-walk the filesystem on every tab switch.
* ``scan_run`` — singleton row that tracks the state of the most recent
  scan invocation (idle / running / done / error).
* ``ignored_import_path`` — library-scan paths the user has chosen to suppress.
* ``import_queue_bootstrap`` — singleton marker for a committed full queue build.
"""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.database import Base


class ScanResultCache(Base):
    __tablename__ = "scan_result_cache"
    __table_args__ = (
        Index(
            "ix_scan_result_cache_payload_status",
            text("(payload->>'status')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    directory: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    scanned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ImportQueueItem(Base):
    """Unified import tab index for SQL pagination (torrent + scan rows)."""

    __tablename__ = "import_queue_item"
    __table_args__ = (
        sa.UniqueConstraint("kind", "ref_id", "tab", name="uq_import_queue_item_ref"),
        Index("ix_import_queue_item_tab_sort", "tab", "bucket_rank", "sort_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    # torrent | scan | media | integrity
    kind: Mapped[str] = mapped_column(sa.String(16))
    ref_id: Mapped[str] = mapped_column(Text)
    # review | retry | done | all
    tab: Mapped[str] = mapped_column(sa.String(16))
    # Status bucket order within a tab (Review=0, Retry=1, Done=2). Keeps all
    # action-needed rows together at the top of the ``all`` tab so reviewable
    # items don't scatter across pages behind already-Done rows.
    bucket_rank: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    sort_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # Two independently lowercased search fields (see queue/search_text.py).
    # No default: every writer must project them together with ``payload``.
    search_fields: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)


# Each queue write takes a number before it reads its data. The write is dropped
# when a write with a higher number was first (see queue/tickets.py).
import_queue_ticket_seq = sa.Sequence("import_queue_ticket_seq", metadata=Base.metadata)


class ImportQueueWrite(Base):
    """The newest write of one queue reference since the last full rebuild.

    The row stays after the reference left the queue, so that an old read
    cannot bring it back. A full rebuild deletes the rows that it covers.
    """

    __tablename__ = "import_queue_write"

    kind: Mapped[str] = mapped_column(primary_key=True)
    ref_id: Mapped[str] = mapped_column(primary_key=True)
    ticket: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)


class ImportQueueBootstrap(Base):
    """Singleton marker row, present once a full queue rebuild has committed.

    Only ``rebuild_import_queue`` writes it, in the rebuild's transaction.
    Incremental writers can insert queue rows into a purged index, so row count
    cannot tell whether the first full build still has to run. A migration that
    purges ``import_queue_item`` must delete this row too.
    """

    __tablename__ = "import_queue_bootstrap"
    __table_args__ = (
        CheckConstraint("id = 'current'", name="import_queue_bootstrap_singleton"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    built_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # The number of the last full rebuild. Writes with a lower number are old.
    ticket: Mapped[int] = mapped_column(
        sa.BigInteger, nullable=False, server_default="0"
    )


class ScanRun(Base):
    """Singleton state row. Always has ``id == "current"``."""

    __tablename__ = "scan_run"
    __table_args__ = (CheckConstraint("id = 'current'", name="scan_run_singleton"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="idle")
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    items_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The run that owns this row. A run with another token must not change it.
    run_token: Mapped[UUID | None] = mapped_column(nullable=True)
    # Written while a worker runs the scan. Empty while the scan is queued.
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ImportBatch(Base):
    """Singleton counter for the live "Importing N/M" progress toast.

    ``total`` is the cumulative number of scan rows dispatched to a background
    import worker in the current batch (grows as more are queued). It is reset
    to 0 once no scan rows remain in the "queued" state. ``done`` is derived on
    read as ``total - <queued count>``, so only this one number is persisted —
    which keeps the M durable across a page refresh.
    """

    __tablename__ = "import_batch"
    __table_args__ = (CheckConstraint("id = 'current'", name="import_batch_singleton"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    total: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class IgnoredImportPath(Base):
    """Library-scan paths the user has chosen to never surface as imports."""

    __tablename__ = "ignored_import_path"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
