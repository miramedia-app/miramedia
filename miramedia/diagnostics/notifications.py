"""Read-only notification delivery health for the diagnostics page.

A report is derived once from one immutable snapshot: process-local settings
state copied under the settings coordinator, and database values read in one
SQL statement. A recheck of both sides must match before the body is returned;
otherwise the report is unknown.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia.config import MiraMediaConfig
from miramedia.diagnostics.schemas import (
    DiagnosticsNotificationDelivery,
    DiagnosticsNotificationProvider,
    DiagnosticsNotificationSuppression,
)
from miramedia.notifications.delivery_health import (
    ERROR_CLASS_RE,
    INVALID_ERROR_CLASS,
    PROVIDER_IDS,
    SUPPRESSION_ID,
    ProviderId,
    safe_error_class,
)
from miramedia.notifications.provider_snapshot import (
    capture_provider_build,
    provider_id_for,
)
from miramedia.settings.coordinator import get_settings_coordinator_lock
from miramedia.settings.reload import get_local_committed_revision

log = logging.getLogger(__name__)

STALE_AFTER_SECONDS: Final = 900
_STALE_AFTER = timedelta(seconds=STALE_AFTER_SECONDS)

# Volatile CTEs are materialized, so every row carries the same db_now. The
# health rows and the settings revision come from one statement snapshot.
# A missing settings row is revision 0, as in SettingsRepository; both queries agree.
_READ_SQL = text(
    """
    WITH clock AS MATERIALIZED (
        SELECT clock_timestamp() AS db_now
    ),
    settings AS MATERIALIZED (
        SELECT COALESCE(MAX(revision), 0) AS settings_revision
        FROM system_config_override
        WHERE id = 1
    )
    SELECT
        clock.db_now,
        settings.settings_revision,
        h.provider_id,
        h.outcome,
        h.error_class,
        h.attempt_revision,
        h.observed_at
    FROM clock
    CROSS JOIN settings
    LEFT JOIN notification_delivery_health AS h ON TRUE
    """
)
_SETTINGS_REVISION_SQL = text(
    "SELECT COALESCE(MAX(revision), 0) AS settings_revision "
    "FROM system_config_override WHERE id = 1"
)


@dataclass(frozen=True, slots=True)
class LocalDeliveryState:
    reader_revision: int
    capture_revision: int
    enabled: frozenset[ProviderId]
    built: frozenset[ProviderId]


@dataclass(frozen=True, slots=True)
class StoredHealthRow:
    outcome: str | None
    error_class: str | None
    attempt_revision: int | None
    observed_at: datetime | None


@dataclass(frozen=True, slots=True)
class DatabaseDeliveryState:
    db_now: datetime
    settings_revision: int
    rows: tuple[tuple[str, StoredHealthRow], ...]


@dataclass(frozen=True, slots=True)
class DeliveryReadSnapshot:
    local: LocalDeliveryState
    database: DatabaseDeliveryState


SessionFactory = async_sessionmaker[AsyncSession]


def background_session_factory() -> SessionFactory | None:
    """Live background sessionmaker; None before the engine is initialised."""
    from miramedia import database

    return database.SessionLocalBackground


def unknown_delivery_report() -> DiagnosticsNotificationDelivery:
    return DiagnosticsNotificationDelivery(
        status="unknown",
        native_inbox_records_external_delivery=False,
        stale_after_seconds=STALE_AFTER_SECONDS,
        db_now=None,
        settings_revision=None,
        reader_revision=None,
        reader_aligned=None,
        providers=None,
        suppression=None,
    )


def _enabled_provider_ids() -> frozenset[ProviderId]:
    config = MiraMediaConfig().notifications
    flags: dict[ProviderId, bool] = {
        "email": config.email_notifications.enabled,
        "gotify": config.gotify.enabled,
        "ntfy": config.ntfy.enabled,
        "pushover": config.pushover.enabled,
        "webhook": config.webhook.enabled,
    }
    return frozenset(pid for pid, enabled in flags.items() if enabled)


async def read_local_delivery_state() -> LocalDeliveryState:
    """Copy revision, flags and built ids. Never copies provider objects."""
    async with get_settings_coordinator_lock():
        capture = capture_provider_build()
        built = frozenset(
            pid
            for pid in (provider_id_for(provider) for provider in capture.providers)
            if pid is not None
        )
        return LocalDeliveryState(
            reader_revision=get_local_committed_revision(),
            capture_revision=capture.attempt_revision,
            enabled=_enabled_provider_ids(),
            built=built,
        )


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _as_datetime(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None


async def read_database_delivery_state(
    factory: SessionFactory,
) -> DatabaseDeliveryState:
    """One statement in a short own session. Raises when values are unusable."""
    async with factory() as session:
        result = await session.execute(_READ_SQL)
        mappings = result.mappings().all()
    if not mappings:
        msg = "delivery health read returned no rows"
        raise LookupError(msg)
    db_now = _as_datetime(mappings[0]["db_now"])
    settings_revision = _as_int(mappings[0]["settings_revision"])
    if db_now is None or settings_revision is None:
        msg = "delivery health read returned no clock or revision"
        raise LookupError(msg)
    rows: list[tuple[str, StoredHealthRow]] = []
    for mapping in mappings:
        provider_id = mapping["provider_id"]
        if not isinstance(provider_id, str):
            continue
        rows.append(
            (
                provider_id,
                StoredHealthRow(
                    outcome=mapping["outcome"]
                    if isinstance(mapping["outcome"], str)
                    else None,
                    error_class=mapping["error_class"]
                    if isinstance(mapping["error_class"], str)
                    else None,
                    attempt_revision=_as_int(mapping["attempt_revision"]),
                    observed_at=_as_datetime(mapping["observed_at"]),
                ),
            )
        )
    return DatabaseDeliveryState(
        db_now=db_now,
        settings_revision=settings_revision,
        rows=tuple(rows),
    )


async def read_settings_revision(factory: SessionFactory) -> int | None:
    async with factory() as session:
        result = await session.execute(_SETTINGS_REVISION_SQL)
        return _as_int(result.scalar_one())


def _is_aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


def _usable_age(observed_at: datetime | None, db_now: datetime) -> timedelta | None:
    """Exact age for a valid, non-future timestamp."""
    if observed_at is None or not _is_aware(observed_at) or not _is_aware(db_now):
        return None
    age = db_now - observed_at
    if age < timedelta(0):
        return None
    return age


def _floor_seconds(age: timedelta) -> int:
    return int(age.total_seconds())


def _public_error_class(raw: str | None) -> str:
    if raw is not None and ERROR_CLASS_RE.fullmatch(raw):
        return raw
    return INVALID_ERROR_CLASS


def _unobserved_provider(
    provider_id: ProviderId,
    configuration: Literal["configured", "disabled", "enabled_unbuilt", "unknown"],
) -> DiagnosticsNotificationProvider:
    return DiagnosticsNotificationProvider(
        provider_id=provider_id,
        configuration=configuration,
        delivery="unknown",
        attempted=False,
        stored_outcome=None,
        observed_at=None,
        age_seconds=None,
        error_class=None,
        attempt_revision=None,
        revision_matches=None,
    )


def derive_provider(
    provider_id: ProviderId,
    local: LocalDeliveryState,
    row: StoredHealthRow | None,
    *,
    settings_revision: int,
    db_now: datetime,
) -> DiagnosticsNotificationProvider:
    if provider_id not in local.enabled:
        return _unobserved_provider(provider_id, "disabled")
    configuration: Literal["configured", "enabled_unbuilt"] = (
        "configured" if provider_id in local.built else "enabled_unbuilt"
    )
    if (
        row is None
        or row.outcome not in ("success", "failure")
        or row.attempt_revision is None
        or row.attempt_revision < 0
    ):
        return _unobserved_provider(provider_id, configuration)
    age = _usable_age(row.observed_at, db_now)
    if age is None or row.observed_at is None:
        return _unobserved_provider(provider_id, configuration)

    stored_outcome: Literal["success", "failure"] = (
        "success" if row.outcome == "success" else "failure"
    )
    revision_matches = row.attempt_revision == settings_revision
    delivery: Literal["success", "failure", "stale"]
    if not revision_matches:
        delivery = "stale"
    elif stored_outcome == "success":
        delivery = "stale" if age > _STALE_AFTER else "success"
    else:
        delivery = "failure"
    return DiagnosticsNotificationProvider(
        provider_id=provider_id,
        configuration=configuration,
        delivery=delivery,
        attempted=True,
        stored_outcome=stored_outcome,
        observed_at=row.observed_at,
        age_seconds=_floor_seconds(age),
        error_class=(
            _public_error_class(row.error_class) if delivery == "failure" else None
        ),
        attempt_revision=row.attempt_revision,
        revision_matches=revision_matches,
    )


def derive_suppression(
    row: StoredHealthRow | None,
    *,
    settings_revision: int,
    db_now: datetime,
) -> DiagnosticsNotificationSuppression:
    unknown = DiagnosticsNotificationSuppression(
        state="unknown", observed_at=None, age_seconds=None
    )
    if row is None or row.outcome != "suppressed" or row.attempt_revision is None:
        return unknown
    age = _usable_age(row.observed_at, db_now)
    if age is None:
        return unknown
    stale = row.attempt_revision != settings_revision or age > _STALE_AFTER
    return DiagnosticsNotificationSuppression(
        state="stale" if stale else "suppressed",
        observed_at=row.observed_at,
        age_seconds=_floor_seconds(age),
    )


def derive_delivery_report(
    snapshot: DeliveryReadSnapshot,
) -> DiagnosticsNotificationDelivery:
    """Pure derivation from copied values. Database time only; no wall clock."""
    local = snapshot.local
    database = snapshot.database
    aligned = (
        local.reader_revision == database.settings_revision
        and local.capture_revision == local.reader_revision
    )
    if not aligned:
        return DiagnosticsNotificationDelivery(
            status="ok",
            native_inbox_records_external_delivery=False,
            stale_after_seconds=STALE_AFTER_SECONDS,
            db_now=database.db_now,
            settings_revision=database.settings_revision,
            reader_revision=local.reader_revision,
            reader_aligned=False,
            providers=[
                _unobserved_provider(provider_id, "unknown")
                for provider_id in PROVIDER_IDS
            ],
            suppression=DiagnosticsNotificationSuppression(
                state="unknown", observed_at=None, age_seconds=None
            ),
        )

    rows = dict(database.rows)
    return DiagnosticsNotificationDelivery(
        status="ok",
        native_inbox_records_external_delivery=False,
        stale_after_seconds=STALE_AFTER_SECONDS,
        db_now=database.db_now,
        settings_revision=database.settings_revision,
        reader_revision=local.reader_revision,
        reader_aligned=True,
        providers=[
            derive_provider(
                provider_id,
                local,
                rows.get(provider_id),
                settings_revision=database.settings_revision,
                db_now=database.db_now,
            )
            for provider_id in PROVIDER_IDS
        ],
        suppression=derive_suppression(
            rows.get(SUPPRESSION_ID),
            settings_revision=database.settings_revision,
            db_now=database.db_now,
        ),
    )


async def get_notification_delivery_diagnostics(
    factory: SessionFactory | None,
) -> DiagnosticsNotificationDelivery:
    if factory is None:
        return unknown_delivery_report()
    try:
        local = await read_local_delivery_state()
        database = await read_database_delivery_state(factory)
        report = derive_delivery_report(DeliveryReadSnapshot(local, database))
        if await read_local_delivery_state() != local:
            return unknown_delivery_report()
        if await read_settings_revision(factory) != database.settings_revision:
            return unknown_delivery_report()
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "Notification delivery health read failed (%s)", safe_error_class(exc)
        )
        return unknown_delivery_report()
    return report
