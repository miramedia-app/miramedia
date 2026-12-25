"""Safe acquisition explanation models and display projection.

The HTTP body is built only from allowlisted fields. ``extra=forbid`` rejects
unknown fields. It does not hide source fields with ``Field(exclude=True)``.
https://docs.pydantic.dev/latest/concepts/serialization/
https://fastapi.tiangolo.com/tutorial/response-model/
"""

from __future__ import annotations

import asyncio
import re
import threading
from collections.abc import Awaitable, Callable, Coroutine
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    model_validator,
)

from miramedia.core.schemas import ResponseModel
from miramedia.indexers.scoring_observer import (
    HARD_MAX_CANDIDATES,
    HARD_MAX_EVENTS,
    CandidateObservation,
    GateStage,
    ScoreEvent,
    ScoringObservationReport,
    bound_display_name,
)

# search_movie returns rows only after save_results commits. A failed commit
# raises and does not return those rows, so raw_count > 0 means the cache write
# succeeded. Stop if save_results starts returning rows after a failed commit.
_SECRET_SPAN = re.compile(
    r"magnet:\?\S*|https?://\S*"
    r"|(?i:(?:pass|api_?|auth|rss)?key|(?:torrent_)?pass|token|auth|secret|password)"
    r"=[^&\s]*"
)
_REDACTED = "[redacted]"

EXPLANATION_DEADLINE_SECONDS = 180.0

_slot_guard = threading.Lock()
_slots: set[UUID] = set()


class ExplanationTimeoutError(Exception):
    """The route deadline elapsed before the search task finished."""


class ExplanationDisconnectedError(Exception):
    """The client disconnected before the search task finished."""


class AcquisitionExplanationRequest(BaseModel):
    """Movie, show-season or show-episode explanation request.

    A show request names a season (1 or higher), and optionally one episode.
    Specials (season 0) use a title search that the evaluator does not trace.
    """

    model_config = ConfigDict(extra="forbid")

    context: Literal["movie", "show"]
    media_id: UUID
    season_number: StrictInt | None = Field(default=None, ge=1)
    episode_number: StrictInt | None = Field(default=None, ge=1)
    max_candidates: StrictInt = Field(
        default=HARD_MAX_CANDIDATES, ge=1, le=HARD_MAX_CANDIDATES
    )
    max_events: StrictInt = Field(default=HARD_MAX_EVENTS, ge=1, le=HARD_MAX_EVENTS)

    @model_validator(mode="after")
    def _check_scope(self) -> AcquisitionExplanationRequest:
        if self.context == "movie":
            if self.season_number is not None or self.episode_number is not None:
                msg = "A movie request takes no season or episode"
                raise ValueError(msg)
        elif self.season_number is None:
            msg = "A show request needs a season_number"
            raise ValueError(msg)
        return self


class OutsideScopeLabel(ResponseModel):
    """A stage this report does not explain. ``observed`` stays false."""

    model_config = ConfigDict(extra="forbid")

    stage: Literal[
        "download_url_dedupe",
        "retrieval_cache_write",
        "season_episode_filter",
        "special_title_overlap",
        "option_filter",
        "custom_query",
        "streaming_search",
        "synthetic_preview",
    ]
    relation: Literal[
        "before_evaluator",
        "side_effect",
        "not_on_this_path",
        "rejected",
        "separate_tool",
    ]
    observed: Literal[False] = False


class AcquisitionExplanationEvent(ResponseModel):
    """One allowlisted evaluator fact. Display strings are redacted."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[
        "gate",
        "ruleset",
        "title_rule",
        "flag_rule",
        "quality",
        "codec",
        "language_rejected",
        "language_preferred",
        "recency",
        "score_non_positive",
        "accepted",
    ]
    stage: GateStage | None = None
    name: str | None = Field(default=None, max_length=200)
    ruleset_name: str | None = Field(default=None, max_length=200)
    matched: bool | None = None
    delta: int | None = None
    dropped: bool | None = None
    skipped_reason: Literal["disabled"] | None = None
    allow_mode: Literal["default", "any", "whitelist"] | None = None
    seeders: int | None = None
    seeder_limit: int | None = None
    size_bytes: int | None = None
    min_size_mb: int | None = None
    max_size_mb: int | None = None
    id_matched: bool | None = None
    query_requests_special: bool | None = None
    media_year: int | None = None
    age: int | None = None
    rank: int | None = None
    tied_with_count: int | None = None
    final_score: int | None = None


class AcquisitionExplanationCandidate(ResponseModel):
    """One explained input occurrence. ``candidate_id`` is not a source id."""

    model_config = ConfigDict(extra="forbid")

    candidate_id: UUID
    title: str = Field(max_length=200)
    indexer: str | None = Field(default=None, max_length=200)
    outcome: Literal["accepted", "rejected"]
    rejection_stage: GateStage | None = None
    final_score: int
    rank: int | None = Field(default=None, ge=1)
    tied_with_count: int | None = Field(default=None, ge=0)
    trace_truncated: bool
    events: list[AcquisitionExplanationEvent] = Field(max_length=HARD_MAX_EVENTS)


class AcquisitionExplanationResponse(ResponseModel):
    """Bounded evaluator report. It is not a source search result."""

    model_config = ConfigDict(extra="forbid")

    version: Literal["1"]
    scope: Literal["evaluator_only"]
    context: Literal["movie", "show"]
    media_id: UUID
    generated_at: AwareDatetime
    elapsed_ms: int = Field(ge=0)
    retrieval_cache_written: bool
    counts_exclude_pre_evaluator_filters: Literal[True]
    raw_count: int = Field(ge=0)
    explained_count: int = Field(ge=0)
    omitted_count: int = Field(ge=0)
    trace_truncated: bool
    outside_scope: list[OutsideScopeLabel] = Field(min_length=1)
    candidates: list[AcquisitionExplanationCandidate] = Field(
        max_length=HARD_MAX_CANDIDATES
    )


def redact_display_text(value: str) -> str:
    """Replace secret spans, then keep a required display string non-empty."""
    redacted = _SECRET_SPAN.sub(_REDACTED, value)
    if redacted == "":
        return _REDACTED
    return redacted


def _required_display(value: str) -> str:
    return bound_display_name(redact_display_text(value))


def _optional_display(value: str | None) -> str | None:
    if value is None:
        return None
    return bound_display_name(redact_display_text(value))


def outside_scope_labels() -> list[OutsideScopeLabel]:
    """Return the fixed labels for this report version."""
    return [
        OutsideScopeLabel(stage="download_url_dedupe", relation="before_evaluator"),
        OutsideScopeLabel(stage="retrieval_cache_write", relation="side_effect"),
        OutsideScopeLabel(stage="season_episode_filter", relation="not_on_this_path"),
        OutsideScopeLabel(stage="special_title_overlap", relation="not_on_this_path"),
        OutsideScopeLabel(stage="option_filter", relation="not_on_this_path"),
        OutsideScopeLabel(stage="custom_query", relation="rejected"),
        OutsideScopeLabel(stage="streaming_search", relation="rejected"),
        OutsideScopeLabel(stage="synthetic_preview", relation="separate_tool"),
    ]


def _project_event(event: ScoreEvent) -> AcquisitionExplanationEvent:
    return AcquisitionExplanationEvent(
        kind=event.kind,
        stage=event.stage,
        name=_optional_display(event.name),
        ruleset_name=_optional_display(event.ruleset_name),
        matched=event.matched,
        delta=event.delta,
        dropped=event.dropped,
        skipped_reason=event.skipped_reason,
        allow_mode=event.allow_mode,
        seeders=event.seeders,
        seeder_limit=event.seeder_limit,
        size_bytes=event.size_bytes,
        min_size_mb=event.min_size_mb,
        max_size_mb=event.max_size_mb,
        id_matched=event.id_matched,
        query_requests_special=event.query_requests_special,
        media_year=event.media_year,
        age=event.age,
        rank=event.rank,
        tied_with_count=event.tied_with_count,
        final_score=event.final_score,
    )


def _project_candidate(row: CandidateObservation) -> AcquisitionExplanationCandidate:
    return AcquisitionExplanationCandidate(
        candidate_id=row.candidate_id,
        title=_required_display(row.title),
        indexer=_optional_display(row.indexer),
        outcome=row.outcome,
        rejection_stage=row.rejection_stage,
        final_score=row.final_score,
        rank=row.rank,
        tied_with_count=row.tied_with_count,
        trace_truncated=row.trace_truncated,
        events=[_project_event(event) for event in row.events],
    )


def project_explanation(
    report: ScoringObservationReport,
    *,
    context: Literal["movie", "show"],
    media_id: UUID,
    generated_at: datetime,
    elapsed_ms: int,
) -> AcquisitionExplanationResponse:
    """Copy allowlisted report fields into the HTTP model."""
    candidates = [_project_candidate(row) for row in report.candidates]
    return AcquisitionExplanationResponse(
        version="1",
        scope="evaluator_only",
        context=context,
        media_id=media_id,
        generated_at=generated_at,
        elapsed_ms=elapsed_ms,
        retrieval_cache_written=report.raw_count > 0,
        counts_exclude_pre_evaluator_filters=True,
        raw_count=report.raw_count,
        explained_count=report.explained_count,
        omitted_count=report.omitted_count,
        trace_truncated=any(row.trace_truncated for row in candidates),
        outside_scope=outside_scope_labels(),
        candidates=candidates,
    )


def try_acquire_explanation_slot(user_id: UUID) -> bool:
    """Reserve the process-local slot for one superuser. False when it is busy."""
    with _slot_guard:
        if user_id in _slots:
            return False
        _slots.add(user_id)
        return True


def release_explanation_slot(user_id: UUID) -> None:
    """Remove the superuser slot. Safe when the slot is already free."""
    with _slot_guard:
        _slots.discard(user_id)


def reset_explanation_slots() -> None:
    """Drop every slot. Tests call this so one case cannot block the next."""
    with _slot_guard:
        _slots.clear()


async def disconnect_poll() -> None:
    """Pause between disconnect checks. Tests replace this function."""
    await asyncio.sleep(0.2)


async def _watch_disconnect(is_disconnected: Callable[[], Awaitable[bool]]) -> None:
    while True:
        if await is_disconnected():
            return
        await disconnect_poll()


async def _cancel_and_wait(task: asyncio.Task[object]) -> None:
    """Cancel ``task`` and wait until it finishes.

    A cancellation of this caller must not skip that wait. The call restores
    the caller's cancellation afterwards.
    https://docs.python.org/3.13/library/asyncio-task.html
    """
    if task.done():
        return
    outer = asyncio.current_task()
    task.cancel()
    paused = outer is not None and outer.cancelling() > 0
    if paused and outer is not None:
        outer.uncancel()
    try:
        await asyncio.wait({task})
    finally:
        if paused and outer is not None:
            outer.cancel()


async def supervise_explanation[T](
    work: Coroutine[object, object, T],
    *,
    is_disconnected: Callable[[], Awaitable[bool]],
    deadline_seconds: float,
) -> T:
    """Run ``work`` until it finishes, the client disconnects, or the deadline fires.

    Cancel the work task and wait for it on disconnect, deadline, or cancellation
    of this call. Do not return a partial result. A thread started inside the
    work can still finish.
    https://docs.python.org/3.13/library/asyncio-task.html
    """
    task: asyncio.Task[T] = asyncio.create_task(work)
    watcher = asyncio.create_task(_watch_disconnect(is_disconnected))
    try:
        done, _pending = await asyncio.wait(
            {task, watcher},
            timeout=deadline_seconds,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if task in done:
            return task.result()
        await _cancel_and_wait(task)
        if watcher in done:
            raise ExplanationDisconnectedError
        raise ExplanationTimeoutError
    finally:
        await _cancel_and_wait(watcher)
        await _cancel_and_wait(task)
        outer = asyncio.current_task()
        if outer is not None and outer.cancelling():
            raise asyncio.CancelledError
