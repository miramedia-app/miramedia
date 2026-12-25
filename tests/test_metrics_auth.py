"""Tests for the access rule of /api/v1/metrics."""

import pytest

from miramedia.config import MiraMediaConfig


@pytest.mark.parametrize(("public", "status"), [(False, 401), (True, 200)])
def test_anonymous_metrics_follow_the_live_setting(
    monkeypatch: pytest.MonkeyPatch, public: bool, status: int
) -> None:
    from fastapi.testclient import TestClient

    from miramedia.database import get_session
    from miramedia.main import app

    async def _stub_session():
        yield None

    # The setting changes after the app exists, as it does in the settings page.
    monkeypatch.setattr(MiraMediaConfig().misc, "metrics_public", public)
    app.dependency_overrides[get_session] = _stub_session
    try:
        client = TestClient(app, raise_server_exceptions=False)
        assert client.get("/api/v1/metrics").status_code == status
    finally:
        app.dependency_overrides.clear()
