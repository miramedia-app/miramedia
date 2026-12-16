"""Regression: observe feed task registered; auto-download sweeps remain."""

import miramedia.scheduler  # noqa: F401 -- registers the tasks
from miramedia.task_runtime import TASKS


def test_observe_release_feeds_task_registered():
    tasks = {name for name, spec in TASKS.items() if spec.lane == "background"}
    assert "miramedia.scheduler:observe_release_feeds_task" in tasks


def test_auto_download_tasks_still_registered():
    tasks = {name for name, spec in TASKS.items() if spec.lane == "background"}
    assert "miramedia.scheduler:auto_download_missing_movies_task" in tasks
    assert "miramedia.scheduler:auto_download_missing_episodes_task" in tasks


def test_observe_feeds_disabled_by_default():
    from miramedia.config import MiraMediaConfig

    assert MiraMediaConfig().misc.release_feeds_enabled is False
