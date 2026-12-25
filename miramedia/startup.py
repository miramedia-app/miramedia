"""Lifespan startup phases extracted from main.py."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from miramedia.config import MiraMediaConfig
from miramedia.database import init_engine
from miramedia.logging import attach_db_handler
from miramedia.owned_tasks import settle_owned, wait_owned
from miramedia.scheduler import (
    import_all_movie_torrents_task,
    import_all_show_torrents_task,
    update_all_movies_metadata_task,
    update_all_shows_metadata_task,
)
from miramedia.task_runtime import run_task_runtime

if TYPE_CHECKING:
    pass

log = logging.getLogger(__name__)
config = MiraMediaConfig()

# Strong references to fire-and-forget startup tasks. asyncio holds only a
# weak reference to the task, so without this the task could be GC'd before
# it finishes. add_done_callback(discard) drops the reference once it's done.
_startup_tasks: set[asyncio.Task] = set()


@dataclass
class SchedulerContext:
    task_runtime_stop: asyncio.Event | None = None
    task_runtime_task: asyncio.Task | None = None
    startup_kick_task: asyncio.Task | None = None
    encode_worker_task: asyncio.Task | None = None
    encode_worker_stop: asyncio.Event | None = None
    encode_preview_worker_task: asyncio.Task | None = None
    encode_preview_worker_stop: asyncio.Event | None = None
    scheduler_leader_conn = None
    scheduler_leadership: object | None = None
    leadership_monitor_task: asyncio.Task | None = None
    supervisor_task: asyncio.Task | None = None
    _scheduler_stopped: bool = field(default=False, repr=False, compare=False)
    _scheduler_stopping: bool = field(default=False, repr=False, compare=False)
    _scheduler_workers_shutdown: bool = field(default=False, repr=False, compare=False)
    _workers_shutdown_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock, repr=False, compare=False
    )
    _workers_shutdown_task: asyncio.Task | None = field(
        default=None, repr=False, compare=False
    )
    _shutdown_awaiters: set[asyncio.Task] = field(
        default_factory=set, repr=False, compare=False
    )
    _shutdown_participants: set[asyncio.Task] = field(
        default_factory=set, repr=False, compare=False
    )
    _shutdown_callers_idle: asyncio.Event | None = field(
        default=None, repr=False, compare=False
    )
    _shutdown_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock, repr=False, compare=False
    )
    _shutdown_complete: bool = field(default=False, repr=False, compare=False)
    _shutdown_in_progress: bool = field(default=False, repr=False, compare=False)
    _shutdown_finished: asyncio.Event | None = field(
        default=None, repr=False, compare=False
    )
    health_candidate_token: UUID | None = None
    health_token: UUID | None = None
    health_epoch: int | None = None
    health_heartbeats_enabled: bool = False
    health_publisher_task: asyncio.Task | None = None
    health_failed_role: str | None = None
    health_failed_error_class: str | None = None
    health_stop_reason: str | None = None
    health_started_roles: set[str] = field(default_factory=set)
    # Tries again to become the leader. It belongs to the process, not to one run.
    standby_task: asyncio.Task | None = None

    _PROCESS_FIELDS = (
        "standby_task",
        "_shutdown_lock",
        "_shutdown_complete",
        "_shutdown_in_progress",
        "_shutdown_finished",
    )

    def start_new_run(self) -> None:
        """Forget the workers of the last leadership."""
        fresh = SchedulerContext()
        for name, value in vars(fresh).items():
            if name not in self._PROCESS_FIELDS:
                setattr(self, name, value)
        self.scheduler_leader_conn = None


def configure_threadpool() -> None:
    # Raise the anyio threadpool ceiling so sync FastAPI routes (which
    # block on psycopg DB calls) don't queue behind each other. Default is
    # ~40 — fine for a CRUD demo, too few when the dashboard fans out a
    # dozen queries in parallel against a busy library. Configurable via
    # MIRAMEDIA_THREADPOOL_SIZE for diagnosis.
    import anyio

    raw = os.getenv("MIRAMEDIA_THREADPOOL_SIZE", "200")
    try:
        threadpool_size = max(1, int(raw))
    except ValueError:
        log.warning("MIRAMEDIA_THREADPOOL_SIZE=%r is not a number; using 200", raw)
        threadpool_size = 200
    anyio.to_thread.current_default_thread_limiter().total_tokens = threadpool_size
    log.info("anyio threadpool size set to %d", threadpool_size)


async def start_postgres_event_bridge() -> bool:
    """Start the cross-worker NOTIFY bridge unless disabled or unavailable."""
    if os.getenv("MIRAMEDIA_EVENT_BRIDGE_DISABLED", "false").lower() == "true":
        return False
    try:
        from miramedia.database import render_db_url
        from miramedia.events.bus import get_event_bus

        await get_event_bus().start_postgres_bridge(
            render_db_url(
                config.database.user,
                config.database.password,
                config.database.host,
                config.database.port,
                config.database.dbname,
                driver="psycopg_plain",
            )
        )
    except Exception:
        log.exception("Failed to start Postgres event bridge; continuing local-only")
        return False
    else:
        return True


async def activate_committed_settings_runtime(
    overrides: dict,
    revision: int,
    *,
    apply_overrides: bool = True,
) -> asyncio.Task[None]:
    """Apply a committed snapshot, init auth, and start the revision subscriber."""
    from miramedia.settings.reload import (
        set_local_committed_revision,
        start_settings_revision_subscriber,
    )
    from miramedia.settings.service import apply_live_config_from_overrides

    if apply_overrides and overrides:
        apply_live_config_from_overrides(overrides)
        log.info(
            "Applied %d config override section(s) from database",
            len(overrides),
        )

    from miramedia.auth.runtime import initialize_auth_runtime

    await initialize_auth_runtime()
    from miramedia.notifications.provider_snapshot import (
        publish_provider_build_snapshot,
    )

    publish_provider_build_snapshot(revision)
    set_local_committed_revision(revision)
    subscriber_task = await start_settings_revision_subscriber()
    _startup_tasks.add(subscriber_task)
    subscriber_task.add_done_callback(_startup_tasks.discard)
    return subscriber_task


async def start_committed_settings_runtime() -> asyncio.Task[None]:
    """Load DB overrides and activate committed settings for this process."""
    from miramedia.database import SessionLocalBackground
    from miramedia.settings.repository import SettingsRepository

    assert SessionLocalBackground is not None  # noqa: S101 — invariant guard
    async with SessionLocalBackground() as db:
        overrides, revision = await SettingsRepository(db).get_overrides_with_revision()
    return await activate_committed_settings_runtime(overrides, revision)


async def start_notification_delivery_health() -> None:
    """Open this lifespan's delivery-health mailbox and publish revision 0 providers.

    Runs before persistence and settings apply. A later committed revision
    publishes a new provider tuple.
    """
    from miramedia.notifications.delivery_health import open_delivery_health_mailbox
    from miramedia.notifications.provider_snapshot import (
        publish_provider_build_snapshot,
    )

    await open_delivery_health_mailbox()
    publish_provider_build_snapshot(0)


async def shutdown_scheduler_settings_runtime(
    *,
    event_bridge_started: bool,
) -> None:
    """Close delivery health, then stop settings subscriber and Postgres bridge.

    Dedicated scheduler only. A caller cancellation saved while the health drain
    settles is re-raised after the subscriber and bridge stop.
    """
    from miramedia.notifications.delivery_health import close_delivery_health_mailbox
    from miramedia.settings.reload import stop_settings_revision_subscriber

    caller_cancelled = await close_delivery_health_mailbox()
    await stop_settings_revision_subscriber()
    if event_bridge_started:
        from miramedia.events.bus import get_event_bus

        await get_event_bus().stop_postgres_bridge()
    if caller_cancelled is not None:
        raise caller_cancelled


async def start_persistence() -> bool:
    init_engine(config.database)
    attach_db_handler()

    # Every process enqueues background tasks, so the task tables must exist
    # before the first request, also when the scheduler runs in another container.
    from miramedia.task_runtime import ensure_task_schema

    await asyncio.to_thread(ensure_task_schema)

    event_bridge_started = await start_postgres_event_bridge()

    # Pre-warm the request pool so the first concurrent burst of requests
    # doesn't pay TLS+startup latency on cold connections. We open a small
    # number in parallel and immediately release them back to the pool.
    from miramedia.database import SessionLocalBackground, get_engine

    async def _warm_pool(eng: AsyncEngine, count: int) -> None:
        async def _ping() -> None:
            try:
                async with eng.connect() as conn:
                    await conn.execute(text("SELECT 1"))
            except Exception:
                log.exception("pool warmup ping failed (non-fatal)")

        await asyncio.gather(*(_ping() for _ in range(count)))

    warm_target = min(int(os.getenv("MIRAMEDIA_DB_POOL_SIZE", "20")) // 2, 8)
    await _warm_pool(get_engine(), warm_target)

    # Coalesce all boot-time DB work into ONE background-pool session so we
    # don't open / close 5 separate request-pool connections sequentially.
    # Each step touches different tables but they don't interact, so order
    # is irrelevant.
    from miramedia.indexers.seed import seed_preloaded_sites
    from miramedia.movies.cleanup import cleanup_stale_movie_preferences
    from miramedia.settings.repository import SettingsRepository
    from miramedia.shows.cleanup import cleanup_stale_show_preferences

    assert SessionLocalBackground is not None  # noqa: S101 — invariant guard
    overrides: dict = {}
    revision = 0
    async with SessionLocalBackground() as db:
        await seed_preloaded_sites(db)
        overrides, revision = await SettingsRepository(db).get_overrides_with_revision()
        if overrides:
            from miramedia.settings.service import apply_live_config_from_overrides

            apply_live_config_from_overrides(overrides)
            log.info(
                "Applied %d config override section(s) from database",
                len(overrides),
            )
        await cleanup_stale_show_preferences(db, config)
        await cleanup_stale_movie_preferences(db, config)
        await db.commit()

    await activate_committed_settings_runtime(
        overrides, revision, apply_overrides=False
    )

    # config.misc.development is now final (config.toml + any DB override).
    # Force DEBUG end-to-end so the toggle actually surfaces debug logs —
    # otherwise the root logger stays at MIRAMEDIA_LOG_LEVEL (INFO) and drops
    # DEBUG records before any handler, including the DB log handler, sees them.
    from miramedia.logging import apply_development_log_level

    apply_development_log_level(config.misc.development)
    if config.misc.development:
        log.info("Development mode: log level forced to DEBUG")

    # Deprecated admin_emails → migrate any matching users to is_superuser=True at startup
    from miramedia.auth.users import migrate_admin_emails_to_superuser_flag

    try:
        await migrate_admin_emails_to_superuser_flag()
    except Exception:
        log.exception("Failed to migrate admin_emails to user.is_superuser")

    return event_bridge_started


def start_library_watcher() -> None:
    if os.getenv("MIRAMEDIA_LIBRARY_WATCHER", "false").lower() == "true":
        from miramedia.library_watcher import run_library_watcher

        _watcher_task = asyncio.create_task(run_library_watcher())
        _startup_tasks.add(_watcher_task)
        _watcher_task.add_done_callback(_startup_tasks.discard)


def schedule_import_queue_warmup() -> None:
    async def _warm_import_queue() -> None:
        await asyncio.sleep(10)
        try:
            from miramedia.background_services import (
                bg_movie_service,
                bg_show_service,
                bg_torrent_service,
            )
            from miramedia.database import SessionLocalBackground
            from miramedia.imports.queue.sync import rebuild_import_queue
            from miramedia.imports.repository import (
                STALE_QUEUED_IMPORT_GRACE,
                STALLED_WORKER_GRACE,
                ImportsRepository,
            )
            from miramedia.imports.service import ImportsService

            assert SessionLocalBackground is not None  # noqa: S101 — invariant guard
            async with SessionLocalBackground() as db:
                async with bg_torrent_service() as torrent_service:
                    async with bg_show_service() as show_service:
                        async with bg_movie_service() as movie_service:
                            service = ImportsService(
                                repository=ImportsRepository(db),
                                torrent_service=torrent_service,
                                show_service=show_service,
                                movie_service=movie_service,
                            )
                            repo = service.repository
                            reclaimed = await repo.reclaim_stale_queued_imports(
                                older_than=STALE_QUEUED_IMPORT_GRACE
                            )
                            stalled = await repo.reclaim_stalled_worker_imports(
                                older_than=STALLED_WORKER_GRACE
                            )
                            if reclaimed:
                                log.info(
                                    "Reclaimed %d orphaned queued import(s) on startup",
                                    reclaimed,
                                )
                            if stalled:
                                log.info(
                                    "Reclaimed %d stalled import worker row(s) on startup",
                                    stalled,
                                )
                            await rebuild_import_queue(db, service)
        except Exception:
            log.exception("Import queue warm-up failed (non-fatal)")

    _warm_queue_task = asyncio.create_task(_warm_import_queue())
    _startup_tasks.add(_warm_queue_task)
    _warm_queue_task.add_done_callback(_startup_tasks.discard)


def is_scheduler_disabled() -> bool:
    # With uvicorn --workers N this lifespan runs once per child process.
    # Set MIRAMEDIA_SCHEDULER_DISABLED=true on API workers when a dedicated
    # scheduler container owns the task runtime; otherwise every worker
    # competes for the scheduler lock and only one runs tasks. The
    # line below appears once per worker so duplicate-spawn regressions
    # surface in logs.
    scheduler_disabled = (
        os.getenv("MIRAMEDIA_SCHEDULER_DISABLED", "false").lower() == "true"
    )
    log.info(
        "MIRAMEDIA_WEB_WORKERS=%s, scheduler %s",
        os.getenv("MIRAMEDIA_WEB_WORKERS", "1"),
        "DISABLED" if scheduler_disabled else "enabled",
    )
    return scheduler_disabled


async def start_native_torrent_client() -> None:
    if config.torrents.native.enabled:
        from miramedia.torrents.backends.native import NativeDownloadClient

        try:
            native_client = NativeDownloadClient()
            log.info("Native torrent client started")
            # Catch up on torrents that were imported via paths that don't
            # trigger cleanup_after_import (manual map, auto-import-on-scan,
            # legacy entries) by sweeping stale ``.fastresume`` files.
            try:
                await native_client.reconcile_resume_data()
            except Exception:
                log.exception("Failed to reconcile native resume data on startup")
        except Exception:
            log.exception("Failed to start native torrent client")


def warm_cloudflare_bypass() -> None:
    # Pre-warm chromium on the cf-bypass worker loop so the first
    # user-triggered indexer query doesn't pay the 5-8s cold-start tax.
    # Fire-and-forget — the future runs on the dedicated worker loop and we
    # don't block boot on chromium readiness.
    try:
        from miramedia.cloudflare import get_cloudflare_bypass

        cf_cfg = MiraMediaConfig().cloudflare
        if not cf_cfg.enabled:
            log.info("Cloudflare bypass disabled; skipping warmup")
        elif cf_cfg.warmup_on_startup:
            get_cloudflare_bypass().warm(timeout=cf_cfg.browser_launch_timeout_seconds)
            log.info(
                "Cloudflare bypass warmup scheduled (timeout=%.0fs)",
                cf_cfg.browser_launch_timeout_seconds,
            )
    except Exception:
        log.exception("Failed to schedule Cloudflare bypass warmup")


LEADERSHIP_RETRY_SECONDS = 15.0


async def lead_embedded_scheduler(ctx: SchedulerContext) -> asyncio.Event | None:
    """Try to become the leader and start the workers.

    Return the event that a loss of the leadership sets, or ``None`` when another
    process is the leader.
    """
    from miramedia.scheduler_leadership import acquire_scheduler_leadership as _acquire
    from miramedia.scheduler_worker_health import publish_starting_on_leadership

    leadership = await _acquire()
    if not leadership.is_leader:
        return None
    ctx.start_new_run()
    ctx.scheduler_leadership = leadership
    ctx.scheduler_leader_conn = leadership.connection
    await publish_starting_on_leadership(leadership, ctx)
    await start_scheduler_workers(ctx)
    lost = asyncio.Event()

    async def _on_lost() -> None:
        await handle_scheduler_leadership_lost(ctx, embedded=True)
        lost.set()

    start_scheduler_leadership_monitor(ctx, on_lost=_on_lost)
    return lost


def keep_leading(ctx: SchedulerContext, lost: asyncio.Event | None) -> None:
    """Take the leadership when it is free, for example after an update."""

    async def _keep() -> None:
        current = lost
        while True:
            if current is not None:
                await current.wait()
            await asyncio.sleep(LEADERSHIP_RETRY_SECONDS)
            try:
                current = await lead_embedded_scheduler(ctx)
            except Exception:
                log.exception("Could not start the scheduler in this worker")
                await shutdown_scheduler_workers(ctx)
                current = None

    ctx.standby_task = asyncio.create_task(_keep(), name="scheduler-standby")


def start_scheduler_leadership_monitor(
    ctx: SchedulerContext,
    *,
    on_lost: Callable[[], Awaitable[None]] | None = None,
) -> None:
    from miramedia.scheduler_leadership import (
        SchedulerLeadership,
        run_leadership_monitor,
    )

    leadership = ctx.scheduler_leadership
    if not isinstance(leadership, SchedulerLeadership) or not leadership.is_leader:
        return

    async def _default_on_lost() -> None:
        await handle_scheduler_leadership_lost(ctx, embedded=True)

    callback = on_lost or _default_on_lost

    async def _monitor() -> None:
        try:
            await run_leadership_monitor(leadership, callback)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Scheduler leadership monitor failed")

    ctx.leadership_monitor_task = asyncio.create_task(_monitor())


async def handle_scheduler_leadership_lost(
    ctx: SchedulerContext,
    *,
    embedded: bool,
) -> None:
    if ctx._scheduler_stopped:
        return
    ctx.health_stop_reason = "leadership_lost"
    ctx._scheduler_stopped = True
    if embedded:
        log.error(
            "Scheduler advisory lock lost or invalidated; "
            "scheduler work stopped in this worker until it gets the lock again"
        )
    await shutdown_scheduler_workers(ctx)


def _long_lived_scheduler_workers(
    ctx: SchedulerContext,
) -> tuple[tuple[str, asyncio.Task], ...]:
    """Return the three supervised workers that are already started."""
    slots: list[tuple[str, asyncio.Task]] = []
    mapping = (
        ("task runtime", ctx.task_runtime_task),
        ("encode worker", ctx.encode_worker_task),
        ("preview worker", ctx.encode_preview_worker_task),
    )
    for name, task in mapping:
        if task is not None:
            slots.append((name, task))
    return tuple(slots)


def _safe_worker_error(task: asyncio.Task) -> str:
    """Return a short error class. Do not include the exception text."""
    if task.cancelled():
        return "cancelled"
    exc = task.exception()
    if exc is None:
        return "returned"
    return type(exc).__name__


def _unexpected_scheduler_worker_failure(
    ctx: SchedulerContext,
    done: set[asyncio.Task] | None = None,
) -> tuple[str, str] | None:
    """Return one unexpected long-lived worker exit, or None when stopping."""
    if ctx._scheduler_stopping or ctx._scheduler_stopped:
        return None
    for name, task in _long_lived_scheduler_workers(ctx):
        if done is not None and task not in done:
            continue
        if not task.done():
            continue
        return name, _safe_worker_error(task)
    return None


def _record_scheduler_worker_failure(
    ctx: SchedulerContext,
    done: set[asyncio.Task] | None,
    *,
    embedded: bool,
) -> bool:
    """Log one safe worker failure. Return True when a failure was recorded."""
    failure = _unexpected_scheduler_worker_failure(ctx, done)
    if failure is None:
        return False
    name, error = failure
    from miramedia.scheduler_worker_health import role_from_log_name

    role = role_from_log_name(name)
    if role is not None:
        ctx.health_failed_role = role
        ctx.health_failed_error_class = error
        ctx.health_stop_reason = "fail_stop"
    if embedded:
        log.error(
            "Scheduler worker %s stopped unexpectedly (%s); "
            "API remains available but scheduled work stopped",
            name,
            error,
        )
    else:
        log.error(
            "Scheduler worker %s stopped unexpectedly (%s)",
            name,
            error,
        )
    return True


def _track_shutdown_caller(ctx: SchedulerContext, task: asyncio.Task | None) -> None:
    """Remember a caller that already waits for cleanup.

    The shared cleanup task cannot use ``asyncio.current_task()`` for this.
    That value is the cleanup task itself.
    """
    if task is None:
        return
    ctx._shutdown_awaiters.add(task)
    ctx._shutdown_participants.add(task)


async def _await_shielded(task: asyncio.Task) -> asyncio.CancelledError | None:
    """Wait for the shared cleanup task. Return this caller's first cancellation."""
    cancelled = await settle_owned(task)
    if not task.cancelled():
        exc = task.exception()
        if exc is not None:
            log.error("Scheduler worker shutdown failed (%s)", type(exc).__name__)
    return cancelled


async def _await_shielded_event(event: asyncio.Event) -> asyncio.CancelledError | None:
    """Wait until event is set. Return this caller's first cancellation."""
    if event.is_set():
        return None
    return await settle_owned(asyncio.create_task(event.wait()))


async def _join_non_participant_supervisors(
    ctx: SchedulerContext,
    current: asyncio.Task | None,
) -> None:
    """Join supervisor tasks that are not already waiting for this cleanup."""
    failures: list[BaseException] = []
    for task in (ctx.supervisor_task, ctx.leadership_monitor_task):
        if task is None or task is current or task in ctx._shutdown_participants:
            continue
        await _best_effort(
            "scheduler supervisor shutdown",
            failures,
            _await_cancelled(task),
        )


async def _supervise_scheduler_workers(ctx: SchedulerContext) -> None:
    """Fail-stop embedded scheduler work when one long-lived worker exits."""
    watched = [task for _name, task in _long_lived_scheduler_workers(ctx)]
    if not watched:
        return
    try:
        done, _pending = await asyncio.wait(
            watched,
            return_when=asyncio.FIRST_COMPLETED,
        )
    except asyncio.CancelledError:
        return
    if _record_scheduler_worker_failure(ctx, done, embedded=True):
        from miramedia.scheduler_leadership import LEADERSHIP_CHECK_TIMEOUT_SECONDS
        from miramedia.scheduler_worker_health import publish_failed_role

        try:
            await asyncio.wait_for(
                publish_failed_role(ctx),
                timeout=LEADERSHIP_CHECK_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            log.warning("Scheduler worker health write failed (TimeoutError)")
        except Exception as exc:
            log.warning("Scheduler worker health write failed (%s)", type(exc).__name__)
        await shutdown_scheduler_workers(ctx)


async def shutdown_scheduler_workers(ctx: SchedulerContext) -> None:
    """Stop the task runtime and encode workers without API teardown."""
    current = asyncio.current_task()
    async with ctx._workers_shutdown_lock:
        active = ctx._workers_shutdown_task
        if active is not None and not active.done():
            _track_shutdown_caller(ctx, current)
            task = active
            idle = ctx._shutdown_callers_idle
        elif ctx._scheduler_workers_shutdown:
            return
        else:
            # Mark stopping before worker signals so a normal exit is not a failure.
            ctx._scheduler_stopping = True
            idle = asyncio.Event()
            ctx._shutdown_callers_idle = idle
            _track_shutdown_caller(ctx, current)
            task = asyncio.create_task(
                _shutdown_scheduler_workers_impl(ctx),
                name="scheduler-workers-shutdown",
            )
            ctx._workers_shutdown_task = task
        if idle is None:
            idle = asyncio.Event()
            ctx._shutdown_callers_idle = idle

    cancelled = await _await_shielded(task)
    try:
        await _join_non_participant_supervisors(ctx, current)
    finally:
        async with ctx._workers_shutdown_lock:
            if current is not None:
                ctx._shutdown_awaiters.discard(current)
            others = bool(ctx._shutdown_awaiters)
        if others:
            idle_cancelled = await _await_shielded_event(idle)
            cancelled = cancelled or idle_cancelled
        else:
            idle.set()
    if cancelled is not None:
        raise cancelled


async def _shutdown_scheduler_workers_impl(ctx: SchedulerContext) -> None:
    """Run one scheduler-worker cleanup. Callers share this task."""
    failures: list[BaseException] = []
    ctx._scheduler_stopping = True
    ctx.health_heartbeats_enabled = False
    publisher_early = ctx.health_publisher_task
    if publisher_early is not None and not publisher_early.done():
        publisher_early.cancel()
    try:
        async with ctx._workers_shutdown_lock:
            participants = set(ctx._shutdown_participants)
            current = asyncio.current_task()
            if current is not None:
                participants.add(current)
            monitor = ctx.leadership_monitor_task
            if (
                monitor is not None
                and not monitor.done()
                and monitor not in participants
            ):
                monitor.cancel()
            if ctx.startup_kick_task is not None and not ctx.startup_kick_task.done():
                ctx.startup_kick_task.cancel()

        if ctx.task_runtime_stop is not None:
            ctx.task_runtime_stop.set()
        if ctx.encode_worker_stop is not None:
            ctx.encode_worker_stop.set()
        if ctx.encode_preview_worker_stop is not None:
            ctx.encode_preview_worker_stop.set()

        if ctx.startup_kick_task is not None:
            await _await_named_worker("startup kick", ctx.startup_kick_task)
        if ctx.task_runtime_task is not None:
            await _await_named_worker("task runtime", ctx.task_runtime_task)
        if ctx.encode_worker_task is not None:
            await _await_named_worker("encode worker", ctx.encode_worker_task)
        if ctx.encode_preview_worker_task is not None:
            await _await_named_worker(
                "preview worker",
                ctx.encode_preview_worker_task,
            )

        publisher = ctx.health_publisher_task
        if publisher is not None:
            await _await_named_worker("health publisher", publisher)

        from miramedia.scheduler_leadership import LEADERSHIP_CHECK_TIMEOUT_SECONDS
        from miramedia.scheduler_worker_health import publish_terminal_health

        try:
            await asyncio.wait_for(
                publish_terminal_health(ctx),
                timeout=LEADERSHIP_CHECK_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            log.warning("Scheduler worker health write failed (TimeoutError)")
        except Exception as exc:
            log.warning("Scheduler worker health write failed (%s)", type(exc).__name__)

        from miramedia.scheduler_leadership import (
            SchedulerLeadership,
            release_scheduler_leadership,
        )

        # Session advisory locks last until unlock or disconnect. Unlock only
        # after encode cleanup. https://www.postgresql.org/docs/current/explicit-locking.html#ADVISORY-LOCKS
        leadership = ctx.scheduler_leadership
        if isinstance(leadership, SchedulerLeadership):
            await _best_effort(
                "scheduler advisory lock release",
                failures,
                release_scheduler_leadership(leadership),
            )
            ctx.scheduler_leadership = None
            ctx.scheduler_leader_conn = None
        elif ctx.scheduler_leader_conn is not None:

            async def _legacy_release() -> None:
                await ctx.scheduler_leader_conn.execute(
                    text("SELECT pg_advisory_unlock(4871260042)")
                )
                await ctx.scheduler_leader_conn.close()

            await _best_effort(
                "scheduler advisory lock release",
                failures,
                _legacy_release(),
            )
            ctx.scheduler_leader_conn = None
    finally:
        ctx._scheduler_workers_shutdown = True


def start_task_runtime(ctx: SchedulerContext) -> asyncio.Task:
    """Start the DBOS task runtime as a supervised worker; return its task."""
    ctx.task_runtime_stop = asyncio.Event()
    task = asyncio.create_task(
        run_task_runtime(ctx.task_runtime_stop),
        name="task-runtime",
    )
    ctx.task_runtime_task = task
    return task


async def start_scheduler_workers(ctx: SchedulerContext) -> None:
    log.info("Acquired scheduler advisory lock")

    # One DBOS runtime runs both lanes (interactive, background) and the cron
    # schedules; see miramedia.task_runtime.
    start_task_runtime(ctx)

    from miramedia.encode.preview_worker import run_encode_preview_loop
    from miramedia.encode.worker import run_encode_worker_loop

    ctx.encode_worker_stop = asyncio.Event()
    ctx.encode_worker_task = asyncio.create_task(
        run_encode_worker_loop(ctx.encode_worker_stop)
    )
    ctx.encode_preview_worker_stop = asyncio.Event()
    ctx.encode_preview_worker_task = asyncio.create_task(
        run_encode_preview_loop(ctx.encode_preview_worker_stop)
    )

    # Defer the bulk-startup workload (imports, metadata refresh,
    # chained auto-download) by 30s so the app is up + responsive
    # before the task runtime fans out heavy work. Without this delay all
    # four tasks kick off the moment uvicorn binds, and the first
    # human page-load competes with libtorrent resume init + chromium
    # warmup + metadata HTTP storms.
    async def _kick_startup_tasks() -> None:
        try:
            await asyncio.sleep(30)
            # Indexer tasks (import_all_*_torrents) need the
            # Cloudflare bypass browser for 1337x/etc. Wait briefly
            # so they don't all queue on the launch lock at once.
            # Metadata tasks don't need bypass but the cost of
            # waiting alongside them is negligible.
            try:
                from miramedia.cloudflare import get_cloudflare_bypass

                cf_cfg = MiraMediaConfig().cloudflare
                if cf_cfg.enabled and cf_cfg.warmup_on_startup:
                    ready = await get_cloudflare_bypass().await_ready(
                        timeout=cf_cfg.browser_launch_timeout_seconds
                    )
                    if ready:
                        log.info("Cloudflare bypass ready; kicking startup tasks")
                    else:
                        log.warning(
                            "Cloudflare bypass not ready within %.0fs; "
                            "kicking startup tasks anyway (will lazy-launch)",
                            cf_cfg.browser_launch_timeout_seconds,
                        )
            except Exception:
                log.exception("await_ready failed; kicking startup tasks anyway")
            # Stagger startup tasks so they don't pile onto the same
            # minute-cron tick and compete for CF bypass + DB pool.
            await import_all_movie_torrents_task.enqueue()
            await asyncio.sleep(8)
            await import_all_show_torrents_task.enqueue()
            await asyncio.sleep(8)
            await update_all_movies_metadata_task.enqueue()
            await asyncio.sleep(8)
            await update_all_shows_metadata_task.enqueue()
        except Exception:
            log.exception("Failed to submit initial background tasks during startup.")

    ctx.startup_kick_task = asyncio.create_task(_kick_startup_tasks())
    ctx.supervisor_task = asyncio.create_task(
        _supervise_scheduler_workers(ctx),
        name="scheduler-worker-supervisor",
    )

    from miramedia.scheduler_leadership import SchedulerLeadership
    from miramedia.scheduler_worker_health import finish_scheduler_health_startup

    leadership = ctx.scheduler_leadership
    if isinstance(leadership, SchedulerLeadership):
        await finish_scheduler_health_startup(leadership, ctx)


async def _best_effort(
    label: str,
    failures: list[BaseException],
    awaitable: Awaitable[object] | None,
) -> None:
    if awaitable is None:
        return
    try:
        await awaitable
    except Exception as exc:
        log.exception("%s failed", label)
        failures.append(exc)


def _best_effort_sync(
    label: str,
    failures: list[BaseException],
    fn: Callable[[], object] | None,
) -> None:
    if fn is None:
        return
    try:
        fn()
    except Exception as exc:
        log.exception("%s failed", label)
        failures.append(exc)


# Uvicorn applies no deadline to lifespan shutdown, so each cleanup step has
# its own. The longest internal wait in a step is the 5 s HLS terminate grace.
SHUTDOWN_STEP_TIMEOUT_SECONDS = 10.0

_abandoned_shutdown_steps: set[asyncio.Future[Any]] = set()


def _forget_abandoned_step(task: asyncio.Future[Any]) -> None:
    _abandoned_shutdown_steps.discard(task)
    if not task.cancelled():
        task.exception()


async def bounded_shutdown_step[T](
    label: str,
    step: Awaitable[T],
    failures: list[BaseException] | None = None,
) -> T | None:
    """Run one shutdown step with its own deadline; log and record its failure.

    On timeout the step is cancelled but not awaited: some steps wait through
    cancellation on purpose, and shutdown must go on to the next step.
    """
    task = asyncio.ensure_future(step)
    try:
        done, _pending = await asyncio.wait(
            {task}, timeout=SHUTDOWN_STEP_TIMEOUT_SECONDS
        )
    except asyncio.CancelledError:
        task.cancel()
        raise
    if not done:
        log.error(
            "%s did not finish within %.0f s; cancelled it",
            label,
            SHUTDOWN_STEP_TIMEOUT_SECONDS,
        )
        task.cancel()
        _abandoned_shutdown_steps.add(task)
        task.add_done_callback(_forget_abandoned_step)
        if failures is not None:
            failures.append(TimeoutError(label))
        return None
    try:
        return task.result()
    except Exception as exc:
        log.exception("%s failed", label)
        if failures is not None:
            failures.append(exc)
        return None


async def _shutdown_startup_impl(
    ctx: SchedulerContext,
) -> bool:
    """Run one shutdown pass; return True when any step failed.

    A caller cancellation saved while the delivery-health drain or the HLS
    shutdown settles is re-raised only after every later cleanup step has run.
    """
    failures: list[BaseException] = []

    from miramedia.notifications.delivery_health import close_delivery_health_mailbox

    health_close_cancelled = await bounded_shutdown_step(
        "delivery health close", close_delivery_health_mailbox(), failures
    )

    if ctx.standby_task is not None:
        ctx.standby_task.cancel()
        await bounded_shutdown_step(
            "scheduler standby shutdown", _await_cancelled(ctx.standby_task), failures
        )
    if not ctx._scheduler_stopped:
        ctx._scheduler_stopped = True
    await bounded_shutdown_step(
        "scheduler worker shutdown", shutdown_scheduler_workers(ctx), failures
    )

    from miramedia.streams.transcode import shutdown_hls_transcode

    hls_cancelled: asyncio.CancelledError | None = None
    try:
        await bounded_shutdown_step(
            "HLS transcode shutdown", shutdown_hls_transcode(), failures
        )
    except asyncio.CancelledError as exc:
        hls_cancelled = exc

    from miramedia.settings.reload import stop_settings_revision_subscriber

    await bounded_shutdown_step(
        "settings revision subscriber shutdown",
        stop_settings_revision_subscriber(),
        failures,
    )

    outstanding = [t for t in list(_startup_tasks) if not t.done()]
    for task in outstanding:
        task.cancel()
    if outstanding:
        await bounded_shutdown_step(
            "startup task cancellation",
            asyncio.gather(*outstanding, return_exceptions=True),
            failures,
        )

    from miramedia.torrents.backends.native import NativeDownloadClient

    if NativeDownloadClient.running() is not None:
        await bounded_shutdown_step(
            "native torrent client shutdown",
            asyncio.to_thread(NativeDownloadClient.stop),
            failures,
        )

    try:
        from miramedia.torrents.manager import reset_download_manager

        _best_effort_sync("download manager shutdown", failures, reset_download_manager)
    except Exception as exc:
        log.exception("Download manager shutdown failed (non-fatal)")
        failures.append(exc)

    try:
        from miramedia.cloudflare import get_cloudflare_bypass

        bypass = get_cloudflare_bypass()
        if bypass is not None:
            _best_effort_sync("cloudflare bypass shutdown", failures, bypass.shutdown)
    except Exception as exc:
        log.exception("Cloudflare bypass shutdown failed")
        failures.append(exc)

    try:
        from miramedia.indexers.sites.base import close_http_client

        _best_effort_sync("httpx2 client close", failures, close_http_client)
    except Exception as exc:
        log.exception("httpx2 client close failed (non-fatal)")
        failures.append(exc)
    try:
        from miramedia.metadata.backends.native import close_ipv4_session

        _best_effort_sync("ipv4 session close", failures, close_ipv4_session)
    except Exception as exc:
        log.exception("ipv4 session close failed (non-fatal)")
        failures.append(exc)

    from miramedia.task_runtime import close_task_client

    _best_effort_sync("task client close", failures, close_task_client)

    try:
        from miramedia.events.bus import get_event_bus

        await bounded_shutdown_step(
            "postgres event bridge shutdown",
            get_event_bus().stop_postgres_bridge(),
            failures,
        )
    except Exception as exc:
        log.exception("Postgres event bridge shutdown failed")
        failures.append(exc)

    deferred_cancel = health_close_cancelled or hls_cancelled
    if deferred_cancel is not None:
        raise deferred_cancel
    return bool(failures)


async def _await_cancelled(task: asyncio.Task) -> None:
    try:
        await task
    except asyncio.CancelledError:
        pass


async def _await_named_worker(name: str, task: asyncio.Task) -> None:
    """Retrieve a worker result. Log only the worker name and exception class."""
    error_class: str | None = None
    try:
        await task
    except asyncio.CancelledError:
        return
    except Exception as exc:
        error_class = type(exc).__name__
    if error_class is not None:
        log.error("%s stopped (%s)", name, error_class)


async def shutdown_startup(ctx: SchedulerContext) -> None:
    """Tear down one lifespan's startup acquisitions."""
    wait_event: asyncio.Event | None
    async with ctx._shutdown_lock:
        if ctx._shutdown_complete:
            return
        if ctx._shutdown_in_progress:
            wait_event = ctx._shutdown_finished
        else:
            ctx._shutdown_in_progress = True
            ctx._shutdown_finished = asyncio.Event()
            wait_event = None

    if wait_event is not None:
        await wait_event.wait()
        return

    shutdown_succeeded = False

    async def _run_pass() -> None:
        nonlocal shutdown_succeeded
        shutdown_succeeded = not await _shutdown_startup_impl(ctx)

    try:
        # An owned task runs every cleanup step even when this caller is
        # cancelled, then the caller's first cancellation is raised.
        await wait_owned(asyncio.create_task(_run_pass()))
    finally:
        finished = ctx._shutdown_finished
        async with ctx._shutdown_lock:
            ctx._shutdown_in_progress = False
            if shutdown_succeeded:
                ctx._shutdown_complete = True
            if finished is not None:
                finished.set()
