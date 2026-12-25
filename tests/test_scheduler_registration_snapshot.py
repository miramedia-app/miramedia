"""Regression snapshot for scheduler task registration (plan 381)."""

from __future__ import annotations

import importlib

import miramedia.scheduler as scheduler
from miramedia.task_runtime import TASKS


def _registered_lanes() -> dict[str, str]:
    return {
        name: spec.lane
        for name, spec in TASKS.items()
        if name.startswith("miramedia.scheduler:")
    }


EXPECTED_TASK_NAMES = frozenset(
    {
        "miramedia.scheduler:add_movie_task",
        "miramedia.scheduler:add_show_task",
        "miramedia.scheduler:auto_download_missing_episodes_task",
        "miramedia.scheduler:auto_download_missing_movies_task",
        "miramedia.scheduler:check_for_updates_task",
        "miramedia.scheduler:check_missing_files_task",
        "miramedia.scheduler:cleanup_expired_manual_parse_tokens_task",
        "miramedia.scheduler:cleanup_hls_cache_task",
        "miramedia.scheduler:cleanup_old_logs_task",
        "miramedia.scheduler:cleanup_old_notifications_task",
        "miramedia.scheduler:cleanup_poster_variants_task",
        "miramedia.scheduler:detect_finished_downloads_task",
        "miramedia.scheduler:fulfill_approved_requests_task",
        "miramedia.scheduler:import_all_movie_torrents_task",
        "miramedia.scheduler:import_all_show_torrents_task",
        "miramedia.scheduler:jellyfin_viewing_state_dry_run_task",
        "miramedia.scheduler:observe_release_feeds_task",
        "miramedia.scheduler:prune_empty_torrent_dirs_task",
        "miramedia.scheduler:prune_task",
        "miramedia.scheduler:purge_old_indexer_query_results_task",
        "miramedia.scheduler:purge_old_task_runs_task",
        "miramedia.scheduler:reclaim_stale_queued_imports_task",
        "miramedia.scheduler:save_native_resume_data_task",
        "miramedia.scheduler:scan_encode_queue_task",
        "miramedia.scheduler:scan_missing_subtitles_task",
        "miramedia.scheduler:scheduled_library_scan_task",
        "miramedia.scheduler:update_all_movies_metadata_task",
        "miramedia.scheduler:update_all_shows_metadata_task",
        "miramedia.scheduler:verify_imported_files_task",
    }
)

EXPECTED_STARTUP_SCHEDULE_KEYS = frozenset(EXPECTED_TASK_NAMES) - {
    "miramedia.scheduler:add_movie_task",
    "miramedia.scheduler:add_show_task",
}


def test_registered_task_names_and_lanes_snapshot() -> None:
    lanes = _registered_lanes()
    assert frozenset(lanes) == EXPECTED_TASK_NAMES
    for task_name, lane in lanes.items():
        if task_name.endswith(("add_movie_task", "add_show_task")):
            assert lane == "interactive"
        else:
            assert lane == "background"


def test_scheduled_crons_snapshot_keys() -> None:
    crons = scheduler.scheduled_crons()
    assert frozenset(crons) == EXPECTED_STARTUP_SCHEDULE_KEYS
    assert crons["miramedia.scheduler:prune_task"] == "0 4 * * *"
    assert all(cron for cron in crons.values())


def test_every_scheduled_task_is_registered() -> None:
    assert set(scheduler.scheduled_crons()) <= set(TASKS)


def test_scheduler_entrypoint_main_exists(monkeypatch) -> None:
    monkeypatch.setattr("miramedia.logging.setup_logging", lambda: None)
    module = importlib.import_module("miramedia.scheduler_entrypoint")
    assert callable(module.main)
