"""Scheduler registration for Jellyfin viewing-state dry-run."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import miramedia.scheduler  # noqa: F401 -- registers the tasks
from miramedia.scheduler_tasks.viewing_sync import jellyfin_viewing_state_dry_run
from miramedia.task_runtime import TASKS


def test_jellyfin_viewing_state_dry_run_task_registered() -> None:
    tasks = {name for name, spec in TASKS.items() if spec.lane == "background"}
    assert "miramedia.scheduler:jellyfin_viewing_state_dry_run_task" in tasks


def test_viewing_sync_disabled_by_default() -> None:
    from miramedia.config import MiraMediaConfig

    assert MiraMediaConfig().viewing_sync.enabled is False


@pytest.mark.anyio
async def test_dry_run_task_logs_failure_without_api_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    db = AsyncMock()
    session = MagicMock()
    session.return_value.__aenter__ = AsyncMock(return_value=db)
    session.return_value.__aexit__ = AsyncMock(return_value=False)
    failure = RuntimeError("run not stored, key first s3cret refused")
    failure.__cause__ = ValueError("Authorization: Bearer other-s3cret")

    with (
        caplog.at_level(logging.DEBUG),
        patch("miramedia.scheduler_tasks.viewing_sync.MiraMediaConfig") as cfg,
        patch("miramedia.database.SessionLocalBackground", session),
        patch(
            "miramedia.viewing_sync.service.ViewingSyncService.poll_once",
            side_effect=failure,
        ),
        patch(
            "miramedia.viewing_sync.service.ViewingSyncService.poll_trakt",
            side_effect=failure,
        ),
    ):
        cfg.return_value.viewing_sync.enabled = True
        cfg.return_value.viewing_sync.jellyfin.api_key = "first s3cret"
        await jellyfin_viewing_state_dry_run()

    logged = caplog.text + "".join(str(vars(record)) for record in caplog.records)
    assert "s3cret" not in logged
    assert "Viewing sync failed" in caplog.text
    assert "RuntimeError: run not stored" in caplog.text
    assert db.rollback.await_count == 2
    db.commit.assert_not_awaited()
