from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import ConfigDict

from miramedia.core.schemas import ResponseModel


class PrunePreviewItem(ResponseModel):
    kind: Literal["movie", "episode"]
    media_id: UUID
    title: str
    size_bytes: int
    reason: str


class PrunePreview(ResponseModel):
    eligible_count: int
    selected: list[PrunePreviewItem]
    volumes: list[dict[str, int | str]]


PruneResult = Literal["selected", "deleted", "failed", "skipped", "not_started"]


class PruneRunItem(PrunePreviewItem):
    # Runs of an older version have no result.
    result: PruneResult | None = None
    message: str | None = None


class RecycledTitle(ResponseModel):
    id: UUID
    kind: Literal["movie", "episode"]
    media_id: UUID
    title: str
    size_bytes: int
    deleted_at: datetime
    expires_at: datetime


class PruneRunRead(ResponseModel):
    id: UUID
    started_at: datetime
    finished_at: datetime | None
    dry_run: bool
    trigger: str
    eligible_count: int
    selected_count: int
    deleted_count: int
    freed_bytes: int
    error: str | None
    items: list[PruneRunItem]

    model_config = ConfigDict(from_attributes=True)
