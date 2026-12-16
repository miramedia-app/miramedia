"""HTTP schemas for shared encode preview reports."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from miramedia.core.schemas import ResponseModel
from miramedia.encode.preflight_schemas import (
    PreflightCaveat,
    PreflightCounts,
    PreflightItem,
    PreflightPolicy,
    PreflightTruncation,
)

PreviewKind = Literal["movie", "episode"]
PreviewWrapperStatus = Literal["queued", "running", "failed", "expired"]
PreviewEngineStatus = Literal["completed", "cancelled"]
PreviewCancelState = Literal["none", "acknowledged", "terminal", "too_late", "lost"]
PreviewFailureReason = Literal[
    "worker_error",
    "restart_exhausted",
    "owner_lost_during_cancel",
    "not_claimed",
]


class EncodePreviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: PreviewKind | None = None
    limit_files: int = Field(default=2000, ge=1, le=2000)
    time_budget_seconds: float = Field(default=1800, gt=0, le=1800)


class EncodePreviewHeader(ResponseModel):
    model_config = ConfigDict(extra="forbid")

    preview_id: UUID
    owner_user_id: UUID
    kind: PreviewKind | None
    limit_files: int
    time_budget_seconds: float
    created_at: datetime
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    retain_until: datetime | None
    expired_at: datetime | None
    policy: PreflightPolicy | None
    wrapper_status: PreviewWrapperStatus | None
    engine_status: PreviewEngineStatus | None
    cancel_state: PreviewCancelState
    terminal: bool
    processed_count: int = Field(ge=0)
    counts: PreflightCounts
    counts_complete: bool
    truncated: bool
    truncation_reason: PreflightTruncation | None
    caveats: list[PreflightCaveat]
    failure_reason: PreviewFailureReason | None
    failure_class: str | None
    schema_version: Literal[1] = 1


class EncodePreviewList(ResponseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[EncodePreviewHeader]
    total: int
    offset: int
    limit: int


class EncodePreviewItemsPage(ResponseModel):
    model_config = ConfigDict(extra="forbid")

    preview_id: UUID
    items: list[PreflightItem]
    total: int
    offset: int
    limit: int
