"""Minimal characterization tests for scheduler pure surfaces."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from unittest.mock import MagicMock, patch

import pytest
from croniter import croniter

import miramedia.scheduler as scheduler
from miramedia.scheduler_tasks import media as media_tasks
from miramedia.scheduler_tasks.locks import import_sweep_lock


def test_import_sweep_lock_serializes_overlapping_acquisition() -> None:
    async def run() -> None:
        lock = import_sweep_lock("test-key")
        assert lock.locked() is False
        async with lock:
            assert lock.locked() is True
            # Non-blocking check: second acquire would block; locked() is True.
            assert import_sweep_lock("test-key") is lock

    asyncio.run(run())


def test_integrity_sweep_skips_when_lock_held() -> None:
    async def run() -> None:
        lock = import_sweep_lock("integrity")
        async with lock:
            config = MagicMock()
            config.misc.integrity_check_enabled = True

            mock_background_session = MagicMock(
                side_effect=lambda: (_ for _ in ()).throw(
                    AssertionError("integrity sweep should skip while lock is held")
                )
            )

            with (
                patch(
                    "miramedia.scheduler_tasks.integrity.MiraMediaConfig",
                    return_value=config,
                ),
                patch(
                    "miramedia.scheduler_tasks.integrity.background_session",
                    mock_background_session,
                ),
            ):
                await scheduler.verify_imported_files_task()

            mock_background_session.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (1, "0 */1 * * *"),
        (6, "0 */6 * * *"),
        (0, "0 */1 * * *"),
        (24, "0 0 * * *"),
        (168, "0 0 * * 0"),
    ],
)
def test_interval_cron(hours: int, expected: str) -> None:
    assert scheduler._interval_cron(hours) == expected


def _gaps_in_days(cron: str) -> set[int]:
    """Days between runs over two years, as the cron parser of DBOS reads the text."""
    ticks = croniter(cron, datetime(2026, 1, 1, tzinfo=UTC), second_at_beginning=True)
    runs = [ticks.get_next(datetime)]
    while runs[-1].year < 2028:
        runs.append(ticks.get_next(datetime))
    return {(later - earlier) // timedelta(days=1) for earlier, later in pairwise(runs)}


@pytest.mark.parametrize(("hours", "days"), [(24, 1), (47, 1), (168, 7), (191, 7)])
def test_interval_of_a_day_or_a_week_runs_at_an_exact_distance(
    hours: int, days: int
) -> None:
    assert _gaps_in_days(scheduler._interval_cron(hours)) == {days}


@pytest.mark.parametrize("days", [2, 3, 10, 14, 27])
def test_interval_of_other_whole_days_is_never_exceeded(days: int) -> None:
    gaps = _gaps_in_days(scheduler._interval_cron(days * 24))
    assert max(gaps) == days


@pytest.mark.parametrize("hours", [28 * 24, 30 * 24, 365 * 24])
def test_interval_of_four_weeks_or_more_runs_monthly(hours: int) -> None:
    assert _gaps_in_days(scheduler._interval_cron(hours)) == {28, 30, 31}


def test_get_dynamic_schedule_targets_includes_import_sweeps() -> None:
    targets = scheduler.get_dynamic_schedule_targets()
    assert "miramedia.scheduler:import_all_show_torrents_task" in targets
    assert "miramedia.scheduler:import_all_movie_torrents_task" in targets
    assert "miramedia.scheduler:auto_download_missing_episodes_task" in targets


def test_enqueue_import_all_dispatch_populated_after_scheduler_import() -> None:
    from miramedia.scheduler_tasks import dispatch as dispatch_tasks

    assert dispatch_tasks.enqueue_import_all is not None


def test_notify_add_failure_keeps_the_item_and_hides_the_exception() -> None:
    calls: list[tuple[str, str]] = []

    with patch(
        "miramedia.notifications.manager.notification_manager.send_notification",
        side_effect=lambda title, message: calls.append((title, message)),
    ):
        asyncio.run(
            media_tasks.notify_add_failure("movie", "tt123", ValueError("boom"))
        )

    assert len(calls) == 1
    title, message = calls[0]
    assert title == "Could not add movie"
    assert "tt123" in message
    assert "boom" not in message


def test_notify_update_available_uses_notification_singleton() -> None:
    calls: list[tuple[str, str]] = []
    info = MagicMock(
        latest_version="2.0.0",
        current_version="1.0.0",
        release_url="https://example.com/release",
    )

    with patch(
        "miramedia.notifications.manager.notification_manager.send_notification",
        side_effect=lambda title, message: calls.append((title, message)),
    ):
        asyncio.run(media_tasks.notify_update_available(info))

    assert len(calls) == 1
    assert calls[0][0] == "MiraMedia update available"
    assert "2.0.0" in calls[0][1]
    assert "1.0.0" in calls[0][1]


def test_detect_finished_downloads_skips_when_lock_held() -> None:
    async def run() -> None:
        lock = import_sweep_lock("detect_finished")
        async with lock:
            with patch(
                "miramedia.background_services.bg_torrent_service",
                side_effect=AssertionError("should skip while lock is held"),
            ):
                await media_tasks.detect_finished_downloads()

    asyncio.run(run())


def test_auto_download_missing_movies_skips_when_lock_held() -> None:
    async def run() -> None:
        lock = import_sweep_lock("auto_download_movies")
        async with lock:
            with patch(
                "miramedia.movies.service._auto_download_missing_movies_impl",
                side_effect=AssertionError("should skip while lock is held"),
            ):
                await media_tasks.auto_download_missing_movies()

    asyncio.run(run())


def test_scan_missing_subtitles_skips_when_lock_held() -> None:
    async def run() -> None:
        lock = import_sweep_lock("scan_subtitles")
        async with lock:
            with patch(
                "miramedia.background_services.bg_subtitle_service",
                side_effect=AssertionError("should skip while lock is held"),
            ):
                await media_tasks.scan_missing_subtitles()

    asyncio.run(run())
