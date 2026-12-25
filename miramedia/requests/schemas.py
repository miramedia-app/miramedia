import typing
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from miramedia.core.schemas import ResponseModel

MediaRequestId = typing.NewType("MediaRequestId", UUID)


class MediaType(StrEnum):
    movie = "movie"
    show = "show"


class RequestStatus(StrEnum):
    pending = "pending"
    approved = "approved"
    downloading = "downloading"
    downloaded = "downloaded"
    rejected = "rejected"


class RequestSource(StrEnum):
    native = "native"
    seerr = "seerr"


class MediaRequest(ResponseModel):
    model_config = ConfigDict(from_attributes=True)

    id: MediaRequestId = Field(
        default_factory=lambda: MediaRequestId(uuid.uuid4()),
    )
    media_type: MediaType
    title: str
    external_id: str
    imdb_id: str | None = None
    metadata_provider: str = ""
    movie_id: UUID | None = None
    show_id: UUID | None = None
    # An empty list means the whole show.
    season_numbers: list[int] = Field(default_factory=list)
    status: RequestStatus = RequestStatus.pending
    wanted_quality: int | None = None
    requested_by_id: UUID | None = None
    requested_by_username: str | None = None
    decided_by_id: UUID | None = None
    note: str | None = None
    source: RequestSource = RequestSource.native
    tmdb_id: int | None = None
    seerr_request_id: int | None = None
    seerr_media_id: int | None = None
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)


REQUEST_NOTE_MAX_LENGTH = 5000
REQUEST_SEASONS_MAX = 200
SeasonNumber = Annotated[int, Field(ge=0, le=9999)]
WantedQuality = Annotated[int, Field(ge=1, le=4)]


class MediaRequestCreate(BaseModel):
    media_type: MediaType
    title: str = Field(max_length=1000)
    external_id: str = Field(max_length=255)
    imdb_id: str | None = Field(default=None, max_length=255)
    metadata_provider: str = Field(default="", max_length=255)
    movie_id: UUID | None = None
    show_id: UUID | None = None
    season_numbers: list[SeasonNumber] = Field(
        default_factory=list, max_length=REQUEST_SEASONS_MAX
    )
    wanted_quality: WantedQuality | None = None
    note: str | None = Field(default=None, max_length=REQUEST_NOTE_MAX_LENGTH)

    @field_validator("season_numbers")
    @classmethod
    def _sort_seasons(cls, value: list[int]) -> list[int]:
        return sorted(set(value))

    @model_validator(mode="after")
    def _only_shows_have_seasons(self) -> Self:
        if self.media_type == MediaType.movie and self.season_numbers:
            msg = "A movie request cannot have seasons."
            raise ValueError(msg)
        return self


class MediaRequestUpdate(BaseModel):
    wanted_quality: WantedQuality | None = None
    note: str | None = Field(default=None, max_length=REQUEST_NOTE_MAX_LENGTH)


class MediaRequestCount(ResponseModel):
    pending: int = 0
