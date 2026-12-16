"""Observer parity, bounds, and redaction for the live scoring evaluator."""

import inspect
import json

import pytest

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.scoring import (
    _apply_language_and_recency_scoring,
    _apply_quality_codec_scoring,
    evaluate_indexer_query_result,
    evaluate_indexer_query_results,
)
from miramedia.indexers.scoring_observer import (
    DISPLAY_NAME_LIMIT,
    HARD_MAX_CANDIDATES,
    HARD_MAX_EVENTS,
    CandidateObservation,
    GateStage,
    ScoreEvent,
    ScoringDecisionObserver,
    ScoringObservationReport,
    bound_display_name,
)
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

_SECRET = "SENTINEL-CRED-9f3a"
_SECRET_URL = f"https://user:{_SECRET}@indexer.example/get?passkey={_SECRET}"
_BANNED_FIELDS = {"download_url", "details", "config", "exception", "traceback"}


def _movie() -> Movie:
    return Movie(
        name="Some Movie",
        year=2024,
        library="/movies",
        overview="",
        external_id="tt1",
        metadata_provider="native",
    )


def _show(name: str, year: int) -> Show:
    return Show(
        name=name,
        year=year,
        library="/tv",
        overview="",
        external_id="tt-show",
        metadata_provider="native",
    )


def _result(title: str, **kwargs: object) -> IndexerQueryResult:
    data: dict[str, object] = {
        "title": title,
        "download_url": "magnet:?xt=urn:btih:0",
        "seeders": 10,
        "flags": [],
        "size": 2_000_000_000,
        "usenet": False,
        "age": 1,
        "indexer": "x",
    }
    data.update(kwargs)
    return IndexerQueryResult(**data)


def _indexer_config(monkeypatch, **overrides):
    from miramedia.config import MiraMediaConfig
    from miramedia.indexers.config import IndexerConfig

    config = MiraMediaConfig()
    config.indexers = IndexerConfig(**overrides)
    monkeypatch.setattr("miramedia.indexers.scoring.MiraMediaConfig", lambda: config)
    return config.indexers


def _events(row: CandidateObservation, kind: str) -> list[ScoreEvent]:
    return [event for event in row.events if event.kind == kind]


def _positions(
    kept: list[IndexerQueryResult], source: list[IndexerQueryResult]
) -> list[int]:
    return [next(i for i, row in enumerate(source) if row is item) for item in kept]


def _recovery_rules():
    from miramedia.indexers.config import (
        IndexerFlagScoringRule,
        ScoringRuleSet,
        TitleScoringRule,
    )

    return {
        "title_scoring_rules": [
            TitleScoringRule(name="pen", keywords=["zzpen"], score_modifier=-10000),
            TitleScoringRule(name="boost", keywords=["zzboost"], score_modifier=11000),
            TitleScoringRule(
                name="off",
                keywords=["zzboost"],
                score_modifier=-50000,
                enabled=False,
            ),
            TitleScoringRule(
                name="orphan", keywords=["zzboost"], score_modifier=-50000
            ),
        ],
        "indexer_flag_scoring_rules": [
            IndexerFlagScoringRule(name="free", flags=["freeleech"], score_modifier=15),
        ],
        "scoring_rule_sets": [
            ScoringRuleSet(
                name="first", libraries=["ALL_MOVIES"], rule_names=["pen", "off"]
            ),
            ScoringRuleSet(
                name="second", libraries=["/movies"], rule_names=["boost", "free"]
            ),
            ScoringRuleSet(name="tv-only", libraries=["ALL_TV"], rule_names=["pen"]),
        ],
    }


@pytest.mark.parametrize(
    ("kwargs", "exc"),
    [
        ({"max_candidates": 0}, ValueError),
        ({"max_candidates": -1}, ValueError),
        ({"max_candidates": HARD_MAX_CANDIDATES + 1}, ValueError),
        ({"max_candidates": True}, TypeError),
        ({"max_candidates": False}, TypeError),
        ({"max_candidates": 1.5}, TypeError),
        ({"max_events": 0}, ValueError),
        ({"max_events": HARD_MAX_EVENTS + 1}, ValueError),
        ({"max_events": True}, TypeError),
    ],
)
def test_invalid_caps_are_rejected(kwargs, exc) -> None:
    with pytest.raises(exc, match="must be an integer"):
        ScoringDecisionObserver(**kwargs)


def test_default_caps_match_the_hard_bounds() -> None:
    observer = ScoringDecisionObserver()
    assert observer.max_candidates == HARD_MAX_CANDIDATES == 50
    assert observer.max_events == HARD_MAX_EVENTS == 200
    ScoringDecisionObserver(max_candidates=1, max_events=1)
    ScoringDecisionObserver(max_candidates=50, max_events=200)


def test_bind_rejects_a_prefix_that_breaks_the_cap() -> None:
    observer = ScoringDecisionObserver(max_candidates=1)
    with pytest.raises(ValueError, match="bounded prefix"):
        observer.bind(2, [("Kept", None), ("Extra", None)])
    with pytest.raises(TypeError, match="raw_count"):
        observer.bind(True, [])


def test_collector_keeps_the_terminal_outcome_when_the_event_budget_is_full() -> None:
    observer = ScoringDecisionObserver(max_candidates=1, max_events=1)
    observer.bind(1, [("Some Movie", "x")])
    observer.record_ruleset(0, "first")
    observer.record_ruleset(0, "second")
    observer.record_accepted(0, rank=4, final_score=10, tied_with_count=2)

    row = observer.report().candidates[0]
    assert row.trace_truncated is True
    assert len(row.events) == 1
    assert row.events[0].kind == "ruleset"
    assert row.outcome == "accepted"
    assert row.rank == 4
    assert row.final_score == 10
    assert row.tied_with_count == 2


def test_collector_keeps_the_first_failing_gate() -> None:
    observer = ScoringDecisionObserver(max_candidates=1, max_events=5)
    observer.bind(1, [("Some Movie", None)])
    observer.record_gate(
        0,
        stage=GateStage.minimum_seeders,
        final_score=0,
        seeders=1,
        seeder_limit=5,
    )
    observer.record_gate(
        0,
        stage=GateStage.year_movie,
        final_score=9,
        media_year=1999,
    )

    row = observer.report().candidates[0]
    assert row.outcome == "rejected"
    assert row.rejection_stage is GateStage.minimum_seeders
    assert row.final_score == 0
    assert row.rank is None
    assert [event.stage for event in row.events] == [GateStage.minimum_seeders]


def test_observer_argument_is_keyword_only() -> None:
    for fn in (
        evaluate_indexer_query_results,
        evaluate_indexer_query_result,
        _apply_quality_codec_scoring,
        _apply_language_and_recency_scoring,
    ):
        param = inspect.signature(fn).parameters["observer"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY
        assert param.default is None


def test_empty_input_report_is_evaluator_only(monkeypatch) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    observer = ScoringDecisionObserver()

    kept = evaluate_indexer_query_results([], _movie(), is_tv=False, observer=observer)

    report = observer.report()
    assert kept == []
    assert report.version == "1"
    assert report.scope == "evaluator_only"
    assert report.raw_count == 0
    assert report.explained_count == 0
    assert report.omitted_count == 0
    assert report.candidates == []


def test_observer_preserves_acceptance_order_and_scores(monkeypatch) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[], minimum_seeders=5)
    rows = [
        _result("Some Movie 2024 1080p BluRay x264-GRP", seeders=1),
        _result("Some Movie 2024 720p WEB-DL x264-GRP", seeders=10),
        _result("Some Movie 2024 1080p WEB-DL x265-GRP", seeders=10),
    ]
    off_rows = [row.model_copy(deep=True) for row in rows]
    on_rows = [row.model_copy(deep=True) for row in rows]
    off = evaluate_indexer_query_results(off_rows, _movie(), is_tv=False)
    on = evaluate_indexer_query_results(
        on_rows, _movie(), is_tv=False, observer=ScoringDecisionObserver()
    )

    assert _positions(off, off_rows) == _positions(on, on_rows) == [2, 1]
    assert [row.score for row in off] == [row.score for row in on] == [600, 400]
    assert [row.score for row in off_rows] == [row.score for row in on_rows]
    assert off_rows[0].score == on_rows[0].score == 0

    _indexer_config(monkeypatch, scoring_rule_sets=[])
    codec_row = _result("Some Movie 2024 1080p BluRay x264-GRP")
    off_codec = codec_row.model_copy(deep=True)
    on_codec = codec_row.model_copy(deep=True)
    assert (
        evaluate_indexer_query_results(
            [off_codec], _movie(), is_tv=False, codec_allowed=["AV1"]
        )
        == []
    )
    assert (
        evaluate_indexer_query_results(
            [on_codec],
            _movie(),
            is_tv=False,
            codec_allowed=["AV1"],
            observer=ScoringDecisionObserver(),
        )
        == []
    )
    assert off_codec.score == on_codec.score == 300

    _indexer_config(monkeypatch, **_recovery_rules())
    title = "Some Movie 2024 zzpen zzboost 1080p BluRay x264-GRP"
    off_recover = _result(title, flags=["freeleech"])
    on_recover = off_recover.model_copy(deep=True)
    off_kept = evaluate_indexer_query_results([off_recover], _movie(), is_tv=False)
    on_kept = evaluate_indexer_query_results(
        [on_recover], _movie(), is_tv=False, observer=ScoringDecisionObserver()
    )
    assert off_kept[0] is off_recover
    assert on_kept[0] is on_recover
    assert off_recover.score == on_recover.score == 1515


def test_gate_traces_use_the_first_failing_stage(monkeypatch) -> None:
    _indexer_config(
        monkeypatch,
        minimum_seeders=5,
        maximum_seeders=20,
        min_size_mb=100,
        max_size_mb=5000,
        scoring_rule_sets=[],
    )
    rows = [
        _result("Some Movie 1999 1080p HDCAM x264-GRP", seeders=1),
        _result("Some Movie 2024 1080p BluRay x264-GRP", seeders=50),
        _result("Some Movie 2024 1080p BluRay x264-GRP", size=1000),
        _result("Totally Unrelated 1080p BluRay x264-GRP"),
        _result("Some Movie S01E01 2024 1080p BluRay x264-GRP"),
        _result("Some Movie 1999 1080p BluRay x264-GRP"),
    ]
    observer = ScoringDecisionObserver()

    kept = evaluate_indexer_query_results(
        rows, _movie(), is_tv=False, observer=observer
    )

    report = observer.report()
    assert kept == []
    assert [row.rejection_stage for row in report.candidates] == [
        GateStage.minimum_seeders,
        GateStage.maximum_seeders,
        GateStage.size_limits,
        GateStage.relevance,
        GateStage.tv_marker_movie,
        GateStage.year_movie,
    ]
    assert all(
        row.outcome == "rejected" and row.rank is None for row in report.candidates
    )
    assert rows[0].score == 0
    assert report.candidates[0].events[0].seeders == 1
    assert report.candidates[0].events[0].seeder_limit == 5
    assert report.candidates[2].events[0].size_bytes == 1000
    assert report.candidates[3].events[0].id_matched is False
    assert report.candidates[5].events[0].media_year == 2024
    assert [event.kind for event in report.candidates[0].events] == ["gate"]


def test_id_match_and_alias_are_not_relevance_rejects(monkeypatch) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    matched = _result("Totally Unrelated 1080p BluRay x264-GRP", id_matched=True)
    observer = ScoringDecisionObserver()
    kept = evaluate_indexer_query_results(
        [matched], _movie(), is_tv=False, observer=observer
    )

    row = observer.report().candidates[0]
    assert kept == [matched]
    assert row.outcome == "accepted"
    assert row.candidate_id != matched.id
    assert _events(row, "gate") == []

    show = _show("Alpha Series", 2015)
    show.alternative_titles = ["Beta Alias"]
    alias = _result("Beta Alias S01E01 1080p WEB-DL x264-GRP")
    alias_observer = ScoringDecisionObserver()
    alias_kept = evaluate_indexer_query_results(
        [alias], show, is_tv=True, observer=alias_observer
    )
    alias_row = alias_observer.report().candidates[0]
    assert alias_kept == [alias]
    assert alias_row.outcome == "accepted"
    assert alias_row.rejection_stage is None


def test_custom_tv_query_and_show_year_stay_in_the_evaluator_trace(monkeypatch) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    show = _show("Doctor Who", 2005)
    markerless = _result("Doctor Who 2024 1080p BluRay x264-GRP")
    observer = ScoringDecisionObserver()
    kept = evaluate_indexer_query_results(
        [markerless],
        show,
        is_tv=True,
        query_override="Doctor Who",
        observer=observer,
    )

    assert kept == []
    assert (
        observer.report().candidates[0].rejection_stage
        is GateStage.tv_marker_custom_query
    )
    assert observer.report().candidates[0].events[0].query_requests_special is False

    missing = _result("Doctor Who S01E01 1080p WEB-DL x264-GRP")
    miss_observer = ScoringDecisionObserver()
    evaluate_indexer_query_results(
        [missing],
        show,
        is_tv=True,
        query_override="Doctor Who missingword",
        observer=miss_observer,
    )
    assert miss_observer.report().candidates[0].rejection_stage is GateStage.relevance

    special = _result("Doctor Who Christmas Special 2025 1080p WEB-DL x264-GRP")
    special_observer = ScoringDecisionObserver()
    special_kept = evaluate_indexer_query_results(
        [special],
        show,
        is_tv=True,
        query_override="Doctor Who Christmas Special",
        observer=special_observer,
    )
    assert special_kept == [special]
    assert special_observer.report().candidates[0].outcome == "accepted"

    tv = _show("Supergirl", 2015)
    episode = _result("Supergirl 2021 S06E01 1080p WEB-DL x265-GRP")
    year_observer = ScoringDecisionObserver()
    year_kept = evaluate_indexer_query_results(
        [episode], tv, is_tv=True, observer=year_observer
    )
    assert year_kept == [episode]
    assert year_observer.report().candidates[0].final_score == 600
    assert all(
        event.stage is not GateStage.year_movie
        for event in year_observer.report().candidates[0].events
    )


def test_ruleset_trace_uses_applied_rules_only(monkeypatch) -> None:
    _indexer_config(monkeypatch, **_recovery_rules())
    movie_row = _result(
        "Some Movie 2024 zzpen zzboost 1080p BluRay x264-GRP",
        flags=["freeleech"],
    )
    observer = ScoringDecisionObserver()
    kept = evaluate_indexer_query_results(
        [movie_row], _movie(), is_tv=False, observer=observer
    )
    row = observer.report().candidates[0]

    assert kept == [movie_row]
    assert row.outcome == "accepted"
    assert row.final_score == 1515
    assert row.rank == 1
    assert [event.name for event in _events(row, "ruleset")] == ["first", "second"]
    pen = next(event for event in row.events if event.name == "pen")
    assert pen.kind == "title_rule"
    assert pen.matched is True
    assert pen.delta == -10000
    disabled = next(event for event in row.events if event.name == "off")
    assert disabled.skipped_reason == "disabled"
    assert disabled.delta == 0
    assert disabled.matched is False
    assert all(event.name != "orphan" for event in row.events)
    boost = next(event for event in row.events if event.name == "boost")
    assert boost.delta == 11000
    flag = next(event for event in row.events if event.kind == "flag_rule")
    assert flag.name == "free"
    assert flag.delta == 15
    assert _events(row, "score_non_positive") == []
    assert row.events[-1].kind == "accepted"

    show = _show("Some Movie", 2024)
    tv_row = _result(
        "Some Movie 2024 zzpen zzboost S01E01 1080p BluRay x264-GRP",
        flags=["freeleech"],
    )
    tv_observer = ScoringDecisionObserver()
    tv_kept = evaluate_indexer_query_results(
        [tv_row], show, is_tv=True, observer=tv_observer
    )
    tv_trace = tv_observer.report().candidates[0]
    assert tv_kept == []
    assert tv_row.score == -9500
    assert tv_trace.outcome == "rejected"
    assert tv_trace.rejection_stage is GateStage.score_non_positive
    assert tv_trace.final_score == -9500
    assert [event.name for event in _events(tv_trace, "ruleset")] == ["tv-only"]
    assert all(
        event.name not in {"boost", "off", "orphan"} for event in tv_trace.events
    )


def test_quality_and_codec_modes(monkeypatch) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    title = "Some Movie 2024 1080p BluRay x264-GRP"

    def trace(
        option_title: str, **kwargs: object
    ) -> tuple[list[IndexerQueryResult], CandidateObservation, IndexerQueryResult]:
        row = _result(option_title)
        observer = ScoringDecisionObserver()
        kept = evaluate_indexer_query_results(
            [row], _movie(), is_tv=False, observer=observer, **kwargs
        )
        return kept, observer.report().candidates[0], row

    kept, row, source = trace(title)
    assert kept == [source]
    assert row.final_score == 500
    quality = _events(row, "quality")[0]
    codec = _events(row, "codec")[0]
    assert quality.allow_mode == "default"
    assert quality.delta == 300
    assert quality.dropped is False
    assert quality.name == "1080p (Full HD)"
    assert codec.delta == 200
    assert codec.name == "H.264 (AVC)"
    assert _events(row, "language_rejected") == []
    assert _events(row, "recency") == []

    kept, row, source = trace(title, quality_allowed=[], codec_allowed=[])
    assert kept == []
    assert source.score == 0
    assert row.rejection_stage is GateStage.score_non_positive
    assert _events(row, "quality")[0].allow_mode == "any"
    assert _events(row, "quality")[0].delta == 0
    assert _events(row, "quality")[0].dropped is False
    assert _events(row, "codec")[0].allow_mode == "any"
    assert _events(row, "codec")[0].delta == 0
    assert row.events[-1].kind == "score_non_positive"

    kept, row, source = trace(title, quality_allowed=["1080p (Full HD)"])
    assert kept == [source]
    assert _events(row, "quality")[0].allow_mode == "whitelist"
    assert _events(row, "quality")[0].delta == 300
    assert _events(row, "quality")[0].dropped is False

    kept, row, source = trace(title, quality_allowed=["720p (HD)"])
    assert kept == []
    assert source.score == 0
    missed = _events(row, "quality")[0]
    assert missed.matched is True
    assert missed.dropped is True
    assert missed.delta == 0
    assert missed.name == "1080p (Full HD)"
    assert _events(row, "codec") == []
    assert row.rejection_stage is GateStage.quality_codec

    kept, row, source = trace(title, codec_allowed=["AV1"])
    assert kept == []
    assert source.score == 300
    assert row.final_score == 300
    assert _events(row, "quality")[0].delta == 300
    assert _events(row, "quality")[0].dropped is False
    missed_codec = _events(row, "codec")[0]
    assert missed_codec.matched is True
    assert missed_codec.dropped is True
    assert missed_codec.delta == 0
    assert missed_codec.name == "H.264 (AVC)"
    assert row.rejection_stage is GateStage.quality_codec

    kept, row, source = trace("Some Movie 2024 BluRay GRP")
    assert kept == []
    assert source.score == 0
    assert _events(row, "quality")[0].matched is False
    assert _events(row, "quality")[0].name is None
    assert _events(row, "codec") == []
    assert row.rejection_stage is GateStage.quality_codec


def test_language_and_recency_deltas(monkeypatch) -> None:
    _indexer_config(
        monkeypatch,
        scoring_rule_sets=[],
        rejected_languages=["french"],
        preferred_languages=["nordic"],
        recency_bonus=30,
        recency_decay_days=10,
    )
    rejected = _result("Some Movie 2024 french 1080p BluRay x264-GRP", age=11)
    rejected_observer = ScoringDecisionObserver()
    rejected_kept = evaluate_indexer_query_results(
        [rejected], _movie(), is_tv=False, observer=rejected_observer
    )
    rejected_row = rejected_observer.report().candidates[0]
    assert rejected_kept == []
    assert rejected.score == -9500
    assert rejected_row.rejection_stage is GateStage.score_non_positive
    language = _events(rejected_row, "language_rejected")[0]
    assert language.matched is True
    assert language.delta == -10000
    assert language.name == "french"

    preferred = _result("Some Movie 2024 nordic 1080p BluRay x264-GRP", age=0)
    preferred_observer = ScoringDecisionObserver()
    preferred_kept = evaluate_indexer_query_results(
        [preferred], _movie(), is_tv=False, observer=preferred_observer
    )
    preferred_row = preferred_observer.report().candidates[0]
    assert preferred_kept == [preferred]
    assert preferred_row.final_score == 630
    assert _events(preferred_row, "language_preferred")[0].delta == 100
    assert _events(preferred_row, "recency")[0].delta == 30
    assert _events(preferred_row, "recency")[0].age == 0
    assert _events(preferred_row, "language_rejected")[0].matched is False
    assert _events(preferred_row, "language_rejected")[0].delta == 0


def test_ranks_follow_the_full_accepted_list(monkeypatch) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    weak = _result("Some Movie 2024 720p WEB-DL x264-GRP", seeders=100)
    strong = _result("Some Movie 2024 1080p WEB-DL x265-GRP", seeders=1)
    observer = ScoringDecisionObserver(max_candidates=1)
    kept = evaluate_indexer_query_results(
        [weak, strong], _movie(), is_tv=False, observer=observer
    )
    report = observer.report()

    assert kept == [strong, weak]
    assert report.raw_count == 2
    assert report.explained_count == 1
    assert report.omitted_count == 1
    assert report.candidates[0].rank == 2
    assert report.candidates[0].tied_with_count == 0
    assert report.candidates[0].final_score == 400

    tied_a = _result("Some Movie 2024 1080p BluRay x264-GRP", seeders=8)
    tied_b = _result("Some Movie 2024 1080p BluRay x264-GRP", seeders=8)
    tie_observer = ScoringDecisionObserver(max_candidates=1)
    tie_kept = evaluate_indexer_query_results(
        [tied_a, tied_b], _movie(), is_tv=False, observer=tie_observer
    )
    assert tie_kept == [tied_a, tied_b]
    assert tie_observer.report().candidates[0].rank == 1
    assert tie_observer.report().candidates[0].tied_with_count == 1


def test_more_than_fifty_rows_explain_the_prefix_and_rank_the_full_list(
    monkeypatch,
) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    omitted_token = "OMITTED-TITLE-TOKEN"
    rows = [
        _result(
            "Some Movie 2024 1080p BluRay x264-GRP",
            seeders=index + 1,
            download_url=_SECRET_URL,
        )
        for index in range(50)
    ]
    rows.append(
        _result(
            f"Some Movie 2024 1080p BluRay x264-GRP {omitted_token}",
            seeders=51,
            download_url=_SECRET_URL,
        )
    )
    observer = ScoringDecisionObserver()

    kept = evaluate_indexer_query_results(
        rows, _movie(), is_tv=False, observer=observer
    )
    report = observer.report()
    blob = report.model_dump_json()

    assert kept[0] is rows[50]
    assert kept[-1] is rows[0]
    assert report.raw_count == 51
    assert report.explained_count == 50
    assert report.omitted_count == 1
    assert len(report.candidates) == 50
    assert report.candidates[0].rank == 51
    assert report.candidates[49].rank == 2
    assert omitted_token not in blob
    assert _SECRET not in blob
    assert _SECRET_URL not in blob
    assert "download_url" not in blob


def test_duplicate_titles_and_duplicate_occurrences_get_distinct_report_ids(
    monkeypatch,
) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    title = "Some Movie 2024 1080p BluRay x264-GRP"
    low = _result(title, seeders=4, download_url=_SECRET_URL)
    high = _result(title, seeders=9, download_url=_SECRET_URL)
    observer = ScoringDecisionObserver()
    kept = evaluate_indexer_query_results(
        [low, high], _movie(), is_tv=False, observer=observer
    )
    report = observer.report()

    assert kept == [high, low]
    assert [row.rank for row in report.candidates] == [2, 1]
    assert report.candidates[0].candidate_id != report.candidates[1].candidate_id
    assert report.candidates[0].candidate_id != low.id
    assert report.candidates[1].candidate_id != high.id
    assert report.candidates[0].title == title
    assert _SECRET not in report.model_dump_json()

    one = _result(title)
    dup_observer = ScoringDecisionObserver()
    dup_kept = evaluate_indexer_query_results(
        [one, one], _movie(), is_tv=False, observer=dup_observer
    )
    dup_rows = dup_observer.report().candidates
    assert dup_kept == [one, one]
    assert one.score == 1000
    assert [row.final_score for row in dup_rows] == [1000, 1000]
    assert [row.rank for row in dup_rows] == [1, 2]
    assert [row.tied_with_count for row in dup_rows] == [1, 1]
    assert dup_rows[0].candidate_id != dup_rows[1].candidate_id
    assert _events(dup_rows[0], "quality")[0].delta == 300
    assert _events(dup_rows[1], "quality")[0].delta == 300


def test_event_budget_does_not_change_the_decision(monkeypatch) -> None:
    from miramedia.indexers.config import ScoringRuleSet, TitleScoringRule

    rules = [
        TitleScoringRule(
            name=f"rule{index}", keywords=[f"tok{index}"], score_modifier=1
        )
        for index in range(8)
    ]
    tokens = " ".join(f"tok{index}" for index in range(8))
    _indexer_config(
        monkeypatch,
        title_scoring_rules=rules,
        scoring_rule_sets=[
            ScoringRuleSet(
                name="many",
                libraries=["ALL_MOVIES"],
                rule_names=[rule.name for rule in rules],
            )
        ],
    )
    accepted_row = _result(f"Some Movie 2024 {tokens} 1080p BluRay x264-GRP")
    accepted_observer = ScoringDecisionObserver(max_events=1)
    accepted_kept = evaluate_indexer_query_results(
        [accepted_row], _movie(), is_tv=False, observer=accepted_observer
    )
    accepted_trace = accepted_observer.report().candidates[0]
    assert accepted_kept == [accepted_row]
    assert accepted_row.score == 508
    assert accepted_trace.outcome == "accepted"
    assert accepted_trace.final_score == 508
    assert accepted_trace.rank == 1
    assert accepted_trace.trace_truncated is True
    assert len(accepted_trace.events) == 1
    assert all(event.kind != "accepted" for event in accepted_trace.events)

    rejected_row = _result(f"Some Movie 2024 {tokens} BluRay GRP")
    rejected_observer = ScoringDecisionObserver(max_events=1)
    rejected_kept = evaluate_indexer_query_results(
        [rejected_row], _movie(), is_tv=False, observer=rejected_observer
    )
    rejected_trace = rejected_observer.report().candidates[0]
    assert rejected_kept == []
    assert rejected_row.score == 8
    assert rejected_trace.outcome == "rejected"
    assert rejected_trace.rejection_stage is GateStage.quality_codec
    assert rejected_trace.final_score == 8
    assert rejected_trace.trace_truncated is True
    assert rejected_trace.rank is None


def test_display_names_are_bounded(monkeypatch) -> None:
    from miramedia.indexers.config import ScoringRuleSet, TitleScoringRule

    tail = "UNIQUE-TAIL-TOKEN"
    title = (
        "Some Movie 2024 "
        + ("A" * (DISPLAY_NAME_LIMIT + 40))
        + f" 1080p BluRay x264-GRP {tail}"
    )
    rule_tail = "RULETAIL"
    ruleset_name = ("N" * DISPLAY_NAME_LIMIT) + rule_tail
    rule_name = ("R" * DISPLAY_NAME_LIMIT) + "RULETAIL2"
    _indexer_config(
        monkeypatch,
        title_scoring_rules=[
            TitleScoringRule(name=rule_name, keywords=["zzmissing"], score_modifier=5)
        ],
        scoring_rule_sets=[
            ScoringRuleSet(
                name=ruleset_name, libraries=["ALL_MOVIES"], rule_names=[rule_name]
            )
        ],
    )
    row = _result(title)
    observer = ScoringDecisionObserver()
    kept = evaluate_indexer_query_results(
        [row], _movie(), is_tv=False, observer=observer
    )
    trace = observer.report().candidates[0]
    blob = observer.report().model_dump_json()

    assert kept == [row]
    assert row.title.endswith(tail)
    assert len(trace.title) == DISPLAY_NAME_LIMIT
    assert tail not in trace.title
    assert rule_tail not in blob
    assert "RULETAIL2" not in blob
    assert trace.events[0].name is not None
    assert len(trace.events[0].name) == DISPLAY_NAME_LIMIT


def test_serialized_report_omits_source_urls(monkeypatch) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    row = _result("Some Movie 2024 1080p BluRay x264-GRP", download_url=_SECRET_URL)
    observer = ScoringDecisionObserver()
    evaluate_indexer_query_results([row], _movie(), is_tv=False, observer=observer)
    report = observer.report()
    payload = report.model_dump(mode="json")
    blob = json.dumps(payload)

    assert isinstance(report, ScoringObservationReport)
    assert report.scope == "evaluator_only"
    assert _SECRET not in blob
    assert _SECRET_URL not in blob
    assert "download_url" not in blob
    assert _BANNED_FIELDS.isdisjoint(_json_keys(payload))
    for model in (ScoringObservationReport, CandidateObservation, ScoreEvent):
        assert _BANNED_FIELDS.isdisjoint(model.model_fields)


def test_default_sanitizer_preserves_the_plain_cutoff() -> None:
    raw = ("A" * DISPLAY_NAME_LIMIT) + "TAIL-TOKEN"
    indexer = ("B" * DISPLAY_NAME_LIMIT) + "INDEX-TAIL"
    plain = ScoringDecisionObserver()
    explicit = ScoringDecisionObserver(display_sanitizer=None)
    for observer in (plain, explicit):
        observer.bind(1, [(raw, indexer)])
        observer.record_accepted(0, rank=1, final_score=4, tied_with_count=0)
    left = plain.report().candidates[0]
    right = explicit.report().candidates[0]
    assert left.title == right.title == bound_display_name(raw)
    assert left.indexer == right.indexer == bound_display_name(indexer)
    assert len(left.title) == DISPLAY_NAME_LIMIT
    assert "TAIL-TOKEN" not in left.title
    assert "INDEX-TAIL" not in left.indexer


def test_sanitizer_sees_a_secret_that_crosses_the_cutoff() -> None:
    fragment = "ZQSECRET"
    tail = "AFTERCUT"
    marker = "passkey="
    prefix_len = DISPLAY_NAME_LIMIT - len(marker) - len(fragment)
    title = ("N" * prefix_len) + marker + fragment + tail
    assert fragment in title[:DISPLAY_NAME_LIMIT]
    assert len(title) > DISPLAY_NAME_LIMIT
    seen: list[str] = []

    def sanitize(value: str) -> str:
        seen.append(value)
        return value.replace(marker + fragment + tail, "[redacted]")

    observer = ScoringDecisionObserver(display_sanitizer=sanitize)
    observer.bind(1, [(title, None)])
    observer.record_rule(
        0,
        kind="title_rule",
        ruleset_name=title,
        rule_name="plain",
        matched=False,
        delta=0,
        skipped_reason=None,
    )
    observer.record_accepted(0, rank=1, final_score=5, tied_with_count=0)

    assert seen[0] == title
    assert title in seen
    blob = observer.report().model_dump_json()
    assert fragment not in blob
    assert tail not in blob
    assert len(observer.report().candidates[0].title) <= DISPLAY_NAME_LIMIT


def _json_keys(value: object):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _json_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _json_keys(child)
