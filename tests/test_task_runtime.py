"""Tests for miramedia.task_runtime lifecycle."""

from __future__ import annotations

import asyncio
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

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


_job_starts: list[str] = []
_job_events: dict[str, asyncio.Event] = {}


async def _long_job() -> None:
    _job_starts.append("start")
    _job_events["started"].set()
    await _job_events["finish"].wait()
    _job_starts.append("done")


def test_a_stopped_leader_ends_its_jobs_and_the_next_one_runs_them_again() -> None:
    async def lead(db_path: Path, act) -> None:
        with _sqlite_task_runtime_patches(db_path):
            stop = asyncio.Event()
            runtime = asyncio.create_task(task_runtime.run_task_runtime(stop))
            await _wait_for_dbos_launch()
            await act()
            stop.set()
            await runtime

    job = task_runtime.task("background")(_long_job)

    async def run() -> None:
        _job_starts.clear()

        async def begin() -> None:
            _job_events.update(started=asyncio.Event(), finish=asyncio.Event())
            await DBOS.enqueue_workflow_async("background", job.workflow)
            await asyncio.wait_for(_job_events["started"].wait(), 20)

        async def recover() -> None:
            await asyncio.wait_for(_job_events["started"].wait(), 20)
            _job_events["finish"].set()
            for _ in range(100):
                if _job_starts[-1] == "done":
                    return
                await asyncio.sleep(0.05)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "dbos.sqlite"
            await lead(db_path, begin)
            assert not task_runtime._running_bodies
            assert _job_starts == ["start"]
            _job_events.update(started=asyncio.Event(), finish=asyncio.Event())
            await lead(db_path, recover)
        assert _job_starts == ["start", "start", "done"]

    try:
        asyncio.run(run())
    finally:
        DBOS.destroy()
        del task_runtime.TASKS[job.name]


def test_a_late_scheduled_run_gives_way_to_the_newer_one(monkeypatch) -> None:
    ran: list[str] = []

    async def child() -> None:
        ran.append("run")

    monkeypatch.setitem(
        task_runtime.TASKS, "sweep", MagicMock(workflow=child, lane="background")
    )
    client = MagicMock(list_workflows_async=AsyncMock(return_value=["newer"]))
    monkeypatch.setattr(task_runtime, "_get_client", lambda: client)
    cron = task_runtime._run_scheduled
    now = datetime.now(UTC)
    asyncio.run(cron(now, "sweep"))
    assert ran == []
    client.list_workflows_async.return_value = []
    asyncio.run(cron(now, "sweep"))
    assert ran == ["run"]


def test_a_lane_limit_that_is_not_a_number_uses_the_default(monkeypatch) -> None:
    monkeypatch.setenv("MIRAMEDIA_INTERACTIVE_TASK_LIMIT", "many")
    monkeypatch.setenv("MIRAMEDIA_BACKGROUND_TASK_LIMIT", "3")
    assert task_runtime.lane_limits() == {"interactive": 8, "background": 3}
