"""Read-only diagnostics API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, NonNegativeInt

from miramedia.core.schemas import ResponseModel


class DiagnosticsDatabasePool(ResponseModel):
    name: str
    status: str = ""
    size: int | None = None
    checked_out: int | None = None
    overflow: int | None = None


class DiagnosticsDatabaseTable(ResponseModel):
    name: str
    total_bytes: int
    table_bytes: int
    index_bytes: int
    estimated_rows: int | None = None


class DiagnosticsDatabaseConnection(ResponseModel):
    state: str
    count: int


class DiagnosticsDatabase(ResponseModel):
    generated_at: datetime
    host: str
    port: int
    name: str
    user: str
    server_version: str | None = None
    size_bytes: int | None = None
    max_connections: int | None = None
    started_at: datetime | None = None
    connections: list[DiagnosticsDatabaseConnection] = Field(default_factory=list)
    pools: list[DiagnosticsDatabasePool] = Field(default_factory=list)
    largest_tables: list[DiagnosticsDatabaseTable] = Field(default_factory=list)


class DiagnosticsScheduledTask(ResponseModel):
    task_name: str
    display_name: str
    broker: Literal["background", "interactive"]
    cron: str | None = None
    queued: int | None = None


class DiagnosticsWorkerHealthWorker(ResponseModel):
    model_config = ConfigDict(extra="forbid")

    role: str
    state: Literal[
        "healthy",
        "starting",
        "stopped",
        "failed",
        "stale",
        "unknown",
    ]
    owner_epoch: int | None = None
    observed_at: datetime | None = None
    age_seconds: int | None = None
    error_class: str | None = None
    stop_reason: (
        Literal[
            "graceful",
            "fail_stop",
            "leadership_lost",
            "not_started",
        ]
        | None
    ) = None


class DiagnosticsWorkerHealth(ResponseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "unknown"]
    published: bool | None = None
    stale_after_seconds: int
    db_now: datetime | None = None
    workers: list[DiagnosticsWorkerHealthWorker] | None = None


class DiagnosticsScheduler(ResponseModel):
    model_config = ConfigDict(extra="forbid")

    generated_at: datetime
    tasks: list[DiagnosticsScheduledTask]
    queue_background: int | None = None
    queue_interactive: int | None = None
    schedules_loaded: bool
    worker_health: DiagnosticsWorkerHealth


SafeErrorClass = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")]


class DiagnosticsNotificationProvider(ResponseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: Literal["email", "gotify", "ntfy", "pushover", "webhook"]
    configuration: Literal["configured", "disabled", "enabled_unbuilt", "unknown"]
    delivery: Literal["success", "failure", "stale", "unknown"]
    attempted: bool
    stored_outcome: Literal["success", "failure"] | None
    observed_at: datetime | None
    age_seconds: NonNegativeInt | None
    error_class: SafeErrorClass | None
    attempt_revision: NonNegativeInt | None
    revision_matches: bool | None


class DiagnosticsNotificationSuppression(ResponseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["suppressed", "stale", "unknown"]
    observed_at: datetime | None
    age_seconds: NonNegativeInt | None


class DiagnosticsNotificationDelivery(ResponseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "unknown"]
    native_inbox_records_external_delivery: Literal[False]
    stale_after_seconds: Literal[900]
    db_now: datetime | None
    settings_revision: int | None
    reader_revision: int | None
    reader_aligned: bool | None
    providers: list[DiagnosticsNotificationProvider] | None
    suppression: DiagnosticsNotificationSuppression | None


class RecoveryComponent(ResponseModel):
    name: str
    path: str
    # "own_backup": necessary, but MiraMedia does not include it in its steps.
    need: Literal["required", "own_backup", "optional"]


class RecoveryReport(ResponseModel):
    """The state that a restore must match. It has names of secrets, not values."""

    generated_at: datetime
    app_version: str
    database_revision: str | None
    app_revision: str | None
    components: list[RecoveryComponent]
    secrets: list[str]
