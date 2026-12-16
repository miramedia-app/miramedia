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
    items: list[dict]

    model_config = ConfigDict(from_attributes=True)
