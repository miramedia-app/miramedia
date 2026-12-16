"""PostgreSQL 17 checks for notification delivery health storage and reads."""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from miramedia.diagnostics.notifications import get_notification_delivery_diagnostics
from miramedia.notifications.delivery_health import (
    DeliveryObservation,
    build_delivery_health_upsert,
    write_delivery_health_batch,
)
from miramedia.notifications.provider_snapshot import (
    ProviderBuildCapture,
    swap_provider_snapshot_for_tests,
)
from miramedia.notifications.service_providers.gotify import (
    GotifyNotificationServiceProvider,
)
from miramedia.settings.reload import set_local_committed_revision
from miramedia.settings.service import apply_live_config_from_overrides
from tests.integration._db_url import alembic_sync_url, assert_safe_integration_database

pytestmark = pytest.mark.integration

_REPO_ROOT = Path(__file__).resolve().parents[2]
_REVISION = "e2f3a4b5c6d7"
_COLUMNS = {
    "provider_id": ("text", "NO"),
    "outcome": ("text", "NO"),
    "error_class": ("text", "YES"),
    "attempt_revision": ("integer", "NO"),
    "generation": ("bigint", "NO"),
    "observed_at": ("timestamp with time zone", "NO"),
}
_CHECKS = {
    "ck_notification_delivery_health_provider_outcome",
    "ck_notification_delivery_health_error_class",
    "ck_notification_delivery_health_attempt_revision",
    "ck_notification_delivery_health_generation",
}


def _obs(
    provider_id: Any,
    outcome: Any = "success",
    error_class: str | None = None,
    revision: int = 1,
) -> DeliveryObservation:
    return DeliveryObservation(
        provider_id=provider_id,
        outcome=outcome,
        error_class=error_class,
        attempt_revision=revision,
    )


@pytest.fixture
def background_sessions(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> async_sessionmaker[AsyncSession]:
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", session_factory)
    return session_factory


async def _rows(engine: AsyncEngine) -> dict[str, dict[str, Any]]:
    async with engine.connect() as conn:
        result = await conn.execute(
            text("SELECT * FROM notification_delivery_health ORDER BY provider_id")
        )
        return {row["provider_id"]: dict(row) for row in result.mappings()}


async def _db_now(engine: AsyncEngine) -> Any:
    async with engine.connect() as conn:
        return await conn.scalar(text("SELECT clock_timestamp()"))


@pytest.mark.usefixtures("background_sessions")
def test_upsert_increments_generation_with_database_time(
    integration_engine: AsyncEngine,
    run_async: Callable,
) -> None:
    async def run() -> None:
        before = await _db_now(integration_engine)
        await write_delivery_health_batch(
            [
                _obs("suppression", "suppressed"),
                _obs("email"),
                _obs("gotify", "failure", "TimeoutError"),
                _obs("ntfy"),
                _obs("pushover", "failure", "ProviderReturnedFalse"),
            ]
        )
        first = await _rows(integration_engine)
        middle = await _db_now(integration_engine)
        await write_delivery_health_batch([_obs("email", "failure", "OSError", 2)])
        second = await _rows(integration_engine)
        after = await _db_now(integration_engine)

        assert set(first) == {"email", "gotify", "ntfy", "pushover", "suppression"}
        assert {row["generation"] for row in first.values()} == {1}
        for row in first.values():
            assert before <= row["observed_at"] <= middle
        assert second["email"]["generation"] == 2
        assert second["email"]["outcome"] == "failure"
        assert second["email"]["error_class"] == "OSError"
        assert second["email"]["attempt_revision"] == 2
        assert middle <= second["email"]["observed_at"] <= after
        assert second["gotify"] == first["gotify"]
        assert len(second) == 5

    run_async(run())


@pytest.mark.usefixtures("background_sessions")
def test_two_sessions_on_same_id_keep_last_committed_update(
    integration_engine: AsyncEngine,
    make_session: Callable[[], AsyncSession],
    run_async: Callable,
) -> None:
    async def _blocked_on_lock(pid: int) -> None:
        async with integration_engine.connect() as conn:
            for _ in range(500):
                waiting = await conn.scalar(
                    text(
                        "SELECT wait_event_type = 'Lock' FROM pg_stat_activity "
                        "WHERE pid = :pid"
                    ),
                    {"pid": pid},
                )
                if waiting:
                    return
                await asyncio.sleep(0.01)
        pytest.fail("second writer never waited on the row lock")

    async def run() -> None:
        await write_delivery_health_batch([_obs("email")])
        first = make_session()
        second = make_session()
        await first.execute(
            build_delivery_health_upsert([_obs("email", "failure", "OSError", 2)])
        )
        second_pid = await second.scalar(text("SELECT pg_backend_pid()"))

        async def second_write() -> None:
            await second.execute(
                build_delivery_health_upsert([_obs("email", "success", None, 3)])
            )
            await second.commit()

        pending = asyncio.create_task(second_write())
        await _blocked_on_lock(int(second_pid))
        assert not pending.done()
        await first.commit()
        await pending

        row = (await _rows(integration_engine))["email"]
        assert row["generation"] == 3
        assert row["outcome"] == "success"
        assert row["error_class"] is None
        assert row["attempt_revision"] == 3

    run_async(run())


@pytest.mark.parametrize(
    ("provider_id", "outcome", "error_class", "revision", "generation"),
    [
        ("webhook", "success", None, 0, 1),
        ("email", "suppressed", None, 0, 1),
        ("suppression", "success", None, 0, 1),
        ("email", "failure", None, 0, 1),
        ("email", "success", "OSError", 0, 1),
        ("suppression", "suppressed", "OSError", 0, 1),
        ("email", "failure", "bad-name", 0, 1),
        ("email", "failure", "E" * 129, 0, 1),
        ("email", "success", None, -1, 1),
        ("email", "success", None, 0, 0),
    ],
)
def test_database_checks_reject_invalid_rows(
    integration_engine: AsyncEngine,
    run_async: Callable,
    provider_id: str,
    outcome: str,
    error_class: str | None,
    revision: int,
    generation: int,
) -> None:
    async def run() -> None:
        async with integration_engine.connect() as conn:
            with pytest.raises(IntegrityError):
                await conn.execute(
                    text(
                        "INSERT INTO notification_delivery_health "
                        "(provider_id, outcome, error_class, attempt_revision, "
                        "generation) VALUES (:p, :o, :e, :r, :g)"
                    ),
                    {
                        "p": provider_id,
                        "o": outcome,
                        "e": error_class,
                        "r": revision,
                        "g": generation,
                    },
                )

    run_async(run())


@pytest.mark.usefixtures("background_sessions")
def test_read_uses_database_time_and_survives_engine_restart(
    integration_db_url: str,
    integration_engine: AsyncEngine,
    run_async: Callable,
) -> None:
    apply_live_config_from_overrides(
        {"notifications": {"gotify": {"enabled": True, "url": "https://g.test"}}}
    )
    gotify = GotifyNotificationServiceProvider.__new__(
        GotifyNotificationServiceProvider
    )

    async def run() -> None:
        async with integration_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO system_config_override (id, overrides, revision) "
                    "VALUES (1, '{}'::jsonb, 4)"
                )
            )
        await write_delivery_health_batch([_obs("gotify", revision=4)])
        await write_delivery_health_batch([_obs("suppression", "suppressed", None, 4)])

        swap_provider_snapshot_for_tests(ProviderBuildCapture((gotify,), 4))
        set_local_committed_revision(4)

        # A fresh engine stands in for a restarted process.
        restarted = create_async_engine(integration_db_url, poolclass=NullPool)
        try:
            factory = async_sessionmaker(restarted, expire_on_commit=False)
            report = await get_notification_delivery_diagnostics(factory)
            assert report.status == "ok"
            assert report.reader_aligned is True
            assert report.db_now is not None
            gotify_report = report.providers[1]  # type: ignore[index]
            assert gotify_report.delivery == "success"
            assert gotify_report.observed_at is not None
            assert gotify_report.observed_at <= report.db_now
            assert report.db_now - gotify_report.observed_at < timedelta(minutes=5)
            assert report.suppression is not None
            assert report.suppression.state == "suppressed"

            async with integration_engine.begin() as conn:
                await conn.execute(
                    text("UPDATE system_config_override SET revision = 5 WHERE id = 1")
                )
            lagging = await get_notification_delivery_diagnostics(factory)
            assert lagging.reader_aligned is False

            swap_provider_snapshot_for_tests(ProviderBuildCapture((gotify,), 5))
            set_local_committed_revision(5)
            moved = await get_notification_delivery_diagnostics(factory)
            assert moved.reader_aligned is True
            assert moved.providers[1].delivery == "stale"  # type: ignore[index]
            assert moved.providers[1].revision_matches is False  # type: ignore[index]
            assert moved.suppression is not None
            assert moved.suppression.state == "stale"
        finally:
            await restarted.dispose()

    run_async(run())


# ---- migration roundtrip ------------------------------------------------------------


def _alembic(sync_url: str, *args: str) -> None:
    proc = subprocess.run(  # noqa: S603
        [
            "uv",
            "run",
            "--python",
            "3.13",
            "--no-sync",
            "python",
            "-m",
            "alembic",
            *args,
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=_REPO_ROOT,
        env={**os.environ, "UV_NO_SYNC": "1", "DATABASE_URL": sync_url},
    )
    assert proc.returncode == 0, f"alembic {' '.join(args)} failed:\n{proc.stderr}"


def _script() -> ScriptDirectory:
    cfg = Config(str(_REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_REPO_ROOT / "alembic"))
    return ScriptDirectory.from_config(cfg)


def _schema(sync_url: str) -> tuple[set[str], dict[str, tuple[str, str]], set[str]]:
    engine = create_engine(sync_url, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            tables = set(
                conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                ).scalars()
            )
            columns = {
                row.column_name: (row.data_type, row.is_nullable)
                for row in conn.execute(
                    text(
                        "SELECT column_name, data_type, is_nullable "
                        "FROM information_schema.columns "
                        "WHERE table_name = 'notification_delivery_health'"
                    )
                )
            }
            checks = (
                set(
                    conn.execute(
                        text(
                            "SELECT conname FROM pg_constraint "
                            "WHERE conrelid = 'notification_delivery_health'::regclass "
                            "AND contype = 'c'"
                        )
                    ).scalars()
                )
                if "notification_delivery_health" in tables
                else set()
            )
    finally:
        engine.dispose()
    return tables, columns, checks


def test_migration_downgrade_removes_only_this_table(
    integration_db_url: str,
) -> None:
    assert_safe_integration_database(integration_db_url)
    sync_url = alembic_sync_url(integration_db_url)
    script = _script()
    (head,) = script.get_heads()
    revision = script.get_revision(_REVISION)
    assert revision is not None
    down_revision = revision.down_revision
    assert isinstance(down_revision, str)

    tables_at_head, columns, checks = _schema(sync_url)
    assert "notification_delivery_health" in tables_at_head
    assert columns == _COLUMNS
    assert checks == _CHECKS

    try:
        # Compare against this revision, not head: later migrations add tables too.
        _alembic(sync_url, "downgrade", _REVISION)
        tables_at_revision, _columns, _checks = _schema(sync_url)
        _alembic(sync_url, "downgrade", down_revision)
        tables_down, _columns, _checks = _schema(sync_url)
        assert tables_at_revision - tables_down == {"notification_delivery_health"}
        assert tables_down - tables_at_revision == set()

        _alembic(sync_url, "upgrade", "head")
        tables_up, columns_up, checks_up = _schema(sync_url)
        assert tables_up == tables_at_head
        assert columns_up == _COLUMNS
        assert checks_up == _CHECKS
    finally:
        _alembic(sync_url, "upgrade", "head")
        engine = create_engine(sync_url, poolclass=NullPool)
        try:
            with engine.connect() as conn:
                version = conn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
        finally:
            engine.dispose()
        assert version == head
