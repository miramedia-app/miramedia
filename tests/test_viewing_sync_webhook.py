"""The message of a media server only starts a run."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from miramedia import scheduler
from miramedia.config import MiraMediaConfig
from miramedia.main import app
from miramedia.rate_limit import SlidingWindowLimiter
from miramedia.viewing_sync import router

URL = "/api/v1/viewing-sync/webhook"
SECRET = "a-long-test-secret"


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    cfg = MiraMediaConfig().viewing_sync
    monkeypatch.setattr(cfg, "enabled", True)
    monkeypatch.setattr(cfg.jellyfin, "webhook_secret", SECRET)
    monkeypatch.setattr(router, "_webhook_limiter", SlidingWindowLimiter(3, 60))
    start = AsyncMock()
    monkeypatch.setattr(
        type(scheduler.jellyfin_viewing_state_dry_run_task), "enqueue_once", start
    )
    return start


def _post(secret: str | None) -> int:
    headers = {} if secret is None else {"X-MiraMedia-Secret": secret}
    # The text of the plugin is not always JSON.
    return TestClient(app).post(URL, headers=headers, content=b"{broken").status_code


def test_only_the_secret_starts_a_run(started: AsyncMock) -> None:
    assert [_post("wrong"), _post(None)] == [401, 401]
    started.assert_not_awaited()
    assert _post(SECRET) == 202
    started.assert_awaited_once()
    assert _post(SECRET) == 429


def test_the_secret_can_be_in_the_address(started: AsyncMock) -> None:
    client = TestClient(app)
    assert client.post(URL, params={"secret": "wrong"}).status_code == 401
    assert client.post(URL, params={"secret": SECRET}).status_code == 202
    started.assert_awaited_once()


def test_the_webhook_is_off_without_a_secret(
    started: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MiraMediaConfig().viewing_sync.jellyfin, "webhook_secret", "")
    assert _post("") == 404
    started.assert_not_awaited()
