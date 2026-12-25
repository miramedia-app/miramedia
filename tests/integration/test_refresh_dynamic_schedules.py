"""PostgreSQL integration tests for config-driven task schedule refresh."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

import miramedia.task_runtime as task_runtime
from miramedia.scheduler import (
    get_dynamic_schedule_targets,
    refresh_dynamic_schedules,
    scheduled_crons,
)

pytestmark = pytest.mark.integration

_TASK_NAME = "miramedia.scheduler:scan_encode_queue_task"


@pytest.fixture
def task_db(integration_db_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Point the task runtime at the integration database; reset its client."""
    url = make_url(integration_db_url).set(drivername="postgresql")
    plain = url.render_as_string(hide_password=False)
    monkeypatch.setattr(task_runtime, "task_database_url", lambda: plain)
    task_runtime.close_task_client()
    task_runtime.ensure_task_schema()
    yield plain
    task_runtime.close_task_client()


def _schedules(url: str) -> dict[str, str]:
    engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT schedule_name, schedule FROM dbos.workflow_schedules")
            ).all()
    finally:
        engine.dispose()
    return {str(name): str(cron) for name, cron in rows}


def test_refresh_writes_every_scheduled_task(task_db: str) -> None:
    asyncio.run(refresh_dynamic_schedules())

    stored = _schedules(task_db)
    assert stored == scheduled_crons()
    assert stored[_TASK_NAME] == get_dynamic_schedule_targets()[_TASK_NAME]


def test_refresh_applies_config_change_and_drops_stale_schedules(
    task_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(refresh_dynamic_schedules())
    asyncio.run(
        task_runtime._get_client().apply_schedules_async(
            [
                {
                    "schedule_name": "miramedia.scheduler:removed_task",
                    "workflow_name": "miramedia.task_runtime:cron",
                    "schedule": "0 0 1 1 *",
                    "context": "miramedia.scheduler:removed_task",
                    "queue_name": "background",
                }
            ]
        )
    )

    changed = {**get_dynamic_schedule_targets(), _TASK_NAME: "0 */7 * * *"}
    monkeypatch.setattr(
        "miramedia.scheduler.get_dynamic_schedule_targets", lambda: changed
    )
    asyncio.run(refresh_dynamic_schedules())

    stored = _schedules(task_db)
    assert stored[_TASK_NAME] == "0 */7 * * *"
    assert "miramedia.scheduler:removed_task" not in stored


def test_two_processes_can_create_the_task_tables_together(
    task_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An API and a scheduler container start at the same time on a new database.

    DBOS builds indexes with ``CONCURRENTLY``. Such a build waits for a statement
    that waits for the lock of the first process, and then both wait forever.
    """
    monkeypatch.setattr(task_runtime, "TASK_SCHEMA", "dbos_start_test")
    drop = "DROP SCHEMA IF EXISTS dbos_start_test CASCADE"
    with psycopg.connect(task_db, autocommit=True) as conn:
        conn.execute(drop)
        starts = [
            threading.Thread(target=task_runtime.ensure_task_schema, daemon=True)
            for _ in range(2)
        ]
        for start in starts:
            start.start()
        deadline = time.monotonic() + 60
        for start in starts:
            start.join(max(0, deadline - time.monotonic()))
        assert not any(start.is_alive() for start in starts)
        conn.execute(drop)
