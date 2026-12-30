"""Background task catalog: every task, its lane, and its cron schedule.

Tasks run on the DBOS runtime in ``miramedia.task_runtime``. Queue a run with
``await some_task.enqueue(...)``; scheduled runs come from ``scheduled_crons``.
"""

import logging
from typing import Literal

from miramedia.config import MiraMediaConfig
from miramedia.scheduler_tasks import dispatch as dispatch_tasks
from miramedia.scheduler_tasks import encode as encode_tasks
from miramedia.scheduler_tasks import feeds as feed_tasks
from miramedia.scheduler_tasks import integrity as integrity_tasks
from miramedia.scheduler_tasks import maintenance as maintenance_tasks
from miramedia.scheduler_tasks import media as media_tasks
from miramedia.scheduler_tasks import prune as prune_tasks
from miramedia.scheduler_tasks import viewing_sync as viewing_sync_tasks
from miramedia.scheduler_tasks.maintenance import (  # noqa: F401
    POSTER_VARIANT_WIDTHS,
    evict_poster_variants,
)
from miramedia.storage import missing as missing_files
from miramedia.task_runtime import TaskSpec, sync_schedules, task

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Task / service lifetime
# --------------------------------------------------------------------------
# Task bodies open a fresh ``bg_<svc>_service()`` against the dedicated
# background pool instead of taking request-scoped dependencies. The helper
# closes its session as soon as the inner ``await`` block exits, releasing the
# connection before any slow external I/O (subliminal HTTP, libtorrent RPC,
# chromium fetches), so no connection sits ``idle in transaction``.
#
# A job interrupted by a crash runs again from the start: every task must be
# safe to repeat.
@task("background")
async def import_all_movie_torrents_task() -> None:
    await media_tasks.import_all_movie_torrents()


@task("background")
async def import_all_show_torrents_task() -> None:
    await media_tasks.import_all_show_torrents()


async def _enqueue_import_all() -> None:
    await import_all_movie_torrents_task.enqueue()
    await import_all_show_torrents_task.enqueue()


dispatch_tasks.enqueue_import_all = _enqueue_import_all


@task("background")
async def detect_finished_downloads_task() -> None:
    await media_tasks.detect_finished_downloads()


@task("background")
async def update_all_movies_metadata_task() -> None:
    await media_tasks.update_all_movies_metadata()


@task("background")
async def update_all_shows_metadata_task() -> None:
    await media_tasks.update_all_shows_metadata()


@task("background")
async def auto_download_missing_episodes_task() -> None:
    await media_tasks.auto_download_missing_episodes()


@task("background")
async def auto_download_missing_movies_task() -> None:
    await media_tasks.auto_download_missing_movies()


@task("background")
async def observe_release_feeds_task() -> None:
    await feed_tasks.observe_release_feeds()


@task("background")
async def jellyfin_viewing_state_dry_run_task() -> None:
    await viewing_sync_tasks.jellyfin_viewing_state_dry_run()


@task("background")
async def scan_encode_queue_task() -> None:
    await encode_tasks.scan_encode_queue()


@task("interactive")
async def add_show_task(
    external_id: str,
    metadata_provider_name: str,
    language: str | None = None,
) -> None:
    await media_tasks.add_show(external_id, metadata_provider_name, language)


@task("interactive")
async def add_movie_task(
    external_id: str,
    metadata_provider_name: str,
    language: str | None = None,
) -> None:
    await media_tasks.add_movie(external_id, metadata_provider_name, language)


@task("background")
async def reclaim_stale_queued_imports_task() -> None:
    await maintenance_tasks.reclaim_stale_queued_imports()
    await maintenance_tasks.maintain_acquisitions()


@task("background")
async def cleanup_old_logs_task() -> None:
    await maintenance_tasks.cleanup_old_logs()


@task("background")
async def cleanup_poster_variants_task() -> None:
    await maintenance_tasks.cleanup_poster_variants()


@task("background")
async def cleanup_hls_cache_task() -> None:
    await maintenance_tasks.cleanup_hls_cache()


@task("background")
async def prune_empty_torrent_dirs_task() -> None:
    await maintenance_tasks.prune_empty_torrent_dirs()
    await maintenance_tasks.purge_orphan_media_inventory()
    await maintenance_tasks.empty_recycle_bins()
    await maintenance_tasks.purge_history()


@task("background")
async def purge_old_indexer_query_results_task() -> None:
    await maintenance_tasks.purge_old_indexer_query_results()


@task("background")
async def cleanup_old_notifications_task() -> None:
    await maintenance_tasks.cleanup_old_notifications()


@task("background")
async def prune_task(trigger: Literal["scheduled", "manual"] = "scheduled") -> None:
    await prune_tasks.run_prune(trigger)


@task("background")
async def cleanup_expired_manual_parse_tokens_task() -> None:
    await maintenance_tasks.cleanup_expired_manual_parse_tokens()


@task("background")
async def save_native_resume_data_task() -> None:
    await maintenance_tasks.save_native_resume_data()


@task("background")
async def purge_old_task_runs_task() -> None:
    await maintenance_tasks.purge_old_task_runs()


@task("background")
async def verify_imported_files_task() -> None:
    await integrity_tasks.verify_imported_files()


@task("background")
async def check_missing_files_task() -> None:
    await missing_files.check_missing_files()


@task("background")
async def check_for_updates_task() -> None:
    await media_tasks.check_for_updates()


@task("background")
async def scan_missing_subtitles_task() -> None:
    await media_tasks.scan_missing_subtitles()


@task("background")
async def scheduled_library_scan_task() -> None:
    await media_tasks.scheduled_library_scan()


@task("background")
async def fulfill_approved_requests_task() -> None:
    await media_tasks.fulfill_approved_requests()


# Fixed crons; config-driven ones come from ``get_dynamic_schedule_targets``.
_FIXED_CRONS: dict[TaskSpec, str] = {
    import_all_movie_torrents_task: "*/5 * * * *",
    import_all_show_torrents_task: "*/5 * * * *",
    detect_finished_downloads_task: "* * * * *",
    # Daily. ``metadata.check_interval_hours`` decides which titles are due.
    update_all_movies_metadata_task: "0 0 * * *",
    update_all_shows_metadata_task: "0 0 * * *",
    reclaim_stale_queued_imports_task: "*/10 * * * *",
    cleanup_old_logs_task: "0 3 * * *",
    cleanup_poster_variants_task: "30 3 * * *",
    cleanup_hls_cache_task: "30 3 * * *",
    prune_empty_torrent_dirs_task: "45 3 * * *",
    purge_old_indexer_query_results_task: "15 3 * * *",
    cleanup_old_notifications_task: "0 3 * * *",
    prune_task: "0 4 * * *",
    check_missing_files_task: "45 4 * * *",
    cleanup_expired_manual_parse_tokens_task: "*/15 * * * *",
    save_native_resume_data_task: "*/5 * * * *",
    purge_old_task_runs_task: "30 3 * * *",
}


def scheduled_crons() -> dict[str, str]:
    """Map of task name -> cron for every scheduled task, from current config."""
    crons = {spec.name: cron for spec, cron in _FIXED_CRONS.items()}
    crons.update(get_dynamic_schedule_targets())
    return crons


def _interval_cron(hours: int) -> str:
    """Closest cron text for an interval; from 24 hours on, rounded down to days.

    A cron step starts again at each midnight or month start, so only the
    divisors of 24 hours and one week keep an equal distance between runs.
    """
    if hours < 24:
        return f"0 */{max(1, hours)} * * *"
    days = hours // 24
    if days == 1:
        return "0 0 * * *"
    if days == 7:
        return "0 0 * * 0"
    # A step near the month length would run on the 29th or later and again on the 1st.
    if days >= 28:
        return "0 0 1 * *"
    return f"0 0 */{days} * *"


def _import_sweep_cron() -> str:
    """Cron for background import-all-* sweeps (configurable minutes)."""
    mins = max(1, MiraMediaConfig().misc.import_sweep_interval_minutes)
    if mins >= 60:
        return _interval_cron(mins // 60)
    return f"*/{mins} * * * *"


def get_dynamic_schedule_targets() -> dict[str, str]:
    """Map of task_name -> cron expression for tasks whose cron is config-driven."""
    cfg = MiraMediaConfig()
    targets: dict[str, str] = {
        "miramedia.scheduler:scan_encode_queue_task": _interval_cron(
            cfg.encode.scan_interval_hours
        ),
        "miramedia.scheduler:auto_download_missing_episodes_task": _interval_cron(
            cfg.misc.auto_download_interval_hours
        ),
        "miramedia.scheduler:auto_download_missing_movies_task": _interval_cron(
            cfg.misc.auto_download_interval_hours
        ),
        "miramedia.scheduler:import_all_movie_torrents_task": _import_sweep_cron(),
        "miramedia.scheduler:import_all_show_torrents_task": _import_sweep_cron(),
    }
    targets["miramedia.scheduler:scan_missing_subtitles_task"] = _interval_cron(
        cfg.subtitles.native.scan_interval_hours
    )
    targets["miramedia.scheduler:scheduled_library_scan_task"] = _interval_cron(
        cfg.imports.auto_scan_interval_hours
    )
    targets["miramedia.scheduler:fulfill_approved_requests_task"] = _interval_cron(
        cfg.requests.fulfill_interval_hours
    )
    targets["miramedia.scheduler:check_for_updates_task"] = _interval_cron(
        cfg.updates.check_interval_hours
    )
    targets["miramedia.scheduler:verify_imported_files_task"] = _interval_cron(
        cfg.misc.integrity_check_interval_hours
    )
    mins = max(1, cfg.misc.release_feeds_poll_interval_minutes)
    if mins >= 60:
        targets["miramedia.scheduler:observe_release_feeds_task"] = _interval_cron(
            mins // 60
        )
    else:
        targets["miramedia.scheduler:observe_release_feeds_task"] = f"*/{mins} * * * *"
    sync_mins = max(1, cfg.viewing_sync.poll_interval_minutes)
    if sync_mins >= 60:
        targets["miramedia.scheduler:jellyfin_viewing_state_dry_run_task"] = (
            _interval_cron(sync_mins // 60)
        )
    else:
        targets["miramedia.scheduler:jellyfin_viewing_state_dry_run_task"] = (
            f"*/{sync_mins} * * * *"
        )
    return targets


async def refresh_dynamic_schedules() -> None:
    """Rewrite the cron schedules after a settings change."""
    try:
        await sync_schedules()
    except Exception:
        log.exception("Failed to refresh task schedules")
