from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import ConfigDict

from miramedia.core.schemas import ResponseModel


class EncodeJobRead(ResponseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    file_id: UUID
    title: str | None = None
    status: str
    executor: str
    progress_pct: float
    fps: float | None = None
    speed: str | None = None
    eta_seconds: int | None = None
    source_size_bytes: int
    output_size_bytes: int | None = None
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class EncodeJobList(ResponseModel):
    items: list[EncodeJobRead]
    total: int
    offset: int
    limit: int


class EncodeRunningJob(ResponseModel):
    id: UUID
    kind: str
    file_id: UUID
    progress_pct: float
    speed: str | None = None


class EncodeFailure(ResponseModel):
    id: UUID
    error: str | None = None
    finished_at: datetime | None = None


class EncodeStatus(ResponseModel):
    enabled: bool
    paused: bool
    in_window: bool
    ffmpeg_available: bool
    backend: str | None
    running: int
    pending: int
    max_concurrent: int
    running_jobs: list[EncodeRunningJob]
    failed_last: list[EncodeFailure]
    bytes_reclaimed: int
