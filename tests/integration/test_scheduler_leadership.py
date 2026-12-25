"""PostgreSQL integration tests for scheduler advisory leadership."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from miramedia.advisory_locks import SCHEDULER_ADVISORY_LOCK_KEY
from miramedia.scheduler_leadership import (
    acquire_scheduler_leadership,
    release_scheduler_leadership,
    verify_scheduler_leadership,
)

pytestmark = pytest.mark.integration


class _ConnectionScalarFailureProxy:
    """Make scalar fail; forward invalidate and close to the real connection."""

    def __init__(self, connection) -> None:
        self._connection = connection

    async def scalar(self, *_args, **_kwargs):
        msg = "forced unlock failure"
        raise RuntimeError(msg)

    async def invalidate(self):
        await self._connection.invalidate()

    async def close(self):
        await self._connection.close()


async def _try_lock(conn) -> bool:
    return bool(
        await conn.scalar(
            text("SELECT pg_try_advisory_lock(:key)"),
            {"key": SCHEDULER_ADVISORY_LOCK_KEY},
        )
    )


def test_owner_commits_and_competitor_waits_after_idle_timeout(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        owner_engine = create_async_engine(integration_db_url)
        competitor_engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", owner_engine)
        try:
            leadership = await acquire_scheduler_leadership()
            assert leadership.is_leader
            owner_conn = leadership.connection
            assert owner_conn is not None
            pid_row = leadership.backend_pid or await owner_conn.scalar(
                text("SELECT pg_backend_pid()")
            )
            await owner_conn.execute(
                text("SET idle_in_transaction_session_timeout = '200ms'")
            )
            async with competitor_engine.connect() as observer:
                state = await observer.scalar(
                    text(
                        """
                        SELECT state
                        FROM pg_stat_activity
                        WHERE pid = :pid
                        """
                    ),
                    {"pid": pid_row},
                )
            assert state == "idle"
            await asyncio.sleep(0.35)
            async with competitor_engine.connect() as competitor:
                assert not await _try_lock(competitor)
            assert await owner_conn.scalar(
                text(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM pg_locks
                        WHERE locktype = 'advisory'
                          AND pid = :pid
                          AND granted
                    )
                    """
                ),
                {"pid": pid_row},
            )
            await release_scheduler_leadership(leadership)
        finally:
            await owner_engine.dispose()
            await competitor_engine.dispose()

    run_async(_run())


def test_session_end_allows_competitor_acquire(
    integration_db_url: str,
    run_async,
) -> None:
    async def _run() -> None:
        engine = create_async_engine(integration_db_url)
        try:
            async with engine.connect() as owner:
                assert await _try_lock(owner)
                await owner.commit()
            async with engine.connect() as competitor:
                assert await _try_lock(competitor)
                await competitor.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": SCHEDULER_ADVISORY_LOCK_KEY},
                )
        finally:
            await engine.dispose()

    run_async(_run())


def test_uncertain_release_invalidates_pooled_session(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        try:
            leadership = await acquire_scheduler_leadership()
            assert leadership.is_leader
            connection = leadership.connection
            assert connection is not None

            leadership.connection = _ConnectionScalarFailureProxy(connection)
            await release_scheduler_leadership(leadership)

            async with engine.connect() as competitor:
                assert await _try_lock(competitor)
                await competitor.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": SCHEDULER_ADVISORY_LOCK_KEY},
                )
        finally:
            await engine.dispose()

    run_async(_run())


def test_normal_release_leaves_no_residual_lock(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        try:
            leadership = await acquire_scheduler_leadership()
            assert leadership.is_leader
            await release_scheduler_leadership(leadership)
            async with engine.connect() as checkout:
                assert await _try_lock(checkout)
                await checkout.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": SCHEDULER_ADVISORY_LOCK_KEY},
                )
        finally:
            await engine.dispose()

    run_async(_run())


def test_verify_reports_loss_after_backend_terminated(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        try:
            leadership = await acquire_scheduler_leadership()
            assert leadership.is_leader
            connection = leadership.connection
            assert connection is not None
            pid = await connection.scalar(text("SELECT pg_backend_pid()"))
            async with engine.connect() as killer:
                await killer.execute(
                    text("SELECT pg_terminate_backend(:pid)"),
                    {"pid": pid},
                )
            assert not await verify_scheduler_leadership(leadership)
        finally:
            await engine.dispose()

    run_async(_run())
