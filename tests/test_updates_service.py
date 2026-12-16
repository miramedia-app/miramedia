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
            enabled=True, repo="owner/repo", include_prereleases=False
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
