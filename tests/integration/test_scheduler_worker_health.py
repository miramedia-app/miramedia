"""PostgreSQL integration tests for scheduler worker health fencing."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from miramedia.advisory_locks import SCHEDULER_ADVISORY_LOCK_KEY
from miramedia.diagnostics.scheduler import _collect_worker_health
from miramedia.scheduler_leadership import (
    acquire_scheduler_leadership,
    advisory_lock_halves,
    release_scheduler_leadership,
)
from miramedia.scheduler_worker_health import (
    WORKER_ROLES,
    _execute_epoch_bump,
    _try_confirm_or_bump,
    publish_running,
    publish_starting_on_leadership,
    publish_terminal_health,
)
from miramedia.startup import SchedulerContext

pytestmark = pytest.mark.integration


async def _count_rows(engine, token: uuid.UUID | None = None) -> int:
    async with engine.connect() as conn:
        if token is None:
            row = await conn.scalar(
                text("SELECT count(*) FROM scheduler_worker_health")
            )
        else:
            row = await conn.scalar(
                text(
                    "SELECT count(*) FROM scheduler_worker_health "
                    "WHERE owner_token = :token"
                ),
                {"token": token},
            )
        return int(row or 0)


def _bind_background_sessions(
    integration_db_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bg_engine = create_async_engine(integration_db_url, poolclass=NullPool)
    factory = async_sessionmaker(bg_engine, expire_on_commit=False)
    monkeypatch.setattr(
        "miramedia.scheduler_worker_health.SessionLocalBackground",
        factory,
    )


async def _max_epoch(engine) -> int:
    async with engine.connect() as conn:
        value = await conn.scalar(
            text("SELECT MAX(owner_epoch) FROM scheduler_worker_health")
        )
        return int(value or 0)


def test_non_owner_bump_writes_zero_rows(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        leadership = await acquire_scheduler_leadership()
        assert leadership.is_leader
        conn = leadership.connection
        assert conn is not None
        other = await engine.connect()
        try:
            token = uuid.uuid4()
            classid, objid = advisory_lock_halves(SCHEDULER_ADVISORY_LOCK_KEY)
            await other.execution_options(isolation_level="AUTOCOMMIT")
            await other.execute(
                text(
                    """
                    INSERT INTO scheduler_worker_health (
                        role, phase, owner_epoch, owner_token, observed_at
                    )
                    SELECT roles.role, 'starting', 1, :token, clock_timestamp()
                    FROM (VALUES ('tasks')) AS roles(role)
                    WHERE EXISTS (
                        SELECT 1 FROM pg_locks
                        WHERE locktype = 'advisory'
                          AND pid = pg_backend_pid()
                          AND granted
                          AND classid = :classid
                          AND objid = :objid
                    )
                    """
                ),
                {"token": token, "classid": classid, "objid": objid},
            )
            assert await _count_rows(engine) == 0
            await _execute_epoch_bump(conn, uuid.uuid4())
            assert len(WORKER_ROLES) == await _count_rows(engine)
        finally:
            await release_scheduler_leadership(leadership)
            await other.close()
            await engine.dispose()

    run_async(_run())


def test_stale_token_cannot_update_running(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        _bind_background_sessions(integration_db_url, monkeypatch)
        leadership = await acquire_scheduler_leadership()
        conn = leadership.connection
        assert conn is not None
        owner_token = uuid.uuid4()
        await _execute_epoch_bump(conn, owner_token)
        stale_token = uuid.uuid4()
        ctx = SchedulerContext()
        ctx.health_token = stale_token
        ctx.health_started_roles = set(WORKER_ROLES)
        ctx.task_runtime_task = None
        await publish_terminal_health(ctx)
        async with engine.connect() as check:
            phases = await check.execute(
                text(
                    "SELECT phase FROM scheduler_worker_health "
                    "WHERE owner_token = :token"
                ),
                {"token": owner_token},
            )
            assert phases.rowcount == len(WORKER_ROLES)
            for mapping in phases.mappings():
                assert mapping["phase"] != "stopped"
        await release_scheduler_leadership(leadership)
        await engine.dispose()

    run_async(_run())


def test_unknown_outcome_readback_confirms_same_candidate(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        leadership = await acquire_scheduler_leadership()
        conn = leadership.connection
        assert conn is not None
        token = uuid.uuid4()
        try:
            await _execute_epoch_bump(conn, token)
            epoch_after_bump = await _max_epoch(engine)
            ctx = SchedulerContext()
            ctx.health_candidate_token = token
            ctx.scheduler_leadership = leadership
            await publish_starting_on_leadership(leadership, ctx)
            assert ctx.health_token == token
            assert ctx.health_epoch == epoch_after_bump
            assert await _max_epoch(engine) == epoch_after_bump
        finally:
            await release_scheduler_leadership(leadership)
            await engine.dispose()

    run_async(_run())


def test_former_leader_running_write_does_not_fence_new_owner(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        _bind_background_sessions(integration_db_url, monkeypatch)
        first = await acquire_scheduler_leadership()
        first_conn = first.connection
        assert first_conn is not None
        first_token = uuid.uuid4()
        try:
            await _execute_epoch_bump(first_conn, first_token)
            await release_scheduler_leadership(first)
            second = await acquire_scheduler_leadership()
            second_conn = second.connection
            assert second_conn is not None
            second_token = uuid.uuid4()
            try:
                await _execute_epoch_bump(second_conn, second_token)
                stale_ctx = SchedulerContext()
                stale_ctx.health_token = first_token
                stale_ctx.health_started_roles = set(WORKER_ROLES)
                stale_ctx.loop_task = None
                await publish_running(stale_ctx)
                async with engine.connect() as check:
                    rows = await check.execute(
                        text(
                            """
                            SELECT owner_token::text, phase
                            FROM scheduler_worker_health
                            ORDER BY role
                            """
                        )
                    )
                    for mapping in rows.mappings():
                        assert mapping["owner_token"] == str(second_token)
                        assert mapping["phase"] == "starting"
            finally:
                await release_scheduler_leadership(second)
        finally:
            await engine.dispose()

    run_async(_run())


def test_confirm_without_second_epoch_bump(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        leadership = await acquire_scheduler_leadership()
        conn = leadership.connection
        assert conn is not None
        token = uuid.uuid4()
        try:
            await _execute_epoch_bump(conn, token)
            epoch_after_first = await _max_epoch(engine)
            confirmed, _epoch = await _try_confirm_or_bump(conn, token)
            assert confirmed
            epoch_after_confirm = await _max_epoch(engine)
            assert epoch_after_confirm == epoch_after_first
        finally:
            await release_scheduler_leadership(leadership)
            await engine.dispose()

    run_async(_run())


def test_leader_handoff_increments_epoch_and_replaces_token(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        first = await acquire_scheduler_leadership()
        first_conn = first.connection
        assert first_conn is not None
        first_token = uuid.uuid4()
        try:
            await _execute_epoch_bump(first_conn, first_token)
            epoch_first = await _max_epoch(engine)
            await release_scheduler_leadership(first)
            second = await acquire_scheduler_leadership()
            second_conn = second.connection
            assert second_conn is not None
            second_token = uuid.uuid4()
            try:
                await _execute_epoch_bump(second_conn, second_token)
                epoch_second = await _max_epoch(engine)
                assert epoch_second == epoch_first + 1
                async with engine.connect() as check:
                    tokens = await check.execute(
                        text(
                            "SELECT DISTINCT owner_token::text "
                            "FROM scheduler_worker_health"
                        )
                    )
                    distinct = {row[0] for row in tokens}
                    assert distinct == {str(second_token)}
            finally:
                await release_scheduler_leadership(second)
        finally:
            await engine.dispose()

    run_async(_run())


def test_terminal_write_records_failed_and_fail_stop_roles(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        _bind_background_sessions(integration_db_url, monkeypatch)
        leadership = await acquire_scheduler_leadership()
        conn = leadership.connection
        assert conn is not None
        token = uuid.uuid4()
        try:
            await _execute_epoch_bump(conn, token)
            await conn.execute(
                text(
                    """
                    UPDATE scheduler_worker_health
                    SET phase = 'running', observed_at = clock_timestamp()
                    WHERE owner_token = :token
                    """
                ),
                {"token": token},
            )
            ctx = SchedulerContext()
            ctx.health_token = token
            ctx.health_failed_role = "encode"
            ctx.health_failed_error_class = "RuntimeError"
            ctx.health_stop_reason = "fail_stop"
            ctx.health_started_roles = set(WORKER_ROLES)
            await publish_terminal_health(ctx)
            async with engine.connect() as check:
                rows = await check.execute(
                    text(
                        """
                        SELECT role, phase, stop_reason, error_class
                        FROM scheduler_worker_health
                        WHERE owner_token = :token
                        ORDER BY role
                        """
                    ),
                    {"token": token},
                )
                by_role = {str(m["role"]): m for m in rows.mappings()}
                assert by_role["encode"]["phase"] == "failed"
                assert by_role["encode"]["error_class"] == "RuntimeError"
                assert by_role["encode"]["stop_reason"] is None
                for role in WORKER_ROLES:
                    if role == "encode":
                        continue
                    assert by_role[role]["phase"] == "stopped"
                    assert by_role[role]["stop_reason"] == "fail_stop"
                    assert by_role[role]["error_class"] is None
        finally:
            await release_scheduler_leadership(leadership)
            await engine.dispose()

    run_async(_run())


def test_backdated_role_is_stale_while_sibling_stays_healthy(
    integration_db_url: str,
    run_async,
    monkeypatch: pytest.MonkeyPatch,
    db,
) -> None:
    async def _run() -> None:
        from miramedia import database

        engine = create_async_engine(integration_db_url)
        monkeypatch.setattr(database, "engine", engine)
        leadership = await acquire_scheduler_leadership()
        conn = leadership.connection
        assert conn is not None
        token = uuid.uuid4()
        try:
            await _execute_epoch_bump(conn, token)
            await conn.execute(
                text(
                    """
                    UPDATE scheduler_worker_health
                    SET phase = 'running', observed_at = clock_timestamp()
                    WHERE owner_token = :token
                    """
                ),
                {"token": token},
            )
            await conn.execute(
                text(
                    """
                    UPDATE scheduler_worker_health
                    SET observed_at = clock_timestamp() - interval '46 seconds'
                    WHERE owner_token = :token AND role = 'encode'
                    """
                ),
                {"token": token},
            )
            report = await _collect_worker_health(db)
            assert report.status == "ok"
            assert report.workers is not None
            encode = next(w for w in report.workers if w.role == "encode")
            tasks = next(w for w in report.workers if w.role == "tasks")
            assert encode.state == "stale"
            assert tasks.state == "healthy"
        finally:
            await release_scheduler_leadership(leadership)
            await engine.dispose()

    run_async(_run())
