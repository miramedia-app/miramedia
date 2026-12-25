"""Notification delivery diagnostics: derivation and the read-only route."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Self
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import miramedia.diagnostics.notifications as notifications_diagnostics
from miramedia.diagnostics.notifications import (
    DatabaseDeliveryState,
    DeliveryReadSnapshot,
    LocalDeliveryState,
    StoredHealthRow,
    background_session_factory,
    derive_delivery_report,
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

NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)
URL = "/api/v1/diagnostics/notifications"
_ROOT_FIELDS = {
    "status",
    "native_inbox_records_external_delivery",
    "stale_after_seconds",
    "db_now",
    "settings_revision",
    "reader_revision",
    "reader_aligned",
    "providers",
    "suppression",
}
_PROVIDER_FIELDS = {
    "provider_id",
    "configuration",
    "delivery",
    "attempted",
    "stored_outcome",
    "observed_at",
    "age_seconds",
    "error_class",
    "attempt_revision",
    "revision_matches",
}
_SUPPRESSION_FIELDS = {"state", "observed_at", "age_seconds"}


def _local(
    *,
    revision: int = 5,
    capture_revision: int | None = None,
    enabled: tuple[str, ...] = ("email", "gotify", "ntfy", "pushover"),
    built: tuple[str, ...] = ("email", "gotify", "ntfy", "pushover"),
) -> LocalDeliveryState:
    return LocalDeliveryState(
        reader_revision=revision,
        capture_revision=revision if capture_revision is None else capture_revision,
        enabled=frozenset(enabled),  # type: ignore[arg-type]
        built=frozenset(built),  # type: ignore[arg-type]
    )


def _row(
    outcome: str = "success",
    *,
    age: timedelta = timedelta(seconds=30),
    revision: int = 5,
    error_class: str | None = None,
) -> StoredHealthRow:
    return StoredHealthRow(
        outcome=outcome,
        error_class=error_class,
        attempt_revision=revision,
        observed_at=NOW - age,
    )


def _report(
    rows: dict[str, StoredHealthRow],
    *,
    local: LocalDeliveryState | None = None,
    settings_revision: int = 5,
) -> Any:
    return derive_delivery_report(
        DeliveryReadSnapshot(
            local=local or _local(),
            database=DatabaseDeliveryState(
                db_now=NOW,
                settings_revision=settings_revision,
                rows=tuple(rows.items()),
            ),
        )
    )


def _provider(report: Any, provider_id: str) -> Any:
    return next(p for p in report.providers if p.provider_id == provider_id)


# ---- derivation table -------------------------------------------------------------


def test_disabled_provider_hides_stored_row() -> None:
    report = _report(
        {"email": _row()},
        local=_local(enabled=("gotify",), built=("gotify",)),
    )
    email = _provider(report, "email")
    assert (email.configuration, email.delivery, email.attempted) == (
        "disabled",
        "unknown",
        False,
    )
    assert email.observed_at is None
    assert email.age_seconds is None
    assert email.stored_outcome is None
    assert email.attempt_revision is None


def test_missing_and_invalid_rows_are_unknown() -> None:
    report = _report({"gotify": _row("suppressed")})
    for provider_id in ("email", "gotify"):
        provider = _provider(report, provider_id)
        assert provider.delivery == "unknown"
        assert provider.attempted is False
        assert provider.observed_at is None


def test_future_timestamp_is_unknown_without_time() -> None:
    report = _report({"email": _row(age=timedelta(seconds=-1))})
    email = _provider(report, "email")
    assert email.delivery == "unknown"
    assert email.observed_at is None
    assert email.age_seconds is None


def test_success_stale_bound_uses_exact_age() -> None:
    report = _report(
        {
            "email": _row(age=timedelta(seconds=900)),
            "gotify": _row(age=timedelta(seconds=900, milliseconds=100)),
        }
    )
    at_bound = _provider(report, "email")
    past_bound = _provider(report, "gotify")
    assert (at_bound.delivery, at_bound.age_seconds) == ("success", 900)
    assert (past_bound.delivery, past_bound.age_seconds) == ("stale", 900)
    assert past_bound.stored_outcome == "success"
    assert past_bound.attempted is True


def test_failure_at_current_revision_stays_failure_regardless_of_age() -> None:
    report = _report(
        {"ntfy": _row("failure", age=timedelta(days=3), error_class="TimeoutError")}
    )
    ntfy = _provider(report, "ntfy")
    assert ntfy.delivery == "failure"
    assert ntfy.error_class == "TimeoutError"
    assert ntfy.revision_matches is True


def test_revision_mismatch_is_stale_and_hides_error_class() -> None:
    report = _report(
        {
            "pushover": _row("failure", revision=4, error_class="ConnectionError"),
            "email": _row(revision=6),
        }
    )
    pushover = _provider(report, "pushover")
    assert pushover.delivery == "stale"
    assert pushover.stored_outcome == "failure"
    assert pushover.error_class is None
    assert pushover.revision_matches is False
    assert pushover.attempt_revision == 4
    assert _provider(report, "email").delivery == "stale"


def test_enabled_unbuilt_uses_same_rules() -> None:
    report = _report(
        {"gotify": _row()},
        local=_local(enabled=("gotify",), built=()),
    )
    gotify = _provider(report, "gotify")
    assert (gotify.configuration, gotify.delivery) == ("enabled_unbuilt", "success")


def test_suppression_states() -> None:
    def state(row: StoredHealthRow | None) -> Any:
        rows = {} if row is None else {"suppression": row}
        return _report(rows).suppression

    assert state(None).state == "unknown"
    future = state(_row("suppressed", age=timedelta(seconds=-5)))
    assert (future.state, future.observed_at, future.age_seconds) == (
        "unknown",
        None,
        None,
    )
    mismatch = state(_row("suppressed", revision=4))
    assert (mismatch.state, mismatch.age_seconds) == ("stale", 30)
    old = state(_row("suppressed", age=timedelta(seconds=901)))
    assert (old.state, old.age_seconds) == ("stale", 901)
    current = state(_row("suppressed", age=timedelta(seconds=900)))
    assert current.state == "suppressed"


def test_suppression_never_refreshes_provider_freshness() -> None:
    report = _report(
        {
            "email": _row(age=timedelta(seconds=1000)),
            "suppression": _row("suppressed", age=timedelta(seconds=1)),
        }
    )
    assert _provider(report, "email").delivery == "stale"


@pytest.mark.parametrize(
    ("local", "settings_revision"),
    [
        (_local(revision=4), 5),
        (_local(revision=5, capture_revision=4), 5),
    ],
)
def test_unaligned_reader_reports_nothing_current(
    local: LocalDeliveryState, settings_revision: int
) -> None:
    report = _report(
        {"email": _row(revision=settings_revision)},
        local=local,
        settings_revision=settings_revision,
    )
    assert report.status == "ok"
    assert report.reader_aligned is False
    assert [p.provider_id for p in report.providers] == [
        "email",
        "gotify",
        "ntfy",
        "pushover",
        "webhook",
    ]
    for provider in report.providers:
        assert provider.configuration == "unknown"
        assert provider.delivery == "unknown"
        assert provider.attempted is False
        assert provider.observed_at is None
    assert report.suppression.state == "unknown"
    assert report.suppression.observed_at is None


# ---- route ------------------------------------------------------------------------


class _Result:
    def __init__(self, rows: list[dict[str, Any]] | None, scalar: Any = None) -> None:
        self._rows = rows or []
        self._scalar = scalar

    def mappings(self) -> _Result:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows

    def scalar_one(self) -> Any:
        return self._scalar


class _FakeDatabase:
    """Scripted reads for the one-statement snapshot and the revision recheck."""

    def __init__(
        self,
        *,
        revision: int,
        rows: list[dict[str, Any]],
        recheck_revision: int | None = None,
        fail: BaseException | None = None,
        after_snapshot: Callable[[], None] | None = None,
    ) -> None:
        self.revision = revision
        self.rows = rows
        self.recheck_revision = (
            revision if recheck_revision is None else recheck_revision
        )
        self.fail = fail
        self.after_snapshot = after_snapshot
        self.sessions = 0
        self.open_sessions = 0

    def __call__(self) -> _FakeDatabase:
        return self

    async def __aenter__(self) -> Self:
        self.sessions += 1
        self.open_sessions += 1
        return self

    async def __aexit__(self, *_args: object) -> None:
        self.open_sessions -= 1

    async def execute(self, stmt: Any) -> _Result:
        if self.fail is not None:
            raise self.fail
        sql = str(stmt)
        if "notification_delivery_health" in sql:
            base = {"db_now": NOW, "settings_revision": self.revision}
            mapped = [{**base, **row} for row in self.rows] or [
                {
                    **base,
                    "provider_id": None,
                    "outcome": None,
                    "error_class": None,
                    "attempt_revision": None,
                    "observed_at": None,
                }
            ]
            if self.after_snapshot is not None:
                self.after_snapshot()
            return _Result(mapped)
        return _Result(None, self.recheck_revision)


def _health_row(
    provider_id: str,
    outcome: str,
    *,
    age_s: int = 30,
    revision: int = 5,
    error_class: str | None = None,
) -> dict[str, Any]:
    return {
        "provider_id": provider_id,
        "outcome": outcome,
        "error_class": error_class,
        "attempt_revision": revision,
        "observed_at": NOW - timedelta(seconds=age_s),
        "generation": 41,
    }


@pytest.fixture
def client(
    override_dependency: Callable[[Callable, object], None],
) -> Callable[..., TestClient]:
    from miramedia.auth.users import current_superuser
    from miramedia.main import app

    def _make(
        database: _FakeDatabase | None,
        *,
        role: str = "superuser",
    ) -> TestClient:
        async def _superuser() -> Any:
            if role == "anonymous":
                raise HTTPException(status_code=401, detail="Unauthorized")
            if role == "user":
                raise HTTPException(status_code=403, detail="Forbidden")
            user = MagicMock()
            user.id = uuid.uuid4()
            user.is_superuser = True
            return user

        override_dependency(current_superuser, _superuser)
        override_dependency(background_session_factory, lambda: database)
        return TestClient(app)

    return _make


@pytest.fixture
def gotify_published() -> None:
    apply_live_config_from_overrides(
        {
            "notifications": {
                "gotify": {"enabled": True, "url": "https://gotify.example.test"}
            }
        }
    )
    gotify = GotifyNotificationServiceProvider.__new__(
        GotifyNotificationServiceProvider
    )
    swap_provider_snapshot_for_tests(ProviderBuildCapture((gotify,), 5))
    set_local_committed_revision(5)


@pytest.mark.usefixtures("gotify_published")
def test_superuser_gets_exact_field_allowlist_and_derived_once(
    client: Callable[..., TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    derivations = [0]
    real_derive = notifications_diagnostics.derive_delivery_report

    def counting(snapshot: DeliveryReadSnapshot) -> Any:
        derivations[0] += 1
        return real_derive(snapshot)

    monkeypatch.setattr(notifications_diagnostics, "derive_delivery_report", counting)
    database = _FakeDatabase(
        revision=5,
        rows=[
            _health_row("gotify", "success", age_s=60),
            _health_row("email", "failure", error_class="SMTPException"),
            _health_row("suppression", "suppressed"),
        ],
    )

    response = client(database).get(URL)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == _ROOT_FIELDS
    assert body["status"] == "ok"
    assert body["native_inbox_records_external_delivery"] is False
    assert body["stale_after_seconds"] == 900
    assert (body["settings_revision"], body["reader_revision"]) == (5, 5)
    assert body["reader_aligned"] is True
    assert [p["provider_id"] for p in body["providers"]] == [
        "email",
        "gotify",
        "ntfy",
        "pushover",
        "webhook",
    ]
    for provider in body["providers"]:
        assert set(provider) == _PROVIDER_FIELDS
    assert set(body["suppression"]) == _SUPPRESSION_FIELDS
    email, gotify, ntfy, _pushover, _webhook = body["providers"]
    assert (email["configuration"], email["delivery"]) == ("disabled", "unknown")
    assert email["error_class"] is None
    assert (gotify["configuration"], gotify["delivery"]) == ("configured", "success")
    assert gotify["age_seconds"] == 60
    assert ntfy["configuration"] == "disabled"
    assert body["suppression"]["state"] == "suppressed"
    assert "generation" not in response.text
    assert derivations[0] == 1
    assert database.open_sessions == 0
    assert database.sessions == 2


@pytest.mark.usefixtures("gotify_published")
@pytest.mark.parametrize(
    "failure",
    [
        ConnectionError("db down"),
        LookupError('relation "notification_delivery_health" does not exist'),
    ],
)
def test_read_failure_after_success_returns_unknown_not_cached_success(
    client: Callable[..., TestClient],
    failure: BaseException,
) -> None:
    good = _FakeDatabase(revision=5, rows=[_health_row("gotify", "success")])
    assert client(good).get(URL).json()["providers"][1]["delivery"] == "success"

    response = client(_FakeDatabase(revision=5, rows=[], fail=failure)).get(URL)

    assert response.status_code == 200
    assert response.json() == {
        "status": "unknown",
        "native_inbox_records_external_delivery": False,
        "stale_after_seconds": 900,
        "db_now": None,
        "settings_revision": None,
        "reader_revision": None,
        "reader_aligned": None,
        "providers": None,
        "suppression": None,
    }


def test_missing_session_factory_is_unknown(
    client: Callable[..., TestClient],
) -> None:
    assert client(None).get(URL).json()["status"] == "unknown"


@pytest.mark.usefixtures("gotify_published")
def test_stable_revision_lag_is_ok_but_unaligned(
    client: Callable[..., TestClient],
) -> None:
    body = (
        client(_FakeDatabase(revision=6, rows=[_health_row("gotify", "success")]))
        .get(URL)
        .json()
    )
    assert body["status"] == "ok"
    assert body["reader_aligned"] is False
    assert (body["settings_revision"], body["reader_revision"]) == (6, 5)
    assert {p["configuration"] for p in body["providers"]} == {"unknown"}
    assert {p["delivery"] for p in body["providers"]} == {"unknown"}


@pytest.mark.usefixtures("gotify_published")
@pytest.mark.parametrize("change", ["both_revisions", "database_only", "local_flags"])
def test_change_during_read_discards_body(
    client: Callable[..., TestClient],
    change: str,
) -> None:
    def _bump_local() -> None:
        if change == "both_revisions":
            set_local_committed_revision(6)
        elif change == "local_flags":
            apply_live_config_from_overrides(
                {
                    "notifications": {
                        "ntfy": {"enabled": True, "url": "https://ntfy.example.test/t"}
                    }
                }
            )

    database = _FakeDatabase(
        revision=5,
        rows=[_health_row("gotify", "success")],
        recheck_revision=5 if change == "local_flags" else 6,
        after_snapshot=_bump_local,
    )

    body = client(database).get(URL).json()

    assert body["status"] == "unknown"
    assert body["providers"] is None
    assert body["db_now"] is None


@pytest.mark.parametrize(("role", "status"), [("anonymous", 401), ("user", 403)])
def test_non_superusers_are_denied(
    client: Callable[..., TestClient],
    role: str,
    status: int,
) -> None:
    database = _FakeDatabase(revision=5, rows=[])
    response = client(database, role=role).get(URL)
    assert response.status_code == status
    assert database.sessions == 0
