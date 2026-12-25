from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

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


class ReplacedFileRead(ResponseModel):
    """A file that stays on the disk although a better file of the title exists."""

    kind: Literal["movie", "episode"]
    media_id: UUID
    file_id: UUID
    title: str
    # Quality, codec, and variant of the two files, for example "1080p [h265]".
    file: str
    kept: str
    size_bytes: int
    replaced_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DeleteReplacedRequest(BaseModel):
    file_ids: list[UUID] = Field(min_length=1, max_length=500)


class DeleteReplacedResult(ResponseModel):
    deleted_count: int
    freed_bytes: int
    # The cause of each file that is still there.
    failed: dict[UUID, str]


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
