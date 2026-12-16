"""DB-free unit tests for scheduler worker health state derivation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import DateTime
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateColumn
from sqlalchemy.sql.elements import TextClause

from miramedia.scheduler_worker_health import (
    STALE_AFTER_SECONDS,
    SchedulerWorkerHealth,
    age_seconds_floor,
    derive_worker_state,
    normalize_error_class,
    public_error_class,
    public_stop_reason,
)


def _dt(seconds: float = 0) -> datetime:
    return datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC) + timedelta(seconds=seconds)


def test_fresh_running_is_healthy() -> None:
    observed = _dt()
    now = observed + timedelta(seconds=44, milliseconds=900)
    assert derive_worker_state("running", observed, now) == "healthy"


def test_exactly_45_seconds_is_still_fresh() -> None:
    observed = _dt()
    now = observed + timedelta(seconds=45)
    assert derive_worker_state("running", observed, now) == "healthy"
    assert derive_worker_state("starting", observed, now) == "starting"


def test_45_point_1_seconds_is_stale() -> None:
    observed = _dt()
    now = observed + timedelta(seconds=45, milliseconds=100)
    assert derive_worker_state("running", observed, now) == "stale"


def test_failed_and_stopped_never_expire() -> None:
    observed = _dt()
    now = observed + timedelta(days=1)
    assert derive_worker_state("failed", observed, now) == "failed"
    assert derive_worker_state("stopped", observed, now) == "stopped"


def test_missing_inputs_are_unknown() -> None:
    observed = _dt()
    now = _dt(1)
    assert derive_worker_state(None, observed, now) == "unknown"
    assert derive_worker_state("running", None, now) == "unknown"
    assert derive_worker_state("running", observed, None) == "unknown"


def test_naive_timestamps_are_unknown() -> None:
    naive = datetime(2026, 1, 1, 12, 0, 0)  # noqa: DTZ001
    aware = _dt()
    assert derive_worker_state("running", naive, aware) == "unknown"


def test_age_floor_does_not_drive_state() -> None:
    observed = _dt()
    now = observed + timedelta(seconds=45, milliseconds=100)
    assert age_seconds_floor(observed, now) == 45
    assert derive_worker_state("running", observed, now) == "stale"


def test_sibling_timestamps_are_independent() -> None:
    fresh = _dt()
    stale_observed = _dt(-100)
    now = _dt()
    assert derive_worker_state("running", fresh, now) == "healthy"
    assert derive_worker_state("running", stale_observed, now) == "stale"


def test_normalize_error_class() -> None:
    assert normalize_error_class("RuntimeError") == "RuntimeError"
    assert normalize_error_class("bad-token!") == "InvalidErrorClass"
    assert public_error_class("failed", "bad-token!") == "InvalidErrorClass"
    assert public_error_class("healthy", "RuntimeError") is None


def test_public_stop_reason_sanitizes() -> None:
    assert public_stop_reason("stopped", "graceful") == "graceful"
    assert public_stop_reason("stopped", "bogus") is None
    assert public_stop_reason("healthy", "graceful") is None


def test_stale_after_constant() -> None:
    assert STALE_AFTER_SECONDS == 45


def test_observed_at_column_matches_migration() -> None:
    col = SchedulerWorkerHealth.__table__.c.observed_at
    assert col.nullable is False
    assert isinstance(col.type, DateTime)
    assert col.type.timezone is True
    assert col.server_default is not None
    assert isinstance(col.server_default.arg, TextClause)
    ddl = str(CreateColumn(col).compile(dialect=postgresql.dialect()))
    assert ddl == (
        "observed_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL"
    )
