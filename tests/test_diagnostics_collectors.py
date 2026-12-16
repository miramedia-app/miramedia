"""DB-free diagnostics collectors: database snapshot and scheduled-task catalog."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest

from miramedia.database.config import DbConfig
from miramedia.diagnostics.database import (
    collect_pool_snapshots,
    get_database_diagnostics,
)
from miramedia.diagnostics.scheduler import (
    _collect_worker_health,
    _worker_health_from_rows,
    get_scheduler_diagnostics,
    task_display_name,
)
from miramedia.scheduler_worker_health import WorkerHealthRow
from tests.fakes.db import FakeDb


def _run(coro):
    return asyncio.run(coro)


@dataclass
class _Cfg:
    database: DbConfig


@dataclass
class _MappingResult:
    rows: list[dict[str, Any]]

    def mappings(self) -> _MappingResult:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self.rows


def _sql_text(stmt: object) -> str:
    raw = getattr(stmt, "text", None)
    return raw if isinstance(raw, str) else str(stmt)


STARTED_AT = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)

IDENTITY_ROW: dict[str, Any] = {
    "server_version": "17.4 (Debian)",
    "size_bytes": 4096,
    "max_connections": 100,
    "started_at": STARTED_AT,
}

CONNECTION_ROWS: list[dict[str, Any]] = [
    {"state": "active", "count": 3},
    {"state": "idle", "count": 7},
]

TABLE_ROWS: list[dict[str, Any]] = [
    {
        "name": "episode_file",
        "total_bytes": 1_048_576,
        "table_bytes": 786_432,
        "index_bytes": 262_144,
        "estimated_rows": 42,
    }
]


@dataclass
class _PopulatedFakeDb(FakeDb):
    """Returns PostgreSQL-shaped mapping rows for diagnostics catalog SQL."""

    identity: dict[str, Any] = field(default_factory=lambda: dict(IDENTITY_ROW))
    connections: list[dict[str, Any]] = field(
        default_factory=lambda: [dict(row) for row in CONNECTION_ROWS]
    )
    tables: list[dict[str, Any]] = field(
        default_factory=lambda: [dict(row) for row in TABLE_ROWS]
    )

    async def execute(
        self, stmt: object, *_args: object, **_kwargs: object
    ) -> _MappingResult:
        sql = _sql_text(stmt).lower()
        if "pg_stat_activity" in sql:
            return _MappingResult(self.connections)
        if "pg_class" in sql:
            return _MappingResult(self.tables)
        if "server_version" in sql:
            return _MappingResult([self.identity])
        return _MappingResult([])


class _FakePool:
    def status(self) -> str:
        return "Pool size: 5  Connections in pool: 4  Current Overflow: -1"

    def size(self) -> int:
        return 5

    def checkedout(self) -> int:
        return 1

    def overflow(self) -> int:
        return -1


class _FakeEngine:
    def __init__(self, pool: _FakePool | None = None) -> None:
        self.pool = pool if pool is not None else _FakePool()


def _install_fake_pools(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _FakeEngine()
    monkeypatch.setattr("miramedia.diagnostics.database.get_engine", lambda: engine)
    monkeypatch.setattr("miramedia.database.background_engine", engine)


def _pool_by_name(snapshots: list, name: str):
    return next(pool for pool in snapshots if pool.name == name)


def test_collect_pool_snapshots_reads_background_engine_assigned_after_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: module import must not capture a stale background_engine binding."""
    import miramedia.database as db_module

    monkeypatch.setattr(db_module, "background_engine", None)
    bg_pool = _FakePool()
    bg_pool.size = lambda: 99  # type: ignore[method-assign]
    bg_engine = _FakeEngine(bg_pool)
    monkeypatch.setattr(db_module, "background_engine", bg_engine)
    monkeypatch.setattr(
        "miramedia.diagnostics.database.get_engine", lambda: _FakeEngine()
    )

    snapshots = collect_pool_snapshots()
    names = {pool.name for pool in snapshots}
    assert "background" in names
    background = _pool_by_name(snapshots, "background")
    assert background.size == 99
    assert background.checked_out == 1
    assert background.overflow == -1


def test_collect_pool_snapshots_omits_background_when_none_before_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("miramedia.database.background_engine", None)
    monkeypatch.setattr(
        "miramedia.diagnostics.database.get_engine", lambda: _FakeEngine()
    )
    snapshots = collect_pool_snapshots()
    assert {pool.name for pool in snapshots} == {"request"}


def test_collect_pool_snapshots_omits_background_when_none_after_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("miramedia.database.background_engine", _FakeEngine())
    monkeypatch.setattr("miramedia.database.background_engine", None)
    monkeypatch.setattr(
        "miramedia.diagnostics.database.get_engine", lambda: _FakeEngine()
    )
    snapshots = collect_pool_snapshots()
    assert "background" not in {pool.name for pool in snapshots}


def _secret_cfg() -> _Cfg:
    return _Cfg(
        database=DbConfig(
            host="db.internal",
            port=5433,
            user="mira",
            password="super-secret",
            dbname="mira_prod",
        )
    )


def test_task_display_name_strips_module_and_suffix() -> None:
    assert (
        task_display_name("miramedia.scheduler:verify_imported_files_task")
        == "verify imported files"
    )


def test_database_snapshot_uses_config_and_omits_secret() -> None:
    cfg = _secret_cfg()
    snap = _run(get_database_diagnostics(FakeDb(), config=cfg))  # type: ignore[arg-type]
    assert snap.host == "db.internal"
    assert snap.port == 5433
    assert snap.user == "mira"
    assert snap.name == "mira_prod"
    dumped = snap.model_dump()
    assert "password" not in dumped
    assert "super-secret" not in str(dumped)


def test_database_snapshot_maps_postgresql_identity_connections_and_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_pools(monkeypatch)
    snap = _run(
        get_database_diagnostics(_PopulatedFakeDb(), config=_secret_cfg())  # type: ignore[arg-type]
    )
    assert snap.server_version == "17.4 (Debian)"
    assert snap.size_bytes == 4096
    assert snap.max_connections == 100
    assert snap.started_at == STARTED_AT
    assert [(row.state, row.count) for row in snap.connections] == [
        ("active", 3),
        ("idle", 7),
    ]
    assert len(snap.largest_tables) == 1
    table = snap.largest_tables[0]
    assert table.name == "episode_file"
    assert table.total_bytes == 1_048_576
    assert table.table_bytes == 786_432
    assert table.index_bytes == 262_144
    assert table.estimated_rows == 42
    assert {pool.name for pool in snap.pools} == {"request", "background"}
    request = next(pool for pool in snap.pools if pool.name == "request")
    assert request.size == 5
    assert request.checked_out == 1
    assert request.overflow == -1
    assert "Pool size: 5" in request.status
    dumped = snap.model_dump()
    assert "password" not in dumped
    snapshot = str(dumped)
    assert "super-secret" not in snapshot
    assert "password" not in snapshot


def test_collect_worker_health_empty_table_uses_clock() -> None:
    clock = datetime(2026, 2, 1, 9, 0, tzinfo=UTC)

    async def _fake_rows(_db: object) -> tuple[list, None]:
        return [], None

    async def _fake_clock(_db: object) -> datetime:
        return clock

    async def _run() -> None:
        from unittest.mock import patch

        with (
            patch(
                "miramedia.diagnostics.scheduler.read_worker_health_rows",
                _fake_rows,
            ),
            patch(
                "miramedia.diagnostics.scheduler.read_worker_health_db_now",
                _fake_clock,
            ),
        ):
            report = await _collect_worker_health(FakeDb())  # type: ignore[arg-type]
        assert report.status == "ok"
        assert report.published is False
        assert report.db_now == clock
        assert report.workers is not None
        assert len(report.workers) == 3

    asyncio.run(_run())


def test_collect_worker_health_empty_table_unknown_when_clock_fails() -> None:
    async def _fake_rows(_db: object) -> tuple[list, None]:
        return [], None

    async def _fake_clock(_db: object) -> None:
        return None

    async def _run() -> None:
        from unittest.mock import patch

        with (
            patch(
                "miramedia.diagnostics.scheduler.read_worker_health_rows",
                _fake_rows,
            ),
            patch(
                "miramedia.diagnostics.scheduler.read_worker_health_db_now",
                _fake_clock,
            ),
        ):
            report = await _collect_worker_health(FakeDb())  # type: ignore[arg-type]
        assert report.status == "unknown"
        assert report.workers is None
        assert report.published is None
        assert report.db_now is None

    asyncio.run(_run())


def test_worker_health_empty_read_is_not_failed() -> None:
    observed = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    now = observed
    report = _worker_health_from_rows([], now)
    assert report.status == "ok"
    assert report.published is False
    assert report.workers is not None
    assert len(report.workers) == 3
    assert all(worker.state == "unknown" for worker in report.workers)


def test_worker_health_failed_read_is_unknown() -> None:
    report = _worker_health_from_rows(None, None)
    assert report.status == "unknown"
    assert report.workers is None


def test_worker_health_stale_boundary() -> None:
    observed = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    now = observed + __import__("datetime").timedelta(seconds=45, milliseconds=100)
    row = WorkerHealthRow(
        role="tasks",
        phase="running",
        owner_epoch=1,
        observed_at=observed,
        error_class=None,
        stop_reason=None,
    )
    report = _worker_health_from_rows([row], now)
    assert report.workers is not None
    tasks = next(worker for worker in report.workers if worker.role == "tasks")
    assert tasks.state == "stale"
    assert tasks.age_seconds == 45


def test_scheduler_catalog_includes_cron_tasks_without_db_rows() -> None:
    snap = _run(get_scheduler_diagnostics(FakeDb()))  # type: ignore[arg-type]
    assert snap.worker_health.status == "unknown"
    assert snap.worker_health.workers is None
    names = {task.task_name for task in snap.tasks}
    assert "miramedia.scheduler:verify_imported_files_task" in names
    assert "miramedia.scheduler:cleanup_old_logs_task" in names
    assert "miramedia.scheduler:add_show_task" not in names
    assert snap.schedules_loaded is False
    assert snap.queue_background is None
    verify = next(
        task
        for task in snap.tasks
        if task.task_name.endswith("verify_imported_files_task")
    )
    assert verify.cron
    assert verify.broker == "background"
    assert verify.queued is None
    assert snap.generated_at.tzinfo is UTC
    assert isinstance(snap.generated_at, datetime)
