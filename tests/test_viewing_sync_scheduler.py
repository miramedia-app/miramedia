"""Scheduler registration for Jellyfin viewing-state dry-run."""

import miramedia.scheduler  # noqa: F401 -- registers the tasks
from miramedia.task_runtime import TASKS


def test_jellyfin_viewing_state_dry_run_task_registered() -> None:
    tasks = {name for name, spec in TASKS.items() if spec.lane == "background"}
    assert "miramedia.scheduler:jellyfin_viewing_state_dry_run_task" in tasks


def test_viewing_sync_disabled_by_default() -> None:
    from miramedia.config import MiraMediaConfig

    assert MiraMediaConfig().viewing_sync.enabled is False
