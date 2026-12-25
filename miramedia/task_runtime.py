"""Durable background tasks on DBOS (Postgres-backed queues and schedules).

Every task is a DBOS workflow named ``<module>:<function>`` that runs the task
body as one step. Jobs live in the ``dbos`` schema, so a job enqueued while no
worker runs, a delayed job, and a job interrupted by a crash all run when the
scheduler leader starts. A crashed job runs again from the start, so task
bodies must be safe to repeat.

Only the scheduler leader launches DBOS and executes jobs; every process
enqueues through a ``DBOSClient``. Cron schedules are rows in the ``dbos``
schema, rewritten from config on leader start and after each settings save.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from types import FunctionType
from typing import Any, Literal

from dbos import DBOS, DBOSClient, DBOSConfig, DBOSPortableJSONSerializer

from miramedia.advisory_locks import TASK_SCHEMA_LOCK_KEY
from miramedia.owned_tasks import wait_owned

log = logging.getLogger(__name__)

TaskLane = Literal["interactive", "background"]
LANES: tuple[TaskLane, ...] = ("interactive", "background")

# Recorded on every job. Jobs of another version are not run by this process,
# so change this only when a task's arguments change, and keep old jobs
# runnable: ``start_task_runtime`` moves unfinished jobs to this version.
TASK_RUNTIME_VERSION = "miramedia-tasks-1"
TASK_SCHEMA = "dbos"
_APP_NAME = "miramedia"
_CRON_WORKFLOW = "miramedia.task_runtime:cron"
# Serialize schema creation between the API and scheduler processes.
_SERIALIZER = DBOSPortableJSONSerializer()
# Finished job rows are deleted after this many days.
TASK_RUN_RETENTION_DAYS = 7
# A job interrupted this many times (for example by a crash it causes) is
# marked failed instead of crashing the leader on every restart.
MAX_RECOVERY_ATTEMPTS = 3


@dataclass(eq=False)
class TaskSpec:
    """A registered task: its workflow name, lane, and DBOS workflow."""

    name: str
    lane: TaskLane
    workflow: Callable[..., Awaitable[None]]
    fn: Callable[..., Awaitable[None]]

    async def __call__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        """Run the task body now, in this process, without the queue."""
        await self.fn(*args, **kwargs)

    async def enqueue(self, *args: Any, **kwargs: Any) -> str:  # noqa: ANN401
        """Queue one run on this task's lane; return the job id.

        Arguments must be JSON values; they are stored with the job.
        """
        return await enqueue_task(self.name, self.lane, *args, **kwargs)

    async def enqueue_once(self, delay_seconds: float) -> None:
        """Queue one run after a delay. Do nothing while such a run waits or runs."""
        await _get_client().enqueue_async(
            {
                "workflow_name": self.name,
                "queue_name": self.lane,
                "app_version": TASK_RUNTIME_VERSION,
                "delay_seconds": delay_seconds,
                "deduplication_id": self.name,
                "duplication_policy": "return-existing",
            }
        )


TASKS: dict[str, TaskSpec] = {}

# Task bodies that run on this event loop now. DBOS does not stop them.
_running_bodies: set[asyncio.Task[Any]] = set()
_stopping = False
_BODY_STOP_SECONDS = 5.0


def task(lane: TaskLane) -> Callable[[FunctionType], TaskSpec]:
    """Register an async function as a durable task on ``lane``."""

    def register(fn: FunctionType) -> TaskSpec:
        name = f"{fn.__module__}:{fn.__name__}"
        if name in TASKS:
            msg = f"task {name} is already registered"
            raise ValueError(msg)

        @DBOS.step(name=f"{name}.run")
        async def run(*args: Any, **kwargs: Any) -> None:  # noqa: ANN401
            if _stopping:
                # DBOS does not record a cancelled job, so the next leader runs it.
                raise asyncio.CancelledError
            body = asyncio.create_task(fn(*args, **kwargs), name=name)
            _running_bodies.add(body)
            body.add_done_callback(_running_bodies.discard)
            await body

        @DBOS.workflow(name=name, max_recovery_attempts=MAX_RECOVERY_ATTEMPTS)
        async def workflow(*args: Any, **kwargs: Any) -> None:  # noqa: ANN401
            await run(*args, **kwargs)

        spec = TaskSpec(name=name, lane=lane, workflow=workflow, fn=fn)
        TASKS[name] = spec
        return spec

    return register


@DBOS.workflow(name=_CRON_WORKFLOW, max_recovery_attempts=MAX_RECOVERY_ATTEMPTS)
async def _cron(scheduled_time: datetime, task_name: str) -> None:
    """Run one scheduled task as a child workflow, recorded under its own name."""
    await _run_scheduled(scheduled_time, task_name)


async def _run_scheduled(scheduled_time: datetime, task_name: str) -> None:
    spec = TASKS.get(task_name)
    if spec is None:
        log.warning(
            "Scheduled run for unknown task %s at %s", task_name, scheduled_time
        )
        return
    if await _newer_run_waits(task_name):
        # The lane was full, so runs of a short schedule collected in the queue.
        log.debug("Skipping the late run of %s for %s", task_name, scheduled_time)
        return
    await spec.workflow()


async def _newer_run_waits(task_name: str) -> bool:
    waiting = await _get_client().list_workflows_async(
        status=["ENQUEUED"],
        name=_CRON_WORKFLOW,
        schedule_name=task_name,
        limit=1,
        load_input=False,
        load_output=False,
    )
    return bool(waiting)


# --------------------------------------------------------------------------
# Connection and schema
# --------------------------------------------------------------------------


def task_database_url() -> str:
    """psycopg URL of the app database; DBOS keeps its tables in ``dbos``."""
    from miramedia.config import MiraMediaConfig
    from miramedia.database import render_db_url

    db = MiraMediaConfig().database
    return render_db_url(
        db.user, db.password, db.host, db.port, db.dbname, driver="psycopg_plain"
    )


def ensure_task_schema() -> None:
    """Create or upgrade the ``dbos`` schema. Idempotent; blocks."""
    import psycopg

    url = task_database_url()
    with psycopg.connect(url, autocommit=True) as conn:
        # Do not wait inside PostgreSQL. DBOS creates indexes with CONCURRENTLY, and
        # that waits for each running statement, also for one that waits for the lock.
        # The two processes would then wait for each other without an end.
        while not conn.execute(
            "SELECT pg_try_advisory_lock(%s)", (TASK_SCHEMA_LOCK_KEY,)
        ).fetchone()[0]:  # ty: ignore[not-subscriptable]
            time.sleep(0.5)
        try:
            DBOS.migrate(url, schema=TASK_SCHEMA)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (TASK_SCHEMA_LOCK_KEY,))


_client: DBOSClient | None = None


def _get_client() -> DBOSClient:
    global _client
    if _client is None:
        _client = DBOSClient(
            system_database_url=task_database_url(),
            dbos_system_schema=TASK_SCHEMA,
            serializer=_SERIALIZER,
            application_name=_APP_NAME,
        )
    return _client


def close_task_client() -> None:
    global _client
    if _client is not None:
        _client.destroy()
        _client = None


async def enqueue_task(
    name: str,
    lane: TaskLane,
    *args: Any,  # noqa: ANN401
    **kwargs: Any,  # noqa: ANN401
) -> str:
    handle = await _get_client().enqueue_async(
        {
            "workflow_name": name,
            "queue_name": lane,
            "app_version": TASK_RUNTIME_VERSION,
        },
        *args,
        **kwargs,
    )
    return handle.get_workflow_id()


_PURGE_BATCH = 500


async def purge_finished_task_runs(
    older_than_days: int = TASK_RUN_RETENTION_DAYS,
) -> int:
    """Delete the rows of jobs that ended before the cutoff."""
    from datetime import timedelta

    cutoff = (datetime.now(UTC) - timedelta(days=older_than_days)).isoformat()
    client = _get_client()
    deleted = 0
    while True:
        batch = await client.list_workflows_async(
            status=["SUCCESS", "ERROR", "CANCELLED"],
            completed_before=cutoff,
            limit=_PURGE_BATCH,
            load_input=False,
            load_output=False,
        ) or await client.list_workflows_async(
            # DBOS records no end time for these, so the start time counts.
            status=["MAX_RECOVERY_ATTEMPTS_EXCEEDED"],
            end_time=cutoff,
            limit=_PURGE_BATCH,
            load_input=False,
            load_output=False,
        )
        if not batch:
            return deleted
        await client.delete_workflows_async(
            [w.workflow_id for w in batch], delete_children=True
        )
        deleted += len(batch)


# --------------------------------------------------------------------------
# Schedules
# --------------------------------------------------------------------------


def desired_schedules() -> dict[str, str]:
    """Map of task name -> cron, from the task catalog and current config."""
    from miramedia.scheduler import scheduled_crons

    return scheduled_crons()


async def sync_schedules() -> None:
    """Rewrite the schedule rows to match ``desired_schedules()``.

    Removes schedules for tasks that are no longer scheduled. Safe to call
    from any process.
    """
    wanted = desired_schedules()
    client = _get_client()
    await client.apply_schedules_async(
        [
            {
                "schedule_name": name,
                "workflow_name": _CRON_WORKFLOW,
                "schedule": cron,
                "context": name,
                "queue_name": TASKS[name].lane,
            }
            for name, cron in wanted.items()
        ]
    )
    for schedule in await client.list_schedules_async():
        if schedule["schedule_name"] not in wanted:
            await client.delete_schedule_async(schedule["schedule_name"])


# --------------------------------------------------------------------------
# Leader runtime
# --------------------------------------------------------------------------


def _limit(name: str, default: int) -> int:
    raw = os.getenv(name) or str(default)
    try:
        return max(1, int(raw))
    except ValueError:
        log.warning("%s=%r is not a number; using %d", name, raw, default)
        return default


def lane_limits() -> dict[TaskLane, int]:
    """Concurrent jobs per lane.

    ``MIRAMEDIA_INTERACTIVE_TASK_LIMIT`` / ``MIRAMEDIA_BACKGROUND_TASK_LIMIT``
    win; the legacy ``MIRAMEDIA_RECEIVER_MAX_TASKS`` is split 80/20; the
    default is 8 interactive and 2 background.
    """
    interactive_env = os.getenv("MIRAMEDIA_INTERACTIVE_TASK_LIMIT")
    background_env = os.getenv("MIRAMEDIA_BACKGROUND_TASK_LIMIT")
    legacy_total = os.getenv("MIRAMEDIA_RECEIVER_MAX_TASKS")
    if interactive_env is not None or background_env is not None:
        return {
            "interactive": _limit("MIRAMEDIA_INTERACTIVE_TASK_LIMIT", 8),
            "background": _limit("MIRAMEDIA_BACKGROUND_TASK_LIMIT", 2),
        }
    if legacy_total is not None:
        total = max(2, _limit("MIRAMEDIA_RECEIVER_MAX_TASKS", 10))
        interactive = max(1, round(total * 0.8))
        return {"interactive": interactive, "background": max(1, total - interactive)}
    return {"interactive": 8, "background": 2}


def _dbos_config() -> DBOSConfig:
    return DBOSConfig(
        name=_APP_NAME,
        system_database_url=task_database_url(),
        dbos_system_schema=TASK_SCHEMA,
        application_version=TASK_RUNTIME_VERSION,
        serializer=_SERIALIZER,
        run_migrations=False,
        log_level="WARNING",
    )


async def _adopt_old_version_jobs() -> None:
    """Move unfinished jobs of an earlier version to this version.

    DBOS runs only jobs of its own version; without this, jobs queued or
    interrupted before an upgrade would never run.
    """
    old = [
        w
        for w in await DBOS.list_workflows_async(
            status=["PENDING", "ENQUEUED", "DELAYED"],
            load_input=False,
            load_output=False,
        )
        if w.app_version != TASK_RUNTIME_VERSION
    ]
    for workflow in old:
        # The schedule starts the task of an old cron job again.
        if workflow.name != _CRON_WORKFLOW:
            await DBOS.fork_workflow_async(
                workflow.workflow_id, 1, application_version=TASK_RUNTIME_VERSION
            )
        await DBOS.cancel_workflow_async(workflow.workflow_id)
    if old:
        log.info("Moved %d unfinished task(s) to %s", len(old), TASK_RUNTIME_VERSION)


_POST_DBOS_EXECUTOR_PREFIX = "miramedia-post-dbos"


def restore_loop_default_executor_after_dbos() -> None:
    """Install a fresh default executor after ``DBOS.destroy()``.

    DBOS sets the loop default to a ``_SharedExecutor`` that forwards to its
    own pool; ``destroy()`` shuts that pool down, so later ``asyncio.to_thread``
    calls in the same lifespan must get a new executor.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.set_default_executor(
        ThreadPoolExecutor(thread_name_prefix=_POST_DBOS_EXECUTOR_PREFIX)
    )


async def _stop_running_bodies() -> None:
    """Cancel the task bodies, so that a new leader does not run them twice."""
    bodies = set(_running_bodies)
    for body in bodies:
        body.cancel()
    if not bodies:
        return
    _done, late = await asyncio.wait(bodies, timeout=_BODY_STOP_SECONDS)
    if late:
        log.warning(
            "Tasks still at work after the stop: %s",
            ", ".join(sorted(body.get_name() for body in late)),
        )


async def _stop_dbos() -> None:
    """Stop the jobs, then DBOS. Its stop can block, so it has its own thread."""
    await _stop_running_bodies()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dbos-destroy")
    try:
        await asyncio.get_running_loop().run_in_executor(executor, DBOS.destroy)
    finally:
        executor.shutdown(wait=False)
        restore_loop_default_executor_after_dbos()


async def run_task_runtime(stop: asyncio.Event) -> None:
    """Execute queued and scheduled tasks until ``stop`` is set.

    Launches DBOS in this process, which also re-runs jobs interrupted by a
    crash. Call only while holding scheduler leadership.
    """
    global _stopping
    _stopping = False
    await asyncio.to_thread(ensure_task_schema)
    DBOS(config=_dbos_config())
    try:
        DBOS.launch()
        limits = lane_limits()
        for lane in LANES:
            await DBOS.register_queue_async(lane, worker_concurrency=limits[lane])
        log.info(
            "Task lanes: interactive=%d background=%d",
            limits["interactive"],
            limits["background"],
        )
        await _adopt_old_version_jobs()
        await sync_schedules()
        await stop.wait()
    finally:
        # Jobs still running are interrupted and re-run by the next leader.
        _stopping = True
        await wait_owned(asyncio.create_task(_stop_dbos()))
