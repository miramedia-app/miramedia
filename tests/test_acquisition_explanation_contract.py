"""Bounds and redaction for the movie acquisition explanation contract."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from miramedia.indexers.explanation import (
    AcquisitionExplanationCandidate,
    AcquisitionExplanationEvent,
    AcquisitionExplanationRequest,
    AcquisitionExplanationResponse,
    project_explanation,
    redact_display_text,
)
from miramedia.indexers.scoring_observer import (
    DISPLAY_NAME_LIMIT,
    HARD_MAX_CANDIDATES,
    HARD_MAX_EVENTS,
    CandidateObservation,
    ScoreEvent,
    ScoringDecisionObserver,
    ScoringObservationReport,
)

_FRAGMENT = "ZQSECRET"
_TAIL = "AFTERCUT"
_BANNED_FIELDS = {
    "download_url",
    "details",
    "config",
    "exception",
    "traceback",
    "id",
}
_MEDIA_ID = uuid4()


def _request(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {"context": "movie", "media_id": str(_MEDIA_ID)}
    body.update(overrides)
    return body


def _event(**overrides: object) -> ScoreEvent:
    data: dict[str, object] = {"kind": "accepted", "final_score": 4, "rank": 1}
    data.update(overrides)
    return ScoreEvent(**data)


def _candidate(**overrides: object) -> CandidateObservation:
    data: dict[str, object] = {
        "candidate_id": uuid4(),
        "title": "Some Movie",
        "indexer": None,
        "outcome": "accepted",
        "final_score": 4,
        "rank": 1,
        "tied_with_count": 0,
        "trace_truncated": False,
        "events": [_event()],
    }
    data.update(overrides)
    return CandidateObservation(**data)


def _report(**overrides: object) -> ScoringObservationReport:
    data: dict[str, object] = {
        "raw_count": 0,
        "explained_count": 0,
        "omitted_count": 0,
        "candidates": [],
    }
    data.update(overrides)
    return ScoringObservationReport(**data)


def _project(report: ScoringObservationReport) -> AcquisitionExplanationResponse:
    return project_explanation(
        report,
        context="movie",
        media_id=_MEDIA_ID,
        generated_at=datetime(2026, 10, 16, 12, 0, tzinfo=UTC),
        elapsed_ms=0,
    )


def _keys(value: object):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _keys(child)


def _crossing(marker: str) -> str:
    prefix_len = DISPLAY_NAME_LIMIT - len(marker) - len(_FRAGMENT)
    title = ("N" * prefix_len) + marker + _FRAGMENT + _TAIL
    assert _FRAGMENT in title[:DISPLAY_NAME_LIMIT]
    assert len(title) > DISPLAY_NAME_LIMIT
    return title


@pytest.mark.parametrize(
    "context",
    ["season", "episode", "custom_query", "stream"],
)
def test_request_rejects_other_contexts(context: str) -> None:
    with pytest.raises(ValidationError):
        AcquisitionExplanationRequest.model_validate(_request(context=context))


@pytest.mark.parametrize(
    "extra",
    [
        {"season_number": 1},
        {"episode_number": 1},
        {"context": "show"},
        {"context": "show", "episode_number": 2},
        {"context": "show", "season_number": 0},
        {"context": "show", "season_number": 1, "episode_number": 0},
        {"context": "show", "season_number": "1"},
    ],
)
def test_request_rejects_bad_scope(extra: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AcquisitionExplanationRequest.model_validate(_request(**extra))


def test_request_accepts_show_season_and_episode() -> None:
    season = AcquisitionExplanationRequest.model_validate(
        _request(context="show", season_number=2)
    )
    episode = AcquisitionExplanationRequest.model_validate(
        _request(context="show", season_number=2, episode_number=5)
    )
    assert (season.season_number, season.episode_number) == (2, None)
    assert (episode.season_number, episode.episode_number) == (2, 5)


@pytest.mark.parametrize(
    "extra",
    [
        {"quality": ["1080p"]},
        {"download_url": "magnet:?xt=urn:btih:abc"},
        {"query": "custom"},
        {"candidates": []},
    ],
)
def test_request_rejects_extra_fields(extra: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AcquisitionExplanationRequest.model_validate(_request(**extra))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_candidates", None),
        ("max_candidates", True),
        ("max_candidates", False),
        ("max_candidates", 0),
        ("max_candidates", HARD_MAX_CANDIDATES + 1),
        ("max_candidates", 1.5),
        ("max_candidates", "50"),
        ("max_events", None),
        ("max_events", True),
        ("max_events", False),
        ("max_events", 0),
        ("max_events", HARD_MAX_EVENTS + 1),
    ],
)
def test_request_rejects_bad_caps(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        AcquisitionExplanationRequest.model_validate(_request(**{field: value}))


def test_request_defaults_match_the_hard_bounds() -> None:
    body = AcquisitionExplanationRequest.model_validate(_request())
    assert body.context == "movie"
    assert body.media_id == _MEDIA_ID
    assert body.max_candidates == HARD_MAX_CANDIDATES == 50
    assert body.max_events == HARD_MAX_EVENTS == 200
    AcquisitionExplanationRequest.model_validate(
        _request(max_candidates=1, max_events=1)
    )


def test_response_models_reject_nested_unknown_fields() -> None:
    projected = _project(
        _report(raw_count=1, explained_count=1, candidates=[_candidate()])
    )
    payload = projected.model_dump(mode="json")
    payload["download_url"] = "magnet:?xt=urn:btih:abc"
    with pytest.raises(ValidationError):
        AcquisitionExplanationResponse.model_validate(payload)

    candidate = payload.copy()
    del candidate["download_url"]
    candidate["candidates"][0]["download_url"] = "https://indexer.example/get"
    with pytest.raises(ValidationError):
        AcquisitionExplanationResponse.model_validate(candidate)

    event_payload = candidate.copy()
    event_payload["candidates"] = [dict(payload["candidates"][0])]
    event_payload["candidates"][0]["events"][0]["traceback"] = "secret"
    with pytest.raises(ValidationError):
        AcquisitionExplanationResponse.model_validate(event_payload)


def test_response_rejects_unsafe_scalars() -> None:
    payload = _project(_report()).model_dump(mode="json")
    payload["generated_at"] = "2026-10-16T12:00:00"
    with pytest.raises(ValidationError):
        AcquisitionExplanationResponse.model_validate(payload)
    payload = _project(_report()).model_dump(mode="json")
    payload["elapsed_ms"] = -1
    with pytest.raises(ValidationError):
        AcquisitionExplanationResponse.model_validate(payload)
    payload = _project(_report()).model_dump(mode="json")
    payload["counts_exclude_pre_evaluator_filters"] = False
    with pytest.raises(ValidationError):
        AcquisitionExplanationResponse.model_validate(payload)
    payload = _project(_report()).model_dump(mode="json")
    payload["outside_scope"] = []
    with pytest.raises(ValidationError):
        AcquisitionExplanationResponse.model_validate(payload)
    payload = _project(_report()).model_dump(mode="json")
    payload["version"] = "2"
    with pytest.raises(ValidationError):
        AcquisitionExplanationResponse.model_validate(payload)


def test_empty_report_projection_is_bounded() -> None:
    body = _project(_report())
    dumped = body.model_dump(mode="json")
    assert body.scope == "evaluator_only"
    assert body.context == "movie"
    assert body.raw_count == 0
    assert body.explained_count == 0
    assert body.omitted_count == 0
    assert body.candidates == []
    assert body.retrieval_cache_written is False
    assert body.counts_exclude_pre_evaluator_filters is True
    assert body.trace_truncated is False
    assert body.elapsed_ms == 0
    assert body.generated_at.tzinfo is not None
    assert len(body.outside_scope) == 8
    assert all(label.observed is False for label in body.outside_scope)
    assert _BANNED_FIELDS.isdisjoint(_keys(dumped))


def test_null_indexer_stays_null() -> None:
    body = _project(
        _report(
            raw_count=1,
            explained_count=1,
            omitted_count=0,
            candidates=[_candidate(indexer=None)],
        )
    )
    assert body.retrieval_cache_written is True
    assert body.candidates[0].indexer is None


def test_projection_redacts_short_secret_spans() -> None:
    secret_url = f"https://user:{_FRAGMENT}@indexer.example/get?passkey={_FRAGMENT}"
    row = _candidate(
        title=f"Some Movie {secret_url}",
        indexer=f"token={_FRAGMENT}&ok=1",
        events=[
            _event(
                kind="title_rule",
                name=f"apikey={_FRAGMENT}",
                ruleset_name=f"rule magnet:?xt=urn:btih:{_FRAGMENT}",
            )
        ],
    )
    body = _project(_report(raw_count=1, explained_count=1, candidates=[row]))
    blob = body.model_dump_json()
    dumped = body.model_dump(mode="json")
    assert _FRAGMENT not in blob
    assert "magnet:?" not in blob
    assert "https://" not in blob
    assert _BANNED_FIELDS.isdisjoint(_keys(dumped))
    assert body.candidates[0].indexer == "[redacted]&ok=1"
    assert _BANNED_FIELDS.isdisjoint(AcquisitionExplanationResponse.model_fields)
    assert _BANNED_FIELDS.isdisjoint(AcquisitionExplanationCandidate.model_fields)
    assert _BANNED_FIELDS.isdisjoint(AcquisitionExplanationEvent.model_fields)


def test_event_allowlist_matches_the_observer_event() -> None:
    assert set(AcquisitionExplanationEvent.model_fields) == set(ScoreEvent.model_fields)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("plain name", "plain name"),
        ("", "[redacted]"),
        ("magnet:?xt=urn:btih:AAA rest", "[redacted] rest"),
        ("see https://indexer.example/a next", "see [redacted] next"),
        ("see http://indexer.example/a next", "see [redacted] next"),
        ("PassKey=Secret&keep=1", "[redacted]&keep=1"),
        ("apikey=Secret tail", "[redacted] tail"),
        ("api_key=Secret tail", "[redacted] tail"),
        ("token=Secret tail", "[redacted] tail"),
    ],
)
def test_redactor_replaces_only_secret_spans(raw: str, expected: str) -> None:
    assert redact_display_text(raw) == expected


def test_secrets_that_cross_the_cutoff_do_not_survive() -> None:
    title = _crossing("passkey=")
    indexer = _crossing("https://indexer.example/")
    ruleset_name = _crossing("token=")
    seen: list[str] = []

    def _sanitize(value: str) -> str:
        seen.append(value)
        return redact_display_text(value)

    observer = ScoringDecisionObserver(max_events=5, display_sanitizer=_sanitize)
    observer.bind(1, [(title, indexer)])
    observer.record_rule(
        0,
        kind="title_rule",
        ruleset_name=ruleset_name,
        rule_name="plain",
        matched=False,
        delta=0,
        skipped_reason=None,
    )
    observer.record_accepted(0, rank=1, final_score=5, tied_with_count=0)

    assert title in seen
    assert indexer in seen
    assert ruleset_name in seen
    report = observer.report()
    body = _project(report)
    blob = body.model_dump_json()
    assert _FRAGMENT not in blob
    assert _TAIL not in blob
    assert "passkey=" not in blob
    assert "https://" not in blob
    assert len(body.candidates[0].title) <= DISPLAY_NAME_LIMIT
    assert body.candidates[0].indexer is not None
    assert len(body.candidates[0].indexer) <= DISPLAY_NAME_LIMIT
