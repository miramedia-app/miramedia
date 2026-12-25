"""Schemas of the release feeds."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from miramedia.core.schemas import ResponseModel
from miramedia.indexers.schemas import IndexerQueryResult


class FeedDecision(StrEnum):
    seen = "seen"
    unmatched = "unmatched"
    drop_score = "drop_score"
    not_wanted = "not_wanted"
    already_have = "already_have"
    active_download = "active_download"
    deny_listed = "deny_listed"
    would_grab = "would_grab"
    skipped_destination = "skipped_destination"
    error = "error"


class FeedEnvelope(BaseModel):
    """Wraps IndexerQueryResult with provider identity fields the mixin drops."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    result: IndexerQueryResult
    provider_guid: str | None = None
    pub_date: datetime | None = None
    info_hash: str | None = None
    imdb_id: str | None = None
    tmdb_id: str | None = None
    tvdb_id: str | None = None
    categories: list[str] = Field(default_factory=list)


class FeedSourceKey(BaseModel):
    backend: str
    indexer_key: str


class FeedSourceRead(ResponseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    backend: str
    indexer_key: str
    name: str | None
    enabled: bool
    consecutive_failures: int
    last_error: str | None
    last_success_at: datetime | None
    next_poll_at: datetime | None


class FeedAccuracy(ResponseModel):
    """What happened after each match. It shows if feeds find releases early."""

    matched_titles: int
    # Titles for which a download started after the first match.
    downloaded_titles: int
    # Average time from the first match to that download.
    average_lead_minutes: float | None


class FeedOverview(ResponseModel):
    enabled: bool
    start_downloads: bool
    poll_interval_minutes: int
    sources: list[FeedSourceRead]
    # The stored items for each decision. The cleanup keeps 14 days.
    decisions: dict[str, int]
    accuracy: FeedAccuracy


class FeedItemRead(ResponseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source_id: UUID
    title: str
    size: int
    indexer: str | None
    usenet: bool
    seeders: int | None
    age: int | None
    media_type: Literal["show", "movie"] | None
    media_id: UUID | None
    # Null also when the title is no longer in the library.
    media_name: str | None
    decision: FeedDecision
    score: int | None
    first_seen_at: datetime


class PaginatedFeedItems(ResponseModel):
    items: list[FeedItemRead]
    total: int
    offset: int
    limit: int
