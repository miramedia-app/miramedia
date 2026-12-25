"""DB access for scan result cache + scan run singleton + ignored paths."""

from __future__ import annotations

import asyncio
import copy
import enum
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.imports.models import (
    IgnoredImportPath,
    ImportBatch,
    ScanResultCache,
    ScanRun,
)
from miramedia.imports.schemas import ScanRunState, ScanRunStatus
from miramedia.imports.source_folder import folder_has_no_worker

_SINGLETON_ID = "current"

# A running scan writes its heartbeat each 30 seconds. A queued scan has none,
# and it can wait for a free worker.
SCAN_HEARTBEAT_SECONDS = 30
_SCAN_HEARTBEAT_GRACE = timedelta(minutes=2)
_SCAN_QUEUE_GRACE = timedelta(minutes=10)
_SCAN_STOPPED_ERROR = "The scan stopped before it was complete. Start it again."

# Grace window before an unstarted queued row may be automatically reclaimed.
STALE_QUEUED_IMPORT_GRACE = timedelta(minutes=30)

# A worker that set worker_started_at but whose process died leaves the row
# permanently queued. A free folder lock proves that the worker is gone; the
# short grace leaves time for the job to run again by itself. Where the file
# system has no folder locks, only a grace that is longer than any copy is safe.
DEAD_WORKER_GRACE = timedelta(minutes=10)
STALLED_WORKER_GRACE = timedelta(hours=6)

CLAIM_SCAN_CACHE_ROW_SQL = """
UPDATE scan_result_cache
SET payload = (payload - 'import_error' - 'claim_token' - 'worker_started_at')
    || jsonb_build_object(
        'status', 'queued',
        'queued_at', CAST(:queued_at AS text),
        'claim_token', CAST(:claim_token AS text)
    )
WHERE directory = :directory
  AND payload->>'status' IN ('pending', 'failed')
  AND payload->>'media_type_hint' = CAST(:media_type AS text)
RETURNING directory
"""

BEGIN_MANUAL_SCAN_WORKER_SQL = """
UPDATE scan_result_cache
SET payload = payload || jsonb_build_object(
    'worker_started_at', CAST(:worker_started_at AS text)
)
WHERE directory = :directory
  AND payload->>'status' = 'queued'
  AND payload->>'media_type_hint' = CAST(:media_type AS text)
  AND payload->>'claim_token' = CAST(:claim_token AS text)
  AND payload->>'worker_started_at' IS NULL
RETURNING directory
"""

SELECT_QUEUED_IMPORT_SNAPSHOT_SQL = """
SELECT directory,
       payload->>'claim_token' AS claim_token,
       payload->>'queued_at' AS queued_at
FROM scan_result_cache
WHERE payload->>'status' = 'queued'
  AND payload->>'worker_started_at' IS NULL
"""

STAMP_LEGACY_QUEUED_AT_SQL = """
UPDATE scan_result_cache
SET payload = payload || jsonb_build_object('queued_at', CAST(:queued_at AS text))
WHERE directory = :directory
  AND payload->>'status' = 'queued'
  AND payload->>'worker_started_at' IS NULL
  AND (
    (CAST(:expected_queued_at AS text) IS NULL AND payload->>'queued_at' IS NULL)
    OR payload->>'queued_at' = CAST(:expected_queued_at AS text)
  )
RETURNING directory
"""

RECLAIM_STALE_QUEUED_IMPORT_SQL = """
UPDATE scan_result_cache
SET payload = (payload - 'queued_at' - 'claim_token' - 'worker_started_at')
    || jsonb_build_object(
        'status', 'failed',
        'import_error', CAST(:error AS text)
    )
WHERE directory = :directory
  AND payload->>'status' = 'queued'
  AND payload->>'worker_started_at' IS NULL
  AND payload->>'queued_at' = CAST(:expected_queued_at AS text)
  AND (
    (CAST(:expected_claim_token AS text) IS NULL AND payload->>'claim_token' IS NULL)
    OR payload->>'claim_token' = CAST(:expected_claim_token AS text)
  )
RETURNING directory
"""

SELECT_STARTED_IMPORT_SNAPSHOT_SQL = """
SELECT directory,
       payload->>'claim_token' AS claim_token,
       payload->>'worker_started_at' AS worker_started_at
FROM scan_result_cache
WHERE payload->>'status' = 'queued'
  AND payload->>'worker_started_at' IS NOT NULL
"""

STAMP_LEGACY_WORKER_STARTED_AT_SQL = """
UPDATE scan_result_cache
SET payload = payload || jsonb_build_object(
    'worker_started_at', CAST(:worker_started_at AS text)
)
WHERE directory = :directory
  AND payload->>'status' = 'queued'
  AND payload->>'worker_started_at' IS NOT NULL
  AND (
    (CAST(:expected_worker_started_at AS text) IS NULL
     AND payload->>'worker_started_at' IS NULL)
    OR payload->>'worker_started_at' = CAST(:expected_worker_started_at AS text)
  )
RETURNING directory
"""

RECLAIM_STALLED_WORKER_IMPORT_SQL = """
UPDATE scan_result_cache
SET payload = (payload - 'queued_at' - 'claim_token' - 'worker_started_at')
    || jsonb_build_object(
        'status', 'failed',
        'import_error', CAST(:error AS text)
    )
WHERE directory = :directory
  AND payload->>'status' = 'queued'
  AND payload->>'worker_started_at' = CAST(:expected_worker_started_at AS text)
  AND (
    (CAST(:expected_claim_token AS text) IS NULL AND payload->>'claim_token' IS NULL)
    OR payload->>'claim_token' = CAST(:expected_claim_token AS text)
  )
RETURNING directory
"""

STAMP_LEGACY_QUEUED_AT_BATCH_SQL = """
UPDATE scan_result_cache AS q
SET payload = q.payload || jsonb_build_object('queued_at', CAST(:queued_at AS text))
FROM {values_from}
WHERE q.directory = v.directory
  AND q.payload->>'status' = 'queued'
  AND q.payload->>'worker_started_at' IS NULL
  AND (
    (v.expected_queued_at IS NULL AND q.payload->>'queued_at' IS NULL)
    OR q.payload->>'queued_at' = v.expected_queued_at
  )
RETURNING q.directory
"""

RECLAIM_STALE_QUEUED_IMPORT_BATCH_SQL = """
UPDATE scan_result_cache AS q
SET payload = (q.payload - 'queued_at' - 'claim_token' - 'worker_started_at')
    || jsonb_build_object(
        'status', 'failed',
        'import_error', CAST(:error AS text)
    )
FROM {values_from}
WHERE q.directory = v.directory
  AND q.payload->>'status' = 'queued'
  AND q.payload->>'worker_started_at' IS NULL
  AND q.payload->>'queued_at' = v.expected_queued_at
  AND (
    (v.expected_claim_token IS NULL AND q.payload->>'claim_token' IS NULL)
    OR q.payload->>'claim_token' = v.expected_claim_token
  )
RETURNING q.directory
"""

STAMP_LEGACY_WORKER_STARTED_AT_BATCH_SQL = """
UPDATE scan_result_cache AS q
SET payload = q.payload || jsonb_build_object(
    'worker_started_at', CAST(:worker_started_at AS text)
)
FROM {values_from}
WHERE q.directory = v.directory
  AND q.payload->>'status' = 'queued'
  AND q.payload->>'worker_started_at' IS NOT NULL
  AND (
    (v.expected_worker_started_at IS NULL AND q.payload->>'worker_started_at' IS NULL)
    OR q.payload->>'worker_started_at' = v.expected_worker_started_at
  )
RETURNING q.directory
"""

RECLAIM_STALLED_WORKER_IMPORT_BATCH_SQL = """
UPDATE scan_result_cache AS q
SET payload = (q.payload - 'queued_at' - 'claim_token' - 'worker_started_at')
    || jsonb_build_object(
        'status', 'failed',
        'import_error', CAST(:error AS text)
    )
FROM {values_from}
WHERE q.directory = v.directory
  AND q.payload->>'status' = 'queued'
  AND q.payload->>'worker_started_at' = v.expected_worker_started_at
  AND (
    (v.expected_claim_token IS NULL AND q.payload->>'claim_token' IS NULL)
    OR q.payload->>'claim_token' = v.expected_claim_token
  )
RETURNING q.directory
"""

_RECLAIM_BATCH_CHUNK_SIZE = 500

_STALE_RECLAIM_ERROR = (
    "Import was interrupted before completing (worker restarted). "
    "Press Import to retry."
)

_STALLED_WORKER_ERROR = (
    "Import worker did not finish (process died mid-import); retry the import"
)

COMPENSATE_SCAN_CACHE_CLAIM_SQL = """
UPDATE scan_result_cache
SET payload = (payload - 'queued_at' - 'claim_token' - 'worker_started_at')
    || jsonb_build_object(
        'status', 'failed',
        'import_error', CAST(:error AS text)
    )
WHERE directory = :directory
  AND payload->>'status' = 'queued'
  AND payload->>'claim_token' = CAST(:claim_token AS text)
  AND payload->>'worker_started_at' IS NULL
RETURNING directory
"""

COMPLETE_MANUAL_SCAN_IMPORT_SQL = """
UPDATE scan_result_cache
SET payload = (payload - 'queued_at' - 'claim_token' - 'worker_started_at')
    || jsonb_build_object(
        'status', 'imported',
        'imported_name', CAST(:imported_name AS text),
        'imported_media_id', CAST(:imported_media_id AS text),
        'imported_media_type', CAST(:imported_media_type AS text)
    )
WHERE directory = :directory
  AND payload->>'status' = 'queued'
  AND payload->>'claim_token' = CAST(:claim_token AS text)
  AND payload->>'worker_started_at' IS NOT NULL
RETURNING directory
"""

FAIL_MANUAL_SCAN_IMPORT_SQL = """
UPDATE scan_result_cache
SET payload = (payload - 'queued_at' - 'claim_token' - 'worker_started_at')
    || jsonb_build_object(
        'status', 'failed',
        'import_error', CAST(:error AS text)
    )
WHERE directory = :directory
  AND payload->>'status' = 'queued'
  AND payload->>'claim_token' = CAST(:claim_token AS text)
  AND payload->>'worker_started_at' IS NOT NULL
RETURNING directory
"""

# Lock every cache row in directory order before the conditional writes.
# PostgreSQL does not promise a lock order unless ORDER BY is present, and a
# manual claim UPDATE locks one of these rows. Same-order locks avoid a
# deadlock cycle. https://www.postgresql.org/docs/17/explicit-locking.html
RECONCILE_LOCK_SCAN_CACHE_SQL = """
SELECT directory
FROM scan_result_cache
ORDER BY directory
FOR UPDATE
"""

RECONCILE_UPDATE_SCAN_CACHE_SQL = """
UPDATE scan_result_cache AS q
SET payload = v.payload::jsonb,
    scanned_at = CAST(:scanned_at AS timestamptz)
FROM {values_from}
WHERE q.directory = v.directory
  AND q.payload = v.expected_payload::jsonb
  AND q.payload->>'status' IS DISTINCT FROM 'queued'
RETURNING q.directory
"""

RECONCILE_DELETE_SCAN_CACHE_SQL = """
DELETE FROM scan_result_cache AS q
USING {values_from}
WHERE q.directory = v.directory
  AND q.payload = v.expected_payload::jsonb
  AND q.payload->>'status' IS DISTINCT FROM 'queued'
RETURNING q.directory
"""

RECONCILE_INSERT_SCAN_CACHE_SQL = """
INSERT INTO scan_result_cache (id, directory, payload, scanned_at)
SELECT v.id::uuid,
       v.directory,
       v.payload::jsonb,
       CAST(:scanned_at AS timestamptz)
FROM {values_from}
WHERE NOT EXISTS (
    SELECT 1
    FROM scan_result_cache AS existing
    WHERE existing.directory = v.directory
)
AND NOT EXISTS (
    SELECT 1
    FROM ignored_import_path AS ignored
    WHERE ignored.path = v.directory
)
RETURNING directory
"""

RESET_IMPORT_BATCH_IF_IDLE_SQL = """
UPDATE import_batch SET total = 0
WHERE id = :id AND total <> 0 AND NOT EXISTS (
    SELECT 1 FROM scan_result_cache
    WHERE payload->>'status' = 'queued'
)
"""


class ScanClaimResult(enum.Enum):
    claimed = "claimed"
    not_found = "not_found"
    not_eligible = "not_eligible"


@dataclass(frozen=True)
class ScanClaimOutcome:
    result: ScanClaimResult
    claim_token: str | None = None


class ScanWorkerBeginResult(enum.Enum):
    started = "started"
    duplicate = "duplicate"
    stale = "stale"


@dataclass(frozen=True)
class ScanWorkerBeginOutcome:
    result: ScanWorkerBeginResult
    worker_started_at: str | None = None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _queued_at_valid(queued_at: str | None) -> bool:
    if not queued_at:
        return False
    try:
        datetime.fromisoformat(queued_at)
    except ValueError:
        return False
    return True


def _queued_before(queued_at: str | None, cutoff: datetime) -> bool:
    """True if a parseable ``queued_at`` is older than ``cutoff``."""
    if not _queued_at_valid(queued_at):
        return False
    ts = datetime.fromisoformat(queued_at)  # type: ignore[arg-type]
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts < cutoff


def _worker_started_at_valid(worker_started_at: str | None) -> bool:
    return _queued_at_valid(worker_started_at)


def _scan_run_is_live(row: ScanRun) -> bool:
    """True while the job of a running scan can still be at work."""
    if row.run_token is None:
        return False
    if row.heartbeat_at is not None:
        return row.heartbeat_at > _utc_now() - _SCAN_HEARTBEAT_GRACE
    return (
        row.started_at is not None and row.started_at > _utc_now() - _SCAN_QUEUE_GRACE
    )


async def _worker_is_gone(directory: str) -> bool:
    try:
        async with asyncio.timeout(10):
            return await asyncio.to_thread(folder_has_no_worker, Path(directory))
    except TimeoutError:
        return False


def _worker_started_before(worker_started_at: str | None, cutoff: datetime) -> bool:
    """True if a parseable ``worker_started_at`` is older than ``cutoff``."""
    return _queued_before(worker_started_at, cutoff)


def _build_values_from_clause(
    *,
    rows: list[tuple[object, ...]],
    fields: tuple[str, ...],
    prefix: str,
) -> tuple[str, dict[str, object]]:
    if not rows:
        msg = "values clause requires at least one row"
        raise ValueError(msg)
    parts: list[str] = []
    params: dict[str, object] = {}
    for i, row in enumerate(rows):
        placeholders: list[str] = []
        for j, field in enumerate(fields):
            key = f"{prefix}_{field}_{i}"
            placeholders.append(f":{key}")
            params[key] = row[j]
        parts.append(f"({', '.join(placeholders)})")
    values_from = f"(VALUES {', '.join(parts)}) AS v({', '.join(fields)})"
    return values_from, params


def _chunked[T](items: list[T], size: int) -> list[list[T]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _is_active_scan_claim(payload: dict) -> bool:
    """A queued row belongs to a manual worker, not to the scanner."""
    return payload.get("status") == "queued"


def _json_text(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class ScanCacheReconciliationPlan:
    """Conditional writes for one scan publish.

    ``updates`` and ``deletes`` carry the snapshot payload. The SQL applies
    them only when the live row is still that payload. ``inserts`` are
    directories that were absent from the snapshot.
    """

    updates: tuple[tuple[str, dict, dict], ...]
    deletes: tuple[tuple[str, dict], ...]
    inserts: tuple[tuple[str, dict], ...]


def plan_scan_cache_reconciliation(
    snapshot: dict[str, dict],
    discovered: list[tuple[str, dict]],
) -> ScanCacheReconciliationPlan:
    """Choose cache writes from the pre-publish snapshot and scan output.

    Active queued claims are left untouched, including claims that the scan
    no longer discovers. A directory that was in the snapshot is never
    inserted again, so a path removed after the snapshot stays removed.
    A newer terminal payload does not match the snapshot, and the SQL then
    skips the stale discovered write.
    """
    discovered_map = dict(discovered)

    updates: list[tuple[str, dict, dict]] = []
    deletes: list[tuple[str, dict]] = []
    for directory in sorted(snapshot):
        current = snapshot[directory]
        if _is_active_scan_claim(current):
            continue
        new_payload = discovered_map.get(directory)
        if new_payload is None:
            deletes.append((directory, current))
            continue
        if new_payload != current:
            updates.append((directory, current, new_payload))

    inserts = [
        (directory, payload)
        for directory, payload in discovered_map.items()
        if directory not in snapshot
    ]

    return ScanCacheReconciliationPlan(
        updates=tuple(updates),
        deletes=tuple(deletes),
        inserts=tuple(inserts),
    )


class ImportsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ---- scan result cache ------------------------------------------------

    async def replace_scan_cache(self, items: list[tuple[str, dict]]) -> None:
        """Wipe and re-populate the scan cache atomically, except queued rows.

        A queued row belongs to an import that waits or runs. Its worker needs
        the row to start and to record the result.

        Single-statement bulk insert. Previously this loop-added one row
        per item which round-trips per row on flush.

        This remains the administrative clear (``replace_scan_cache([])``).
        The library scanner must call :meth:`reconcile_scan_cache` so a live
        manual claim is not deleted.
        """
        await self.db.execute(
            delete(ScanResultCache).where(
                ScanResultCache.payload["status"].astext.is_distinct_from("queued")
            )
        )
        if items:
            now = datetime.now(UTC)
            rows = [
                {
                    "id": uuid.uuid4(),
                    "directory": directory,
                    "payload": payload,
                    "scanned_at": now,
                }
                for directory, payload in items
            ]
            await self.db.execute(
                insert(ScanResultCache).on_conflict_do_nothing(
                    index_elements=["directory"]
                ),
                rows,
            )
        await self.db.commit()
        from miramedia.imports.queue_hooks import schedule_import_queue_rebuild

        schedule_import_queue_rebuild()

    async def list_scan_cache_snapshot(self) -> dict[str, dict]:
        """Copy every cache payload before a scan is allowed to publish.

        The copy is detached from the live row. A later claim updates the
        database row and must not change this snapshot.
        """
        stmt = select(ScanResultCache.directory, ScanResultCache.payload).order_by(
            ScanResultCache.directory
        )
        result = await self.db.execute(stmt)
        return {row.directory: copy.deepcopy(dict(row.payload)) for row in result.all()}

    async def reconcile_scan_cache(
        self,
        items: list[tuple[str, dict]],
        snapshot: dict[str, dict],
    ) -> None:
        """Merge scan output into the cache without erasing newer claims.

        One short transaction locks cache rows in directory order, then
        applies :func:`plan_scan_cache_reconciliation` with payload equality.
        Re-reading the rows and then deleting every row is not used: a claim
        can commit between that read and the delete. The queue rebuild is
        scheduled once, after commit.

        AsyncSession.execute is the SQLAlchemy 2.0 async API:
        https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html
        """
        plan = plan_scan_cache_reconciliation(snapshot, items)
        scanned_at = datetime.now(UTC)
        try:
            await self._apply_scan_cache_reconciliation(plan, scanned_at=scanned_at)
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

        from miramedia.imports.queue_hooks import schedule_import_queue_rebuild

        schedule_import_queue_rebuild()

    async def _apply_scan_cache_reconciliation(
        self,
        plan: ScanCacheReconciliationPlan,
        *,
        scanned_at: datetime,
    ) -> None:
        await self.db.execute(text(RECONCILE_LOCK_SCAN_CACHE_SQL))
        await self._execute_reconcile_values(
            RECONCILE_UPDATE_SCAN_CACHE_SQL,
            rows=[
                (directory, _json_text(expected), _json_text(payload))
                for directory, expected, payload in plan.updates
            ],
            fields=("directory", "expected_payload", "payload"),
            prefix="reconcile_update",
            extra={"scanned_at": scanned_at},
        )
        await self._execute_reconcile_values(
            RECONCILE_DELETE_SCAN_CACHE_SQL,
            rows=[
                (directory, _json_text(expected))
                for directory, expected in plan.deletes
            ],
            fields=("directory", "expected_payload"),
            prefix="reconcile_delete",
            extra={},
        )
        await self._execute_reconcile_values(
            RECONCILE_INSERT_SCAN_CACHE_SQL,
            rows=[
                (str(uuid.uuid4()), directory, _json_text(payload))
                for directory, payload in plan.inserts
            ],
            fields=("id", "directory", "payload"),
            prefix="reconcile_insert",
            extra={"scanned_at": scanned_at},
        )

    async def _execute_reconcile_values(
        self,
        template: str,
        *,
        rows: list[tuple[object, ...]],
        fields: tuple[str, ...],
        prefix: str,
        extra: dict[str, object],
    ) -> None:
        for chunk in _chunked(rows, _RECLAIM_BATCH_CHUNK_SIZE):
            values_from, params = _build_values_from_clause(
                rows=chunk,
                fields=fields,
                prefix=prefix,
            )
            params.update(extra)
            await self.db.execute(
                text(template.format(values_from=values_from)), params
            )

    async def get_scan_cache_entry(self, directory: str) -> dict | None:
        """Exact-key lookup for one scan-cache row."""
        result = await self.db.execute(
            select(ScanResultCache.directory, ScanResultCache.payload).where(
                ScanResultCache.directory == directory
            )
        )
        row = result.first()
        if row is None:
            return None
        return {"directory": row.directory, **row.payload}

    async def list_scan_cache(self) -> list[dict]:
        stmt = select(ScanResultCache.payload, ScanResultCache.directory)
        result = await self.db.execute(stmt)
        return [{"directory": row.directory, **row.payload} for row in result.all()]

    async def delete_scan_cache_entry(self, directory: str) -> bool:
        stmt = delete(ScanResultCache).where(ScanResultCache.directory == directory)
        result = await self.db.execute(stmt)
        await self.db.commit()
        if (result.rowcount or 0) > 0:
            from miramedia.imports.queue_hooks import schedule_scan_queue_sync

            schedule_scan_queue_sync(directory)
        return (result.rowcount or 0) > 0

    async def count_queued_scans(self) -> int:
        """Scan rows handed to a background import worker (status "queued").

        Cheap COUNT backed by ``ix_scan_result_cache_payload_status``."""
        stmt = (
            select(func.count())
            .select_from(ScanResultCache)
            .where(ScanResultCache.payload["status"].astext == "queued")
        )
        return int((await self.db.scalar(stmt)) or 0)

    # ---- import batch progress counter ------------------------------------

    async def _bump_import_batch_total_in_tx(self, n: int = 1) -> None:
        """Add ``n`` to the live batch total without committing."""
        stmt = insert(ImportBatch.__table__).values(id=_SINGLETON_ID, total=n)
        stmt = stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={"total": ImportBatch.total + n},
        )
        await self.db.execute(stmt)

    async def bump_import_batch_total(self, n: int = 1) -> None:
        """Atomically add ``n`` to the live batch total (the M in "N/M").

        Upsert so a fresh DB without the seeded singleton row still works."""
        await self._bump_import_batch_total_in_tx(n)
        await self.db.commit()

    async def _decrement_import_batch_total_in_tx(self, n: int = 1) -> None:
        from sqlalchemy import text

        await self.db.execute(
            text(
                "UPDATE import_batch SET total = GREATEST(total - :n, 0) WHERE id = :id"
            ),
            {"id": _SINGLETON_ID, "n": n},
        )

    async def _reset_import_batch_if_idle_in_tx(self) -> None:
        await self.db.execute(
            text(RESET_IMPORT_BATCH_IF_IDLE_SQL),
            {"id": _SINGLETON_ID},
        )

    async def reset_import_batch_if_idle(self) -> None:
        """Zero the batch total once no scan row is still queued — the batch is
        over. Single atomic statement so concurrent worker completions race
        safely (idempotent) and a mid-flight dispatch keeps a queued row alive,
        preventing a premature reset."""
        await self._reset_import_batch_if_idle_in_tx()
        await self.db.commit()

    async def get_import_batch_total(self) -> int:
        return int((await self.db.scalar(select(ImportBatch.total))) or 0)

    async def _execute_returning_count(
        self, sql: str, params: dict[str, object]
    ) -> int:
        result = await self.db.execute(text(sql), params)
        return len(result.all())

    async def _stamp_legacy_queued_at_batch(
        self,
        rows: list[tuple[str, str | None]],
        *,
        queued_at: str,
    ) -> int:
        stamped = 0
        for chunk in _chunked(rows, _RECLAIM_BATCH_CHUNK_SIZE):
            values_from, params = _build_values_from_clause(
                rows=chunk,
                fields=("directory", "expected_queued_at"),
                prefix="stamp_queued",
            )
            sql = STAMP_LEGACY_QUEUED_AT_BATCH_SQL.format(values_from=values_from)
            params["queued_at"] = queued_at
            stamped += await self._execute_returning_count(sql, params)
        return stamped

    async def _reclaim_stale_queued_batch(
        self,
        rows: list[tuple[str, str | None, str]],
        *,
        error: str,
    ) -> int:
        reclaimed = 0
        for chunk in _chunked(rows, _RECLAIM_BATCH_CHUNK_SIZE):
            values_from, params = _build_values_from_clause(
                rows=chunk,
                fields=("directory", "expected_claim_token", "expected_queued_at"),
                prefix="reclaim_queued",
            )
            sql = RECLAIM_STALE_QUEUED_IMPORT_BATCH_SQL.format(values_from=values_from)
            params["error"] = error
            reclaimed += await self._execute_returning_count(sql, params)
        return reclaimed

    async def _stamp_legacy_worker_started_at_batch(
        self,
        rows: list[tuple[str, str | None]],
        *,
        worker_started_at: str,
    ) -> int:
        stamped = 0
        for chunk in _chunked(rows, _RECLAIM_BATCH_CHUNK_SIZE):
            values_from, params = _build_values_from_clause(
                rows=chunk,
                fields=("directory", "expected_worker_started_at"),
                prefix="stamp_worker",
            )
            sql = STAMP_LEGACY_WORKER_STARTED_AT_BATCH_SQL.format(
                values_from=values_from
            )
            params["worker_started_at"] = worker_started_at
            stamped += await self._execute_returning_count(sql, params)
        return stamped

    async def _reclaim_stalled_worker_batch(
        self,
        rows: list[tuple[str, str | None, str]],
        *,
        error: str,
    ) -> int:
        reclaimed = 0
        for chunk in _chunked(rows, _RECLAIM_BATCH_CHUNK_SIZE):
            values_from, params = _build_values_from_clause(
                rows=chunk,
                fields=(
                    "directory",
                    "expected_claim_token",
                    "expected_worker_started_at",
                ),
                prefix="reclaim_worker",
            )
            sql = RECLAIM_STALLED_WORKER_IMPORT_BATCH_SQL.format(
                values_from=values_from
            )
            params["error"] = error
            reclaimed += await self._execute_returning_count(sql, params)
        return reclaimed

    async def reclaim_stale_queued_imports(self, *, older_than: timedelta) -> int:
        """Recover dispatched-but-not-started queued rows only.

        Two-tier automatic reclaim: unstarted rows use ``older_than`` (typically
        ``STALE_QUEUED_IMPORT_GRACE``); started rows are handled by
        :meth:`reclaim_stalled_worker_imports` with ``STALLED_WORKER_GRACE``.
        Legacy rows with missing/invalid ``queued_at`` are stamped once, then
        become eligible only after the normal grace interval.
        """
        cutoff = _utc_now() - older_than
        snapshot_result = await self.db.execute(text(SELECT_QUEUED_IMPORT_SNAPSHOT_SQL))

        stamp_rows: list[tuple[str, str | None]] = []
        reclaim_rows: list[tuple[str, str | None, str]] = []
        for row in snapshot_result:
            queued_at = row.queued_at
            if not _queued_at_valid(queued_at):
                stamp_rows.append((row.directory, queued_at))
                continue

            if not _queued_before(queued_at, cutoff):
                continue

            reclaim_rows.append((row.directory, row.claim_token, queued_at))

        if not stamp_rows and not reclaim_rows:
            return 0

        reclaimed = 0
        try:
            if stamp_rows:
                await self._stamp_legacy_queued_at_batch(
                    stamp_rows, queued_at=_utc_now().isoformat()
                )
            if reclaim_rows:
                reclaimed = await self._reclaim_stale_queued_batch(
                    reclaim_rows, error=_STALE_RECLAIM_ERROR
                )
            if reclaimed > 0:
                await self._reset_import_batch_if_idle_in_tx()
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

        from miramedia.imports.queue_hooks import schedule_scan_queue_sync

        for directory, _, _ in reclaim_rows:
            schedule_scan_queue_sync(directory)
        return reclaimed

    async def reclaim_stalled_worker_imports(self, *, older_than: timedelta) -> int:
        """Recover queued rows whose worker died after ``begin_manual_scan_worker``.

        Rows with missing/invalid ``worker_started_at`` are stamped once, then
        become eligible only after the normal grace interval.
        """
        now = _utc_now()
        started = (
            await self.db.execute(text(SELECT_STARTED_IMPORT_SNAPSHOT_SQL))
        ).all()
        # The lock check reads the disk, so it must not hold a transaction.
        await self.db.rollback()

        stamp_rows: list[tuple[str, str | None]] = []
        reclaim_rows: list[tuple[str, str | None, str]] = []
        for row in started:
            worker_started_at = row.worker_started_at
            if not _worker_started_at_valid(worker_started_at):
                stamp_rows.append((row.directory, worker_started_at))
                continue

            if not _worker_started_before(worker_started_at, now - older_than) and not (
                _worker_started_before(worker_started_at, now - DEAD_WORKER_GRACE)
                and await _worker_is_gone(row.directory)
            ):
                continue

            reclaim_rows.append((row.directory, row.claim_token, worker_started_at))

        if not stamp_rows and not reclaim_rows:
            return 0

        reclaimed = 0
        try:
            if stamp_rows:
                await self._stamp_legacy_worker_started_at_batch(
                    stamp_rows, worker_started_at=_utc_now().isoformat()
                )
            if reclaim_rows:
                reclaimed = await self._reclaim_stalled_worker_batch(
                    reclaim_rows, error=_STALLED_WORKER_ERROR
                )

            if reclaimed > 0:
                await self._reset_import_batch_if_idle_in_tx()
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

        from miramedia.imports.queue_hooks import schedule_scan_queue_sync

        for directory, _, _ in reclaim_rows:
            schedule_scan_queue_sync(directory)
        return reclaimed

    async def claim_scan_cache_row(
        self, directory: str, *, media_type: str
    ) -> ScanClaimOutcome:
        """Atomically claim one cached scan row for background import.

        Eligible rows transition ``pending``/``failed`` -> ``queued`` in a
        single conditional UPDATE matching directory, retryable status, and
        ``media_type_hint``. A fresh ``claim_token`` is stored with the row.
        The batch counter grows in the same transaction.
        """
        queued_at = _utc_now().isoformat()
        claim_token = str(uuid.uuid4())
        try:
            result = await self.db.execute(
                text(CLAIM_SCAN_CACHE_ROW_SQL),
                {
                    "directory": directory,
                    "queued_at": queued_at,
                    "media_type": media_type,
                    "claim_token": claim_token,
                },
            )
            if result.first() is None:
                await self.db.rollback()
                exists = await self.db.scalar(
                    select(ScanResultCache.directory).where(
                        ScanResultCache.directory == directory
                    )
                )
                if exists is None:
                    return ScanClaimOutcome(ScanClaimResult.not_found)
                return ScanClaimOutcome(ScanClaimResult.not_eligible)

            await self._bump_import_batch_total_in_tx(1)
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

        from miramedia.imports.queue_hooks import schedule_scan_queue_sync

        schedule_scan_queue_sync(directory)
        return ScanClaimOutcome(ScanClaimResult.claimed, claim_token=claim_token)

    async def compensate_scan_cache_claim(
        self, directory: str, *, claim_token: str, error: str
    ) -> bool:
        """Undo a queued claim when broker dispatch fails.

        Flips this exact row from ``queued`` to retryable ``failed`` when the
        claim token matches, decrements the batch total, and zeros the batch
        counter when no queued rows remain — all in one transaction.
        """
        try:
            result = await self.db.execute(
                text(COMPENSATE_SCAN_CACHE_CLAIM_SQL),
                {
                    "directory": directory,
                    "claim_token": claim_token,
                    "error": error,
                },
            )
            if result.first() is None:
                await self.db.rollback()
                return False
            await self._decrement_import_batch_total_in_tx(1)
            await self._reset_import_batch_if_idle_in_tx()
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

        from miramedia.imports.queue_hooks import schedule_scan_queue_sync

        schedule_scan_queue_sync(directory)
        return True

    async def begin_manual_scan_worker(
        self, directory: str, *, claim_token: str, media_type: str
    ) -> ScanWorkerBeginOutcome:
        """Atomically mark one queued manual resolve as worker-started.

        Only the first delivery with a matching claim token may proceed to
        filesystem mutation. Duplicate deliveries observe an existing
        ``worker_started_at`` and return without touching the row.
        """
        worker_started_at = _utc_now().isoformat()
        result = await self.db.execute(
            text(BEGIN_MANUAL_SCAN_WORKER_SQL),
            {
                "directory": directory,
                "claim_token": claim_token,
                "media_type": media_type,
                "worker_started_at": worker_started_at,
            },
        )
        if result.first() is not None:
            await self.db.commit()
            return ScanWorkerBeginOutcome(
                ScanWorkerBeginResult.started,
                worker_started_at=worker_started_at,
            )

        row = await self.get_scan_cache_entry(directory)
        if row is None:
            return ScanWorkerBeginOutcome(ScanWorkerBeginResult.stale)
        if (
            row.get("status") == "queued"
            and row.get("claim_token") == claim_token
            and row.get("media_type_hint") == media_type
            and row.get("worker_started_at") is not None
        ):
            return ScanWorkerBeginOutcome(ScanWorkerBeginResult.duplicate)
        return ScanWorkerBeginOutcome(ScanWorkerBeginResult.stale)

    async def complete_manual_scan_import(
        self,
        directory: str,
        *,
        claim_token: str,
        imported_name: str | None = None,
        imported_media_id: str | None = None,
        imported_media_type: str | None = None,
    ) -> bool:
        """Terminal imported write for a manual resolve, CAS on claim token."""
        try:
            result = await self.db.execute(
                text(COMPLETE_MANUAL_SCAN_IMPORT_SQL),
                {
                    "directory": directory,
                    "claim_token": claim_token,
                    "imported_name": imported_name,
                    "imported_media_id": imported_media_id,
                    "imported_media_type": imported_media_type,
                },
            )
            if result.first() is None:
                await self.db.rollback()
                return False
            await self._reset_import_batch_if_idle_in_tx()
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

        from miramedia.imports.queue_hooks import schedule_scan_queue_sync

        schedule_scan_queue_sync(directory)
        return True

    async def fail_manual_scan_import(
        self, directory: str, *, claim_token: str, error: str | None = None
    ) -> bool:
        """Terminal failed write for a manual resolve, CAS on claim token."""
        try:
            result = await self.db.execute(
                text(FAIL_MANUAL_SCAN_IMPORT_SQL),
                {
                    "directory": directory,
                    "claim_token": claim_token,
                    "error": error,
                },
            )
            if result.first() is None:
                await self.db.rollback()
                return False
            await self._reset_import_batch_if_idle_in_tx()
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

        from miramedia.imports.queue_hooks import schedule_scan_queue_sync

        schedule_scan_queue_sync(directory)
        return True

    async def mark_scan_cache_queued(self, directory: str) -> bool:
        """Deprecated alias for :meth:`claim_scan_cache_row`."""
        row = await self.get_scan_cache_entry(directory)
        media_type = (row or {}).get("media_type_hint")
        if not isinstance(media_type, str):
            return False
        outcome = await self.claim_scan_cache_row(directory, media_type=media_type)
        return outcome.result is ScanClaimResult.claimed

    async def mark_scan_cache_imported(
        self,
        directory: str,
        imported_name: str | None = None,
        imported_media_id: str | None = None,
        imported_media_type: str | None = None,
    ) -> bool:
        """Flip a cached scan row to status=imported (kept as a finished entry
        instead of being deleted). ``imported_media_id`` + ``imported_media_type``
        anchor the row to the library item so a later scan can tell whether the
        media still exists (and re-surface the dir if the user removed it)."""
        result = await self.db.execute(
            select(ScanResultCache).where(ScanResultCache.directory == directory)
        )
        row = result.scalar_one_or_none()
        if row is None:
            return False
        payload = dict(row.payload)
        payload["status"] = "imported"
        if imported_name:
            payload["imported_name"] = imported_name
        if imported_media_id:
            payload["imported_media_id"] = imported_media_id
        if imported_media_type:
            payload["imported_media_type"] = imported_media_type
        row.payload = payload  # reassign so SQLAlchemy flags the JSON dirty
        await self.db.commit()
        # Worker finished this row → reset the batch once nothing is queued.
        await self.reset_import_batch_if_idle()
        from miramedia.imports.queue_hooks import schedule_scan_queue_sync

        schedule_scan_queue_sync(directory)
        return True

    async def mark_scan_cache_failed(
        self, directory: str, error: str | None = None
    ) -> bool:
        """Flip a cached scan row to status=failed (kept visible as a
        needs-attention entry, never counted as finished)."""
        result = await self.db.execute(
            select(ScanResultCache).where(ScanResultCache.directory == directory)
        )
        row = result.scalar_one_or_none()
        if row is None:
            return False
        payload = dict(row.payload)
        payload["status"] = "failed"
        payload["import_error"] = error
        row.payload = payload
        await self.db.commit()
        # Worker finished this row (failure is terminal) → maybe reset batch.
        await self.reset_import_batch_if_idle()
        from miramedia.imports.queue_hooks import schedule_scan_queue_sync

        schedule_scan_queue_sync(directory)
        return True

    # ---- scan run singleton -----------------------------------------------

    async def get_scan_run(self) -> ScanRunStatus:
        row = await self.db.get(ScanRun, _SINGLETON_ID)
        if row is None:
            return ScanRunStatus()
        state = ScanRunState(row.state)
        last_error = row.last_error
        if state is ScanRunState.running and not _scan_run_is_live(row):
            state, last_error = ScanRunState.error, _SCAN_STOPPED_ERROR
        return ScanRunStatus(
            state=state,
            started_at=row.started_at,
            finished_at=row.finished_at,
            items_found=row.items_found,
            last_error=last_error,
        )

    async def reserve_scan_run(self) -> uuid.UUID | None:
        """Take the scan for a new run. Return ``None`` while another one lives."""
        row = await self._lock_scan_run()
        if row.state == ScanRunState.running.value and _scan_run_is_live(row):
            await self.db.rollback()
            return None
        token = uuid.uuid4()
        row.run_token = token
        row.state = ScanRunState.running.value
        row.started_at = _utc_now()
        row.heartbeat_at = None
        row.items_found = 0
        row.last_error = None
        await self.db.commit()
        return token

    async def touch_scan_run(self, token: uuid.UUID) -> bool:
        """Show that the run still works. Return false when it lost the scan."""
        row = await self._lock_scan_run()
        owned = row.run_token == token and row.state == ScanRunState.running.value
        if owned:
            row.heartbeat_at = _utc_now()
        await self.db.commit()
        return owned

    async def finish_scan_run(
        self,
        token: uuid.UUID,
        *,
        items_found: int | None = None,
        error: str | None = None,
    ) -> bool:
        """End the run, unless another run took the scan."""
        row = await self._lock_scan_run()
        owned = row.run_token == token and row.state == ScanRunState.running.value
        if owned:
            row.state = (ScanRunState.error if error else ScanRunState.done).value
            row.finished_at = _utc_now()
            row.last_error = error
            if items_found is not None:
                row.items_found = items_found
        await self.db.commit()
        return owned

    async def _lock_scan_run(self) -> ScanRun:
        await self.db.execute(
            insert(ScanRun)
            .values(id=_SINGLETON_ID, state=ScanRunState.idle.value, items_found=0)
            .on_conflict_do_nothing()
        )
        return await self.db.get_one(
            ScanRun, _SINGLETON_ID, with_for_update=True, populate_existing=True
        )

    # ---- ignored import paths ---------------------------------------------

    async def list_ignored_paths(self) -> list[str]:
        stmt = select(IgnoredImportPath.path)
        return list((await self.db.execute(stmt)).scalars().all())

    async def add_ignored_path(self, path: str) -> None:
        existing = (
            await self.db.execute(
                select(IgnoredImportPath).where(IgnoredImportPath.path == path)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return
        self.db.add(
            IgnoredImportPath(
                id=uuid.uuid4(),
                path=path,
                created_at=datetime.now(UTC).replace(tzinfo=None),
            )
        )
        await self.db.commit()

    async def list_ignored_path_rows(self) -> list[IgnoredImportPath]:
        stmt = select(IgnoredImportPath).order_by(IgnoredImportPath.created_at.desc())
        return list((await self.db.execute(stmt)).scalars().all())

    async def remove_ignored_path(self, ignored_id: uuid.UUID) -> bool:
        stmt = delete(IgnoredImportPath).where(IgnoredImportPath.id == ignored_id)
        result = await self.db.execute(stmt)
        await self.db.commit()
        return (result.rowcount or 0) > 0
