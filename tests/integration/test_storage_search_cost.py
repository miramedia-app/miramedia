"""Storage search cost gate G5 on disposable PostgreSQL."""

from __future__ import annotations

import json
import math
import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.movies.repository import MovieRepository
from miramedia.shows.repository import ShowRepository
from miramedia.storage.repository import StorageHealthRepository
from miramedia.storage.service import StorageHealthService
from tests.integration._db_url import (
    alembic_sync_url,
    assert_safe_integration_database,
    integration_database_url,
)
from tests.integration.storage_search_seed import (
    expected_g5_match_totals,
    isolated_storage_config,
    seed_generated,
)
from tests.pg_disposable import (
    DisposableDatabaseRejectedError,
    database_name_from_url,
    validate_disposable_database_name,
)

pytestmark = pytest.mark.integration

_CEILING_MS_1000 = 30.0
_CEILING_MS_10000 = 150.0
_SERVICE_CEILING_MS_10000 = 400.0
_MAX_RESPONSE_BYTES = 120_000
_MAX_SQL_STATEMENTS = 7
_SIZES = (0, 1, 50, 100, 101, 1000, 10000)
_EXPLAIN_WARMUP_RUNS = 2
_EXPLAIN_SAMPLE_RUNS = 18


@pytest.fixture(scope="session")
def integration_db_url() -> str:
    raw = os.environ.get("MIRAMEDIA_TEST_DATABASE_URL", "").strip()
    if not raw:
        pytest.fail(
            "storage search cost requires MIRAMEDIA_TEST_DATABASE_URL "
            "pointing at a disposable PostgreSQL 17 database"
        )
    try:
        validate_disposable_database_name(database_name_from_url(raw))
    except DisposableDatabaseRejectedError as exc:
        pytest.fail(str(exc))
    url = integration_database_url()
    assert_safe_integration_database(url)
    return url


@pytest.fixture
def sync_url(integration_db_url: str) -> str:
    return alembic_sync_url(integration_db_url)


def _evidence(record: dict) -> None:
    path = os.environ.get("MM691_METRICS_DIR")
    line = json.dumps(record, default=str)
    print(line)  # noqa: T201
    if path:
        out = Path(path)
        out.mkdir(parents=True, exist_ok=True)
        name = record.get("file", "metric.json")
        (out / name).write_text(line + "\n", encoding="utf-8")


def _service(db: AsyncSession, tmp_path: Path) -> StorageHealthService:
    cfg = isolated_storage_config(tmp_path)
    return StorageHealthService(
        db,
        show_repository=ShowRepository(db),
        movie_repository=MovieRepository(db),
        repository=StorageHealthRepository(db),
        config=cfg,
    )


class _StmtCapture:
    """Delegate session but record ORM execute() targets."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.statements: list[Any] = []

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        self.statements.append(statement)
        return await self._session.execute(statement, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)


def _capture_paginate_statement(
    run_async: Callable, db: AsyncSession, **kwargs: Any
) -> Any:
    capture = _StmtCapture(db)
    run_async(StorageHealthRepository(capture).paginate_keys(**kwargs))
    assert len(capture.statements) == 1
    return capture.statements[0]


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    rank = math.ceil(pct / 100 * len(ordered)) - 1
    return ordered[max(0, min(len(ordered) - 1, rank))]


def _explain_warm_p95_ms(sync_url: str, stmt: Any) -> tuple[float, Any]:
    from sqlalchemy import create_engine

    compiled = stmt.compile(
        dialect=postgresql.dialect(),
        compile_kwargs={"literal_binds": True},
    )
    explain_sql = f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {compiled}"
    engine = create_engine(sync_url)
    warm_runs: list[float] = []
    plan: Any = None
    try:
        with engine.connect() as conn:
            for i in range(_EXPLAIN_WARMUP_RUNS + _EXPLAIN_SAMPLE_RUNS):
                plan = conn.execute(text(explain_sql)).scalar()
                ms = float(plan[0]["Execution Time"])
                if i < _EXPLAIN_WARMUP_RUNS:
                    continue
                warm_runs.append(ms)
    finally:
        engine.dispose()
    return _percentile(warm_runs, 95), plan


def _relation_scan_loops_all(plan: Any, relation: str) -> list[int]:
    """Collect Actual Loops for every scan node on ``relation`` in the plan tree."""

    loops: list[int] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        if node.get("Relation Name") == relation and "Actual Loops" in node:
            loops.append(int(node["Actual Loops"]))
        for key in ("Plans", "Inner Plans", "Outer Plans"):
            children = node.get(key)
            if not isinstance(children, list):
                continue
            for child in children:
                walk(child)

    if isinstance(plan, list) and plan:
        walk(plan[0].get("Plan", plan[0]))
    elif isinstance(plan, dict):
        walk(plan.get("Plan", plan))
    return loops


@pytest.fixture
def sql_counter(db: AsyncSession) -> Iterator[list[str]]:
    statements: list[str] = []
    engine = db.bind.sync_engine  # type: ignore[union-attr]

    def record(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool = False,
    ) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    yield statements
    event.remove(engine, "before_cursor_execute", record)


@pytest.mark.parametrize("size", _SIZES)
def test_g5_cost_ceiling(
    run_async: Callable,
    db: AsyncSession,
    sync_url: str,
    sql_counter: list[str],
    tmp_path: Path,
    size: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_async(seed_generated(db, size))
    svc = _service(db, tmp_path)
    scan_calls = {"count": 0}
    import miramedia.torrents.integrity as integrity_mod

    real_scan = integrity_mod.scan_directory_for_stem_prefixes

    def _counting_scan(*args: Any, **kwargs: Any) -> dict[str, Any]:
        scan_calls["count"] += 1
        return real_scan(*args, **kwargs)

    monkeypatch.setattr(
        integrity_mod, "scan_directory_for_stem_prefixes", _counting_scan
    )

    needles = {"broad": "title", "label": "s01e02", "none": None}
    for label, needle in needles.items():
        limit = 100 if size == 100 and label == "broad" else 50
        paginate_stmt = _capture_paginate_statement(
            run_async,
            db,
            offset=0,
            limit=limit,
            q=needle,
        )
        explain_ms, explain_plan = _explain_warm_p95_ms(sync_url, paginate_stmt)
        show_loops = _relation_scan_loops_all(explain_plan, "show")
        movie_loops = _relation_scan_loops_all(explain_plan, "movie")

        sql_counter.clear()
        scan_calls["count"] = 0
        started = time.perf_counter()
        page = run_async(
            svc.list_files(offset=0, limit=limit, q=needle),
        )
        service_ms = (time.perf_counter() - started) * 1000
        response_bytes = len(page.model_dump_json())

        assert len(sql_counter) <= _MAX_SQL_STATEMENTS, (
            f"{size}/{label}: {len(sql_counter)} SQL statements"
        )
        assert scan_calls["count"] <= limit
        assert len(page.items) <= limit

        record = {
            "file": f"{size}-{label}.json",
            "size": size,
            "needle": label,
            "limit": limit,
            "matched_total": page.total,
            "sql_statements": len(sql_counter),
            "directory_scans": scan_calls["count"],
            "response_bytes": response_bytes,
            "service_list_files_ms": round(service_ms, 2),
            "explain_p95_ms": round(explain_ms, 4),
            "explain_warm_samples": _EXPLAIN_SAMPLE_RUNS,
            "show_scan_loops": show_loops,
            "movie_scan_loops": movie_loops,
        }
        _evidence(record)

        expected_total = expected_g5_match_totals(size)[label]
        assert page.total == expected_total, record
        if size >= 1 and label == "label":
            assert expected_total > 0, record

        positive_show = [loops for loops in show_loops if loops > 0]
        positive_movie = [loops for loops in movie_loops if loops > 0]
        assert all(loops == 1 for loops in positive_show), record
        assert all(loops == 1 for loops in positive_movie), record
        if size >= 1 and label in ("broad", "label"):
            assert positive_show or positive_movie, record

        if size == 100 and label == "broad":
            assert response_bytes <= _MAX_RESPONSE_BYTES, record

        if size == 1000:
            assert explain_ms <= _CEILING_MS_1000, record
        elif size == 10000:
            assert explain_ms <= _CEILING_MS_10000, record
            assert service_ms <= _SERVICE_CEILING_MS_10000, record
