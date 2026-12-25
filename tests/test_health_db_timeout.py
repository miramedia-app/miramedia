"""Health checks must fail fast on a stalled Postgres and stay quiet."""

from __future__ import annotations

import asyncio
import logging
from typing import Self
from unittest.mock import MagicMock, patch

import pytest

from miramedia.core import router as core_router
from miramedia.core.router import (
    HEALTH_DB_TIMEOUT_SECONDS,
    _detailed_health,
    _run_health_db_query,
)


class _HangingConnect:
    async def __aenter__(self):
        await asyncio.sleep(30)
        msg = "connect should have been timed out"
        raise AssertionError(msg)

    async def __aexit__(self, *_args):
        return False


class _HangingEngine:
    def connect(self):
        return _HangingConnect()


def test_health_db_query_times_out_hanging_connect() -> None:
    with pytest.raises(TimeoutError):
        asyncio.run(_run_health_db_query(_HangingEngine(), "SELECT 1", seconds=0.05))


def test_detailed_health_db_connect_timeout_is_quiet(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    engine = MagicMock()
    engine.connect.side_effect = lambda: _HangingConnect()
    pool = MagicMock()
    pool.size.return_value = 1
    pool.checkedout.return_value = 0
    pool.overflow.return_value = 0
    request_engine = MagicMock(pool=pool)

    with (
        patch("miramedia.core.router.HEALTH_DB_TIMEOUT_SECONDS", 0.05),
        patch("miramedia.database.healthcheck_engine", engine),
        patch("miramedia.database.get_engine", return_value=request_engine),
        patch("miramedia.database.background_engine", None),
        patch("miramedia.database.export_pool_gauges"),
        patch("miramedia.core.router._get_expected_alembic_head", return_value="abc"),
        patch("miramedia.metadata.cache.get_all_cache_stats", return_value={}),
    ):
        payload = asyncio.run(_detailed_health())

    assert payload["db"]["ok"] is False
    assert payload["db"]["error"] == "timeout"
    assert payload["alembic"]["ok"] is False
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings
    assert all(r.exc_info is None for r in warnings)


def test_health_db_timeout_constant_is_under_docker_probe() -> None:
    assert HEALTH_DB_TIMEOUT_SECONDS <= 3


class _CountingEngine:
    """Healthy engine that counts the connections it hands out."""

    def __init__(self) -> None:
        self.connections = 0

    def connect(self) -> Self:
        self.connections += 1
        return self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False

    async def execute(self, _statement: object) -> MagicMock:
        await asyncio.sleep(0.01)
        result = MagicMock()
        result.first.return_value = ("abc",)
        return result


@pytest.fixture
def healthy_engine(monkeypatch: pytest.MonkeyPatch) -> _CountingEngine:
    engine = _CountingEngine()
    monkeypatch.setattr("miramedia.database.healthcheck_engine", engine)
    monkeypatch.setattr("miramedia.database.get_engine", lambda: None)
    monkeypatch.setattr("miramedia.database.background_engine", None)
    monkeypatch.setattr(core_router, "_get_expected_alembic_head", lambda: "abc")
    # Isolate the shared result, so that it cannot leak into or out of a test.
    monkeypatch.setattr(core_router, "_health_result", None, raising=False)
    monkeypatch.setattr(core_router, "_health_lock", asyncio.Lock(), raising=False)
    return engine


def test_many_anonymous_health_calls_share_one_probe(
    healthy_engine: _CountingEngine,
) -> None:
    async def run() -> list:
        first = await asyncio.gather(*(core_router.hello_world() for _ in range(20)))
        return [*first, await core_router.hello_world()]

    results = asyncio.run(run())

    assert all(r.db.ok and r.alembic.ok for r in results)
    # One probe opens two connections: the ping and the schema revision.
    assert healthy_engine.connections == 2


def test_health_result_expires(
    healthy_engine: _CountingEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core_router, "HEALTH_RESULT_TTL_SECONDS", 0.0, raising=False)

    async def run() -> tuple:
        before = await core_router.hello_world()
        monkeypatch.setattr("miramedia.database.healthcheck_engine", None)
        return before, await core_router.hello_world()

    before, after = asyncio.run(run())

    assert healthy_engine.connections == 2
    assert before.db.ok is True
    assert after.db.ok is False
