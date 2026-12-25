"""UpdateService.get_update_info decisions that do not need GitHub."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from miramedia.updates import service as update_service
from miramedia.updates.service import UpdateService, _UpdateCheckCache


@pytest.mark.parametrize("development", [False, True])
def test_newer_release_is_reported_only_outside_development(
    monkeypatch: pytest.MonkeyPatch, development: bool
) -> None:
    config = SimpleNamespace(
        updates=SimpleNamespace(
            enabled=True,
            repo="owner/repo",
            include_prereleases=False,
            cache_ttl_seconds=60,
        ),
        misc=SimpleNamespace(development=development),
    )
    monkeypatch.setattr(update_service, "MiraMediaConfig", lambda: config)
    monkeypatch.setattr(update_service, "APP_VERSION", "1.0.0")
    # Bypass the singleton so the test owns a fresh cache.
    svc = object.__new__(UpdateService)
    svc._cache = _UpdateCheckCache(ttl_seconds=60)
    monkeypatch.setattr(svc, "_fetch_latest_release", lambda: {"tag_name": "v2.0.0"})

    info = svc.get_update_info(force=True)

    assert info.current_version == "1.0.0"
    assert info.latest_version == "2.0.0"
    assert info.update_available is not development


@pytest.fixture
def checker(monkeypatch: pytest.MonkeyPatch) -> tuple[UpdateService, SimpleNamespace]:
    updates = SimpleNamespace(
        enabled=True,
        repo="owner/repo",
        include_prereleases=False,
        cache_ttl_seconds=60,
    )
    config = SimpleNamespace(updates=updates, misc=SimpleNamespace(development=False))
    monkeypatch.setattr(update_service, "MiraMediaConfig", lambda: config)
    monkeypatch.setattr(update_service, "APP_VERSION", "1.0.0")
    svc = object.__new__(UpdateService)
    svc._cache = _UpdateCheckCache(ttl_seconds=60)
    return svc, updates


def test_failed_manual_check_does_not_show_the_older_result(
    monkeypatch: pytest.MonkeyPatch,
    checker: tuple[UpdateService, SimpleNamespace],
) -> None:
    svc, _updates = checker
    monkeypatch.setattr(svc, "_fetch_latest_release", lambda: {"tag_name": "v2.0.0"})
    assert svc.get_update_info().latest_version == "2.0.0"

    monkeypatch.setattr(svc, "_fetch_latest_release", lambda: None)

    assert svc.get_update_info(force=True).latest_version is None
    failed = svc.get_update_info()
    assert failed.latest_version is None
    # The page can still say when the last successful check was.
    assert failed.last_success_at is not None
    assert failed.last_checked_at is not None
    assert failed.last_checked_at >= failed.last_success_at


def test_changed_cache_time_applies_without_a_restart(
    monkeypatch: pytest.MonkeyPatch,
    checker: tuple[UpdateService, SimpleNamespace],
) -> None:
    svc, updates = checker
    tags = iter(["v2.0.0", "v3.0.0"])
    monkeypatch.setattr(svc, "_fetch_latest_release", lambda: {"tag_name": next(tags)})
    assert svc.get_update_info().latest_version == "2.0.0"
    assert svc.get_update_info().latest_version == "2.0.0"

    updates.cache_ttl_seconds = 5

    assert svc.get_update_info().latest_version == "3.0.0"
