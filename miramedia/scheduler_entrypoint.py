"""Dedicated scheduler process: task runtime and encode workers (no HTTP server).

Run via::

    python -m miramedia.scheduler_entrypoint

Pair with ``MIRAMEDIA_SCHEDULER_DISABLED=true`` on API workers so cron tasks
are not duplicated across Uvicorn children.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from miramedia.startup import SchedulerContext

from miramedia.logging import setup_logging

setup_logging()
log = logging.getLogger(__name__)


async def _join_after_first_scheduler_wait(
    ctx: SchedulerContext,
    *,
    exit_code: int,
    wait_lost: asyncio.Task[object],
    wait_operator: asyncio.Task[object] | None,
    done: set[asyncio.Task[object]],
) -> int:
    """Drain workers after the first wait. Join an in-flight leadership handler.

    An unexpected worker exit starts coordinated shutdown before survivors are
    awaited. Encode tasks are not cancelled here. Shutdown signals them first.
    """
    from miramedia.startup import (
        _record_scheduler_worker_failure,
        bounded_shutdown_step,
        shutdown_scheduler_workers,
    )

    monitor = ctx.leadership_monitor_task
    # Workers can finish while the loss handler still has work after cleanup.
    if exit_code == 1 and monitor is not None and not monitor.done():
        await bounded_shutdown_step("scheduler leadership loss handler", monitor)

    if _record_scheduler_worker_failure(
        ctx,
        done,
        embedded=False,
    ):
        exit_code = 1
        from miramedia.scheduler_leadership import LEADERSHIP_CHECK_TIMEOUT_SECONDS
        from miramedia.scheduler_worker_health import publish_failed_role

        try:
            await asyncio.wait_for(
                publish_failed_role(ctx),
                timeout=LEADERSHIP_CHECK_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            log.warning("Scheduler worker health write failed (TimeoutError)")
        except Exception as exc:  # noqa: BLE001
            log.warning("Scheduler worker health write failed (%s)", type(exc).__name__)

    for pending in (wait_lost, wait_operator):
        if pending is None or pending.done():
            continue
        pending.cancel()
        try:
            await pending
        except asyncio.CancelledError:
            pass
    # Stop signals are inside shutdown. Do not gather live workers before that.
    await bounded_shutdown_step(
        "scheduler worker shutdown", shutdown_scheduler_workers(ctx)
    )
    return exit_code


async def _run() -> int:
    # Importing the app registers every task workflow before the runtime starts.
    import miramedia.main  # noqa: F401
    from miramedia.config import MiraMediaConfig
    from miramedia.database import init_engine
    from miramedia.encode.preview_worker import run_encode_preview_loop
    from miramedia.encode.worker import run_encode_worker_loop
    from miramedia.logging import attach_db_handler
    from miramedia.notifications.delivery_health import close_delivery_health_mailbox
    from miramedia.scheduler_leadership import acquire_scheduler_leadership
    from miramedia.startup import (
        SchedulerContext,
        bounded_shutdown_step,
        configure_threadpool,
        handle_scheduler_leadership_lost,
        shutdown_scheduler_settings_runtime,
        shutdown_scheduler_workers,
        start_committed_settings_runtime,
        start_notification_delivery_health,
        start_postgres_event_bridge,
        start_scheduler_leadership_monitor,
        start_task_runtime,
    )

    config = MiraMediaConfig()
    configure_threadpool()
    init_engine(config.database)
    attach_db_handler()

    ctx = SchedulerContext()
    exit_code = 0
    event_bridge_started = False
    settings_runtime_started = False
    operator_stop = asyncio.Event()
    asyncio_loop = asyncio.get_running_loop()
    signal_handlers: list[tuple[signal.Signals, Callable[[], None]]] = []

    def _request_operator_stop() -> None:
        operator_stop.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            asyncio_loop.add_signal_handler(sig, _request_operator_stop)
            signal_handlers.append((sig, _request_operator_stop))
        except (NotImplementedError, RuntimeError):
            pass

    try:
        await start_notification_delivery_health()
        try:
            event_bridge_started = await start_postgres_event_bridge()
            await start_committed_settings_runtime()
            settings_runtime_started = True
        except Exception:
            log.exception("Failed to bootstrap committed settings for scheduler")
            await bounded_shutdown_step(
                "scheduler settings shutdown",
                shutdown_scheduler_settings_runtime(
                    event_bridge_started=event_bridge_started,
                ),
            )
            return 1

        leadership = await acquire_scheduler_leadership()
        ctx.scheduler_leadership = leadership
        ctx.scheduler_leader_conn = leadership.connection
        if not leadership.is_leader:
            log.error("Another process holds the scheduler lock; exiting")
            await bounded_shutdown_step(
                "scheduler settings shutdown",
                shutdown_scheduler_settings_runtime(
                    event_bridge_started=event_bridge_started,
                ),
            )
            return 1

        from miramedia.scheduler_worker_health import publish_starting_on_leadership

        await publish_starting_on_leadership(leadership, ctx)

        try:
            try:
                runtime_task = start_task_runtime(ctx)
            except Exception:
                log.exception("Scheduler worker startup failed")
                exit_code = 1
            else:
                try:
                    ctx.encode_worker_stop = asyncio.Event()
                    ctx.encode_worker_task = asyncio.create_task(
                        run_encode_worker_loop(ctx.encode_worker_stop)
                    )
                    ctx.encode_preview_worker_stop = asyncio.Event()
                    ctx.encode_preview_worker_task = asyncio.create_task(
                        run_encode_preview_loop(ctx.encode_preview_worker_stop)
                    )

                    from miramedia.scheduler_worker_health import (
                        finish_scheduler_health_startup,
                    )

                    await finish_scheduler_health_startup(leadership, ctx)

                    lost = asyncio.Event()

                    async def _on_lost() -> None:
                        nonlocal exit_code
                        exit_code = 1
                        await handle_scheduler_leadership_lost(ctx, embedded=False)
                        lost.set()

                    start_scheduler_leadership_monitor(ctx, on_lost=_on_lost)
                    log.info("Scheduler entrypoint running")

                    worker_tasks = [
                        runtime_task,
                        ctx.encode_worker_task,
                        ctx.encode_preview_worker_task,
                    ]
                    wait_lost = asyncio.create_task(lost.wait())
                    wait_operator = asyncio.create_task(operator_stop.wait())
                    done, _pending = await asyncio.wait(
                        [*worker_tasks, wait_lost, wait_operator],
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    joined = await _join_after_first_scheduler_wait(
                        ctx,
                        exit_code=exit_code,
                        wait_lost=wait_lost,
                        wait_operator=wait_operator,
                        done=done,
                    )
                    if exit_code == 0:
                        exit_code = joined
                except Exception:
                    log.exception("Scheduler worker startup failed")
                    exit_code = 1
        finally:
            await bounded_shutdown_step(
                "scheduler worker shutdown", shutdown_scheduler_workers(ctx)
            )
            if settings_runtime_started:
                await bounded_shutdown_step(
                    "scheduler settings shutdown",
                    shutdown_scheduler_settings_runtime(
                        event_bridge_started=event_bridge_started,
                    ),
                )
        return exit_code
    finally:
        # Idempotent after shutdown_scheduler_settings_runtime; this covers
        # failures before settings bootstrap.
        health_close_cancelled = await bounded_shutdown_step(
            "delivery health close", close_delivery_health_mailbox()
        )
        for sig, _handler in signal_handlers:
            try:
                asyncio_loop.remove_signal_handler(sig)
            except (NotImplementedError, RuntimeError, ValueError):
                pass
        if health_close_cancelled is not None:
            raise health_close_cancelled


def main() -> None:
    try:
        code = asyncio.run(_run())
    except KeyboardInterrupt:
        log.info("Scheduler entrypoint stopped")
        code = 0
    if code:
        sys.exit(code)


if __name__ == "__main__":
    main()
