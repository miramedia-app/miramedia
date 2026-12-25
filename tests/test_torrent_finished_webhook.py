"""The message of a download client only starts the check for finished downloads."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from miramedia import scheduler
from miramedia.config import MiraMediaConfig
from miramedia.main import app
from miramedia.rate_limit import SlidingWindowLimiter
from miramedia.torrents import router

SECRET = "a-long-test-secret"


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    monkeypatch.setattr(MiraMediaConfig().torrents, "webhook_secret", SECRET)
    monkeypatch.setattr(router, "_webhook_limiter", SlidingWindowLimiter(3, 60))
    start = AsyncMock()
    monkeypatch.setattr(
        type(scheduler.detect_finished_downloads_task), "enqueue_once", start
    )
    return start


def _post(secret: str | None) -> int:
    headers = {} if secret is None else {"X-MiraMedia-Secret": secret}
    return (
        TestClient(app)
        .post("/api/v1/torrents/client-finished", headers=headers, content=b"{broken")
        .status_code
    )


def test_only_the_secret_starts_the_check(started: AsyncMock) -> None:
    assert [_post("wrong"), _post(None)] == [401, 401]
    started.assert_not_awaited()
    assert _post(SECRET) == 202
    started.assert_awaited_once()
    assert _post(SECRET) == 429


def test_the_webhook_is_off_without_a_secret(
    started: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MiraMediaConfig().torrents, "webhook_secret", "")
    assert _post("") == 404
    started.assert_not_awaited()
