"""Tests for miramedia.task_runtime lifecycle."""

from __future__ import annotations

import asyncio
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from dbos import DBOS, DBOSConfig, DBOSPortableJSONSerializer

import miramedia.task_runtime as task_runtime


def _sqlite_dbos_config(db_path: Path) -> DBOSConfig:
    return DBOSConfig(
        name="miramedia-test",
        system_database_url=f"sqlite:///{db_path}",
        dbos_system_schema="dbos",
        application_version="miramedia-test-runtime",
        serializer=DBOSPortableJSONSerializer(),
        run_migrations=True,
    )


@contextmanager
def _sqlite_task_runtime_patches(db_path: Path):
    with (
        patch.object(task_runtime, "ensure_task_schema", lambda: None),
        patch.object(
            task_runtime, "_dbos_config", lambda: _sqlite_dbos_config(db_path)
        ),
        patch.object(task_runtime, "_adopt_old_version_jobs", AsyncMock()),
        patch.object(task_runtime, "sync_schedules", AsyncMock()),
    ):
        yield


async def _wait_for_dbos_launch() -> None:
    for _ in range(100):
        from dbos._dbos import _dbos_global_instance

        if _dbos_global_instance is not None and _dbos_global_instance._launched:
            return
        await asyncio.sleep(0.05)
    msg = "DBOS did not launch"
    raise AssertionError(msg)


async def _run_task_runtime_until_stopped() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "dbos.sqlite"
        with _sqlite_task_runtime_patches(db_path):
            stop = asyncio.Event()
            task = asyncio.create_task(task_runtime.run_task_runtime(stop))
            await _wait_for_dbos_launch()
            stop.set()
            await task


def test_to_thread_after_run_task_runtime_teardown() -> None:
    async def run() -> None:
        await _run_task_runtime_until_stopped()
        result = await asyncio.to_thread(sorted, [3, 1, 2])
        assert result == [1, 2, 3]

    try:
        asyncio.run(run())
    finally:
        DBOS.destroy(destroy_registry=True)


def test_run_task_runtime_without_executor_restore_breaks_to_thread() -> None:
    async def run() -> None:
        with patch.object(
            task_runtime, "restore_loop_default_executor_after_dbos", lambda: None
        ):
            await _run_task_runtime_until_stopped()
            with pytest.raises(RuntimeError, match="cannot schedule new futures"):
                await asyncio.to_thread(sorted, [3, 1, 2])

    try:
        asyncio.run(run())
    finally:
        DBOS.destroy(destroy_registry=True)
