"""Bounded observation of the live scoring evaluator.

The report scope is ``evaluator_only``. It is not a complete acquisition
explanation.

Input that never reaches ``evaluate_indexer_query_results`` is outside this
report. Season and episode filters in ``shows/service.py`` run before the
evaluator. SSE filters in ``torrents/search_stream.py`` run after it. Those
pre-filter and post-filter decisions are outside this report.

``preview_score`` stays the synthetic settings preview. It does not build
this report.

Report models use explicit fields. Do not store an ``IndexerQueryResult`` and
hide its source URL with ``Field(exclude=True)``. Exclusion at dump time is
not a credential boundary.
https://docs.pydantic.dev/latest/concepts/serialization/
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

HARD_MAX_CANDIDATES = 50
HARD_MAX_EVENTS = 200
DISPLAY_NAME_LIMIT = 200
REPORT_VERSION: Literal["1"] = "1"
REPORT_SCOPE: Literal["evaluator_only"] = "evaluator_only"

type AllowMode = Literal["default", "any", "whitelist"]
type RuleKind = Literal["title_rule", "flag_rule"]
type OptionKind = Literal["quality", "codec"]
type LanguageKind = Literal["language_rejected", "language_preferred"]
type SkippedReason = Literal["disabled"]


class GateStage(StrEnum):
    """First failing evaluator gate. Later caller filters are not included."""

    minimum_seeders = "minimum_seeders"
    maximum_seeders = "maximum_seeders"
    size_limits = "size_limits"
    relevance = "relevance"
    tv_marker_custom_query = "tv_marker_custom_query"
    tv_marker_movie = "tv_marker_movie"
    year_movie = "year_movie"
    quality_codec = "quality_codec"
    score_non_positive = "score_non_positive"


class ScoreEvent(BaseModel):
    """One allowlisted fact from the live evaluator. No source URL."""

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
    name: str | None = Field(default=None, max_length=DISPLAY_NAME_LIMIT)
    ruleset_name: str | None = Field(default=None, max_length=DISPLAY_NAME_LIMIT)
    matched: bool | None = None
    delta: int | None = None
    dropped: bool | None = None
    skipped_reason: SkippedReason | None = None
    allow_mode: AllowMode | None = None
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


class ScreeningEvidence(BaseModel):
    """Separate past screening from the live score. No client or payload identifiers."""

    stage: Literal["preflight", "metadata", "final"]
    observed_at: AwareDatetime
    category: Literal[
        "unknown",
        "movie",
        "episode",
        "episode_pack",
        "archive",
        "executable",
        "disguised",
    ]
    review: bool
    rejection: (
        Literal[
            "archive_without_video",
            "executable_payload",
            "disguised_file",
            "no_meaningful_video",
            "blocked",
        ]
        | None
    ) = None


class CandidateObservation(BaseModel):
    """One input occurrence. The id is local to this report and is not a URL."""

    model_config = ConfigDict(extra="forbid")

    candidate_id: UUID
    title: str = Field(max_length=DISPLAY_NAME_LIMIT)
    indexer: str | None = Field(default=None, max_length=DISPLAY_NAME_LIMIT)
    match_basis: Literal["id", "title"] | None = None
    evidence: ScreeningEvidence | None = None
    outcome: Literal["accepted", "rejected"]
    rejection_stage: GateStage | None = None
    final_score: int
    rank: int | None = None
    tied_with_count: int | None = None
    trace_truncated: bool = False
    events: list[ScoreEvent] = Field(max_length=HARD_MAX_EVENTS)


class ScoringObservationReport(BaseModel):
    """Evaluator-only trace for one call.

    ``raw_count`` is the length of the list passed into the evaluator. It is
    not the count of indexer rows removed before that call. ``candidates``
    keeps input order for the bounded prefix. ``rank`` is the 1-based place
    in the full accepted list, including occurrences this report omits.
    """

    model_config = ConfigDict(extra="forbid")

    version: Literal["1"] = REPORT_VERSION
    scope: Literal["evaluator_only"] = REPORT_SCOPE
    raw_count: int
    explained_count: int
    omitted_count: int
    candidates: list[CandidateObservation] = Field(max_length=HARD_MAX_CANDIDATES)


def bound_display_name(value: str) -> str:
    """Keep a display name inside the report bound."""
    if len(value) <= DISPLAY_NAME_LIMIT:
        return value
    return value[:DISPLAY_NAME_LIMIT]


def _require_cap(value: object, *, hard_max: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        msg = f"{label} must be an integer from 1 to {hard_max}"
        raise TypeError(msg)
    if value < 1 or value > hard_max:
        msg = f"{label} must be an integer from 1 to {hard_max}"
        raise ValueError(msg)
    return value


@dataclass
class _CandidateBuilder:
    candidate_id: UUID
    title: str
    indexer: str | None
    match_basis: Literal["id", "title"] | None = None
    outcome: Literal["accepted", "rejected"] | None = None
    rejection_stage: GateStage | None = None
    final_score: int | None = None
    rank: int | None = None
    tied_with_count: int | None = None
    trace_truncated: bool = False
    events: list[ScoreEvent] = field(default_factory=list)


class ScoringDecisionObserver:
    """Record a bounded trace while the live evaluator decides.

    The collector does not recompute gates, change scores, or keep candidate
    objects. ``max_candidates`` and ``max_events`` cannot exceed the hard caps.
    ``display_sanitizer`` runs on the full display text before the 200-character
    cut. ``None`` leaves the text unchanged before that cut.
    """

    def __init__(
        self,
        *,
        max_candidates: int = HARD_MAX_CANDIDATES,
        max_events: int = HARD_MAX_EVENTS,
        display_sanitizer: Callable[[str], str] | None = None,
    ) -> None:
        self.max_candidates = _require_cap(
            max_candidates,
            hard_max=HARD_MAX_CANDIDATES,
            label="max_candidates",
        )
        self.max_events = _require_cap(
            max_events,
            hard_max=HARD_MAX_EVENTS,
            label="max_events",
        )
        self._display_sanitizer = display_sanitizer
        self._raw_count = 0
        self._bound = False
        self._rows: dict[int, _CandidateBuilder] = {}
        self.sources: dict[UUID, tuple[UUID, str]] = {}

    def record_identity(
        self,
        occurrence: int,
        *,
        id_matched: bool,
        site_id: UUID | None,
        info_hash: str | None,
    ) -> None:
        row = self._rows.get(occurrence)
        if row is None:
            return
        row.match_basis = "id" if id_matched else "title"
        if site_id and info_hash:
            self.sources[row.candidate_id] = (site_id, info_hash)

    def _display(self, value: str) -> str:
        if self._display_sanitizer is not None:
            value = self._display_sanitizer(value)
        return bound_display_name(value)

    def bind(
        self,
        raw_count: int,
        displayed: Sequence[tuple[str, str | None]],
    ) -> None:
        """Bind the first displayed occurrences. ``raw_count`` includes the rest."""
        if self._bound:
            msg = "scoring observer is already bound"
            raise ValueError(msg)
        if isinstance(raw_count, bool) or not isinstance(raw_count, int):
            msg = "raw_count must be a non-negative integer"
            raise TypeError(msg)
        if raw_count < 0:
            msg = "raw_count must be a non-negative integer"
            raise ValueError(msg)
        expected = min(raw_count, self.max_candidates)
        if len(displayed) != expected:
            msg = "displayed occurrences must be the bounded prefix of the input"
            raise ValueError(msg)
        self._bound = True
        self._raw_count = raw_count
        for index, (title, indexer) in enumerate(displayed):
            self._rows[index] = _CandidateBuilder(
                candidate_id=uuid4(),
                title=self._display(title),
                indexer=None if indexer is None else self._display(indexer),
            )

    def is_observed(self, occurrence: int) -> bool:
        return occurrence in self._rows

    def record_gate(
        self,
        occurrence: int,
        *,
        stage: GateStage,
        final_score: int,
        seeders: int | None = None,
        seeder_limit: int | None = None,
        size_bytes: int | None = None,
        min_size_mb: int | None = None,
        max_size_mb: int | None = None,
        id_matched: bool | None = None,
        query_requests_special: bool | None = None,
        media_year: int | None = None,
    ) -> None:
        row = self._open(occurrence)
        if row is None:
            return
        self._finish(
            row,
            outcome="rejected",
            stage=stage,
            final_score=final_score,
            event=ScoreEvent(
                kind="gate",
                stage=stage,
                final_score=final_score,
                seeders=seeders,
                seeder_limit=seeder_limit,
                size_bytes=size_bytes,
                min_size_mb=min_size_mb,
                max_size_mb=max_size_mb,
                id_matched=id_matched,
                query_requests_special=query_requests_special,
                media_year=media_year,
            ),
        )

    def record_ruleset(self, occurrence: int, name: str) -> None:
        row = self._open(occurrence)
        if row is None:
            return
        self._append(row, ScoreEvent(kind="ruleset", name=self._display(name)))

    def record_rule(
        self,
        occurrence: int,
        *,
        kind: RuleKind,
        ruleset_name: str,
        rule_name: str,
        matched: bool,
        delta: int,
        skipped_reason: SkippedReason | None,
    ) -> None:
        row = self._open(occurrence)
        if row is None:
            return
        self._append(
            row,
            ScoreEvent(
                kind=kind,
                name=self._display(rule_name),
                ruleset_name=self._display(ruleset_name),
                matched=matched,
                delta=delta,
                skipped_reason=skipped_reason,
            ),
        )

    def record_option(
        self,
        occurrence: int,
        *,
        kind: OptionKind,
        name: str | None,
        matched: bool,
        delta: int,
        dropped: bool,
        allow_mode: AllowMode,
    ) -> None:
        row = self._open(occurrence)
        if row is None:
            return
        self._append(
            row,
            ScoreEvent(
                kind=kind,
                name=None if name is None else self._display(name),
                matched=matched,
                delta=delta,
                dropped=dropped,
                allow_mode=allow_mode,
            ),
        )

    def record_language(
        self,
        occurrence: int,
        *,
        kind: LanguageKind,
        matched: bool,
        delta: int,
        name: str | None,
    ) -> None:
        row = self._open(occurrence)
        if row is None:
            return
        self._append(
            row,
            ScoreEvent(
                kind=kind,
                name=None if name is None else self._display(name),
                matched=matched,
                delta=delta,
            ),
        )

    def record_recency(
        self,
        occurrence: int,
        *,
        matched: bool,
        delta: int,
        age: int | None,
    ) -> None:
        row = self._open(occurrence)
        if row is None:
            return
        self._append(
            row,
            ScoreEvent(kind="recency", matched=matched, delta=delta, age=age),
        )

    def record_score_rejected(self, occurrence: int, *, final_score: int) -> None:
        row = self._open(occurrence)
        if row is None:
            return
        self._finish(
            row,
            outcome="rejected",
            stage=GateStage.score_non_positive,
            final_score=final_score,
            event=ScoreEvent(
                kind="score_non_positive",
                stage=GateStage.score_non_positive,
                final_score=final_score,
            ),
        )

    def record_accepted(
        self,
        occurrence: int,
        *,
        rank: int,
        final_score: int,
        tied_with_count: int,
    ) -> None:
        row = self._open(occurrence)
        if row is None:
            return
        self._finish(
            row,
            outcome="accepted",
            stage=None,
            final_score=final_score,
            rank=rank,
            tied_with_count=tied_with_count,
            event=ScoreEvent(
                kind="accepted",
                rank=rank,
                tied_with_count=tied_with_count,
                final_score=final_score,
            ),
        )

    def report(self) -> ScoringObservationReport:
        """Return the trace. Terminal outcomes stay present when the event list is full."""
        candidates: list[CandidateObservation] = []
        for row in self._rows.values():
            outcome = row.outcome
            final_score = row.final_score
            if outcome is None or final_score is None:
                msg = "scoring observation row has no terminal outcome"
                raise RuntimeError(msg)
            candidates.append(
                CandidateObservation(
                    candidate_id=row.candidate_id,
                    title=row.title,
                    indexer=row.indexer,
                    match_basis=row.match_basis,
                    outcome=outcome,
                    rejection_stage=row.rejection_stage,
                    final_score=final_score,
                    rank=row.rank,
                    tied_with_count=row.tied_with_count,
                    trace_truncated=row.trace_truncated,
                    events=list(row.events),
                )
            )
        return ScoringObservationReport(
            version=REPORT_VERSION,
            scope=REPORT_SCOPE,
            raw_count=self._raw_count,
            explained_count=len(candidates),
            omitted_count=self._raw_count - len(candidates),
            candidates=candidates,
        )

    def _open(self, occurrence: int) -> _CandidateBuilder | None:
        row = self._rows.get(occurrence)
        if row is None or row.outcome is not None:
            return None
        return row

    def _append(self, row: _CandidateBuilder, event: ScoreEvent) -> None:
        if len(row.events) >= self.max_events:
            row.trace_truncated = True
            return
        row.events.append(event)

    def _finish(
        self,
        row: _CandidateBuilder,
        *,
        outcome: Literal["accepted", "rejected"],
        stage: GateStage | None,
        final_score: int,
        event: ScoreEvent,
        rank: int | None = None,
        tied_with_count: int | None = None,
    ) -> None:
        self._append(row, event)
        row.outcome = outcome
        row.rejection_stage = stage
        row.final_score = final_score
        row.rank = rank
        row.tied_with_count = tied_with_count
