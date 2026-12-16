"""Default junk-rejection ships as a Title Rule + Rule Set (not a bespoke gate).

The default ``title_scoring_rules`` entry "Reject cam/workprint" (-10000),
applied via the default ``scoring_rule_sets`` "Reject low-quality sources"
(ALL_TV + ALL_MOVIES), pushes pre-retail releases below the ``score > 0`` floor
in evaluate_indexer_query_results. These tests drive the real pipeline.
"""

import pytest

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.utils import (
    _is_title_relevant,
    _normalized_name_variants,
    evaluate_indexer_query_results,
)
from miramedia.movies.schemas import Movie


def _movie() -> Movie:
    return Movie(
        name="Some Movie",
        year=2024,
        library="/movies",
        overview="",
        external_id="tt1",
        metadata_provider="native",
    )


def _result(
    title: str,
    *,
    seeders: int | None = 10,
    flags: list[str] | None = None,
    size: int = 2_000_000_000,
    usenet: bool = False,
    age: int = 1,
    indexer: str | None = "x",
    id_matched: bool = False,
    download_url: str = "magnet:?xt=urn:btih:0",
) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url=download_url,
        seeders=seeders,
        flags=[] if flags is None else flags,
        size=size,
        usenet=usenet,
        age=age,
        indexer=indexer,
        id_matched=id_matched,
    )


def _indexer_config(monkeypatch, **overrides):
    """Score against an explicit IndexerConfig, not the live config.toml."""
    from miramedia.config import MiraMediaConfig
    from miramedia.indexers.config import IndexerConfig

    config = MiraMediaConfig()
    config.indexers = IndexerConfig(**overrides)
    monkeypatch.setattr("miramedia.indexers.scoring.MiraMediaConfig", lambda: config)
    return config.indexers


JUNK = [
    "Some Movie 2024 1080p WORKPRiNT WEB-DL x264-DK",
    "Some Movie 2024 1080p HDCAM x264-GRP",
    "Some Movie 2024 1080p CamRip x264",
    "Some Movie 2024 1080p HQCAM x264",
    "Some Movie 2024 1080p TELESYNC x264",
    "Some Movie 2024 1080p TELECINE x264",
    "Some Movie 2024 1080p SCREENER x264",
    "Some Movie 2024 1080p DVDSCR x264",
    "Some Movie 2024 1080p PDVD x264",
]
LEGIT = [
    "Some Movie 2024 1080p BluRay x264-GRP",
    "Some Movie 2024 1080p WEB-DL x265-GRP",
    # Bare CAM is NOT a default keyword: the 2018 film *Cam* survives.
    "Cam 2018 1080p WEB-DL x264-GRP",
]


@pytest.mark.parametrize("junk", JUNK)
def test_default_rule_drops_junk(junk) -> None:
    kept = evaluate_indexer_query_results(
        [_result(junk), _result(LEGIT[0])], _movie(), is_tv=False
    )
    titles = [r.title for r in kept]
    assert junk not in titles
    assert LEGIT[0] in titles


@pytest.mark.parametrize("legit", LEGIT)
def test_default_rule_keeps_legit(legit) -> None:
    # "Cam 2018 …" is a different movie name; match it against its own title.
    media = _movie()
    if legit.startswith("Cam "):
        media = Movie(
            name="Cam",
            year=2018,
            library="/movies",
            overview="",
            external_id="tt2",
            metadata_provider="native",
        )
    kept = evaluate_indexer_query_results([_result(legit)], media, is_tv=False)
    assert [r.title for r in kept] == [legit]


def _movie_named(name: str, year: int) -> Movie:
    return Movie(
        name=name,
        year=year,
        library="/movies",
        overview="",
        external_id="tt-year",
        metadata_provider="native",
    )


def test_year_gate_drops_wrong_year_remake() -> None:
    # The bug: "Supergirl" (2026) was added but "Supergirl 1984" got picked.
    media = _movie_named("Supergirl", 2026)
    wrong = _result("Supergirl 1984 1080p BluRay x264-GRP")
    right = _result("Supergirl 2026 1080p WEB-DL x265-GRP")
    kept = evaluate_indexer_query_results([wrong, right], media, is_tv=False)
    titles = [r.title for r in kept]
    assert "Supergirl 1984 1080p BluRay x264-GRP" not in titles
    assert "Supergirl 2026 1080p WEB-DL x265-GRP" in titles


def test_year_gate_keeps_year_in_title() -> None:
    # A year that is part of the title must not false-reject (release year present).
    media = _movie_named("Blade Runner 2049", 2017)
    r = _result("Blade Runner 2049 2017 1080p BluRay x264-GRP")
    kept = evaluate_indexer_query_results([r], media, is_tv=False)
    assert [x.title for x in kept] == [r.title]


def test_year_gate_keeps_release_without_year() -> None:
    # No year in the title -> tolerant, keep it.
    media = _movie_named("Some Movie", 2024)
    r = _result("Some Movie 1080p WEB-DL x265-GRP")
    kept = evaluate_indexer_query_results([r], media, is_tv=False)
    assert [x.title for x in kept] == [r.title]


def test_movie_drops_tv_episode_release() -> None:
    # The bug: movie "Supergirl" grabbed the TV episode "Supergirl S05E12 ...".
    media = _movie_named("Supergirl", 2026)
    episode = _result(
        "Supergirl.S05E12.Back.from.the.Future.-.Part.Two.1080p.AMZN.WEB-DL.DDP5.1.H.264-TRB"
    )
    movie = _result("Supergirl 2026 1080p WEB-DL x265-GRP")
    kept = evaluate_indexer_query_results([episode, movie], media, is_tv=False)
    titles = [r.title for r in kept]
    assert episode.title not in titles
    assert movie.title in titles


@pytest.mark.parametrize(
    "tv_title",
    [
        "Supergirl S05E12 1080p WEB-DL x264-GRP",
        "Supergirl 5x12 1080p WEB-DL x264-GRP",
        "Supergirl Season 5 1080p WEB-DL x264-GRP",
        "Supergirl S01-S06 Complete Series 1080p WEB-DL",
        "Supergirl.S05.COMPLETE.720p.AMZN.WEBRip.x264-GalaxyTV",
        "Supergirl S05 1080p WEB-DL x264-GRP",
    ],
)
def test_movie_drops_various_tv_markers(tv_title) -> None:
    media = _movie_named("Supergirl", 2026)
    kept = evaluate_indexer_query_results([_result(tv_title)], media, is_tv=False)
    assert kept == []


def test_year_gate_not_applied_to_tv() -> None:
    # TV release titles can carry per-episode air years; gate is movies-only.
    from miramedia.shows.schemas import Show

    show = Show(
        name="Supergirl",
        year=2015,
        library="/tv",
        overview="",
        external_id="tt-show",
        metadata_provider="native",
    )
    r = _result("Supergirl 2021 S06E01 1080p WEB-DL x265-GRP")
    kept = evaluate_indexer_query_results([r], show, is_tv=True)
    assert [x.title for x in kept] == [r.title]


def test_custom_tv_query_keeps_markerless_named_special() -> None:
    show = _show_named("Doctor Who", 2005)
    result = _result("Doctor Who Christmas Special 2025 1080p WEB-DL x264-GRP")

    kept = evaluate_indexer_query_results(
        [result],
        show,
        is_tv=True,
        query_override="Doctor Who Christmas Special",
    )

    assert [item.title for item in kept] == [result.title]


def _show_named(name: str, year: int):
    from miramedia.shows.schemas import Show

    return Show(
        name=name,
        year=year,
        library="/tv",
        overview="",
        external_id="tt-sub",
        metadata_provider="native",
    )


def test_subtitled_name_matches_main_title_release() -> None:
    # The bug: metadata name "The Agency: Central Intelligence" filtered out
    # every release because groups name them "The.Agency.2024.S01E01...".
    show = _show_named("The Agency: Central Intelligence", 2024)
    r = _result("The.Agency.2024.S01E01.1080p.WEB-DL.x265-GRP")
    kept = evaluate_indexer_query_results([r], show, is_tv=True)
    assert [x.title for x in kept] == [r.title]


def test_subtitled_name_still_matches_full_title_release() -> None:
    show = _show_named("The Agency: Central Intelligence", 2024)
    r = _result("The Agency Central Intelligence S01E01 1080p WEB-DL x265-GRP")
    kept = evaluate_indexer_query_results([r], show, is_tv=True)
    assert [x.title for x in kept] == [r.title]


def test_subtitled_name_rejects_different_show_sharing_main_title() -> None:
    # Main-title fallback must not accept a different show: after "star trek"
    # the next token is a word, not a release marker.
    show = _show_named("Star Trek: Discovery", 2017)
    r = _result("Star.Trek.Strange.New.Worlds.S01E01.1080p.WEB-DL.x265-GRP")
    kept = evaluate_indexer_query_results([r], show, is_tv=True)
    assert kept == []


@pytest.mark.parametrize(
    "title",
    [
        "Star.Trek.S02E01.1080p.WEB-DL.x265-GRP",
        "Star.Trek.1966.S02E01.1080p.BluRay.x265-GRP",
        "Star.Trek.2026.S02E01.1080p.BluRay.x265-GRP",
        "Star.Trek.S02E01.REPACK.2026.1080p.BluRay.x265-GRP",
        "Star.Trek.1966.S02E01.REPACK.2026.1080p.BluRay.x265-GRP",
        "Star.Trek.S01-S03.Complete.Series.1080p.BluRay.x265-GRP",
    ],
)
def test_subtitled_franchise_rejects_bare_main_title_release(title: str) -> None:
    show = _show_named("Star Trek: Starfleet Academy", 2026)

    kept = evaluate_indexer_query_results([_result(title)], show, is_tv=True)

    assert kept == []


def test_subtitled_franchise_keeps_full_title_release_without_year() -> None:
    show = _show_named("Star Trek: Starfleet Academy", 2026)
    result = _result("Star.Trek.Starfleet.Academy.S02E01.1080p.WEB-DL.x265-GRP")

    kept = evaluate_indexer_query_results([result], show, is_tv=True)

    assert [item.title for item in kept] == [result.title]


def test_subtitled_name_fallback_accepts_parenthesized_year() -> None:
    show = _show_named("The Agency: Central Intelligence", 2024)
    result = _result("The.Agency.(2024).S01E01.1080p.WEB-DL.x265-GRP")

    kept = evaluate_indexer_query_results([result], show, is_tv=True)

    assert [item.title for item in kept] == [result.title]


def test_subtitled_name_fallback_rejects_release_without_year() -> None:
    show = _show_named("The Agency: Central Intelligence", 2024)
    result = _result("The.Agency.S01E01.1080p.WEB-DL.x265-GRP")

    kept = evaluate_indexer_query_results([result], show, is_tv=True)

    assert kept == []


def test_subtitled_name_fallback_rejects_year_after_release_marker() -> None:
    show = _show_named("The Agency: Central Intelligence", 2024)
    result = _result("The.Agency.S01E01.REPACK.2024.1080p.WEB-DL.x265-GRP")

    kept = evaluate_indexer_query_results([result], show, is_tv=True)

    assert kept == []


def test_zero_score_excluded() -> None:
    # Neutralize quality/codec bonuses so the final score stays at 0.
    r = _result("Some Movie 2024 1080p BluRay x264-GRP")
    kept = evaluate_indexer_query_results(
        [r], _movie(), is_tv=False, quality_allowed=[], codec_allowed=[]
    )
    assert kept == []


def test_positive_score_survives() -> None:
    r = _result("Some Movie 2024 1080p BluRay x264-GRP")
    kept = evaluate_indexer_query_results([r], _movie(), is_tv=False)
    assert [x.title for x in kept] == [r.title]
    assert kept[0].score > 0


def test_negative_score_dropped() -> None:
    junk = _result("Some Movie 2024 1080p HDCAM x264-GRP")
    kept = evaluate_indexer_query_results([junk], _movie(), is_tv=False)
    assert kept == []


def test_unknown_seeders_are_dropped_when_minimum_is_configured(monkeypatch) -> None:
    from miramedia.config import MiraMediaConfig

    config = MiraMediaConfig()
    config.indexers.minimum_seeders = 1
    config.indexers.maximum_seeders = 0
    monkeypatch.setattr("miramedia.indexers.scoring.MiraMediaConfig", lambda: config)
    result = _result("Some Movie 2024 1080p WEB-DL x264-GRP")
    result.seeders = None

    kept = evaluate_indexer_query_results([result], _movie(), is_tv=False)

    assert kept == []


def test_unknown_seeders_are_kept_when_only_maximum_is_configured(
    monkeypatch,
) -> None:
    from miramedia.config import MiraMediaConfig

    config = MiraMediaConfig()
    config.indexers.minimum_seeders = 0
    config.indexers.maximum_seeders = 100
    monkeypatch.setattr("miramedia.indexers.scoring.MiraMediaConfig", lambda: config)
    result = _result("Some Movie 2024 1080p WEB-DL x264-GRP")
    result.seeders = None

    kept = evaluate_indexer_query_results([result], _movie(), is_tv=False)

    assert [item.title for item in kept] == [result.title]


def test_search_name_variants() -> None:
    from miramedia.indexers.utils import search_name_variants

    assert search_name_variants("The Agency: Central Intelligence") == [
        "The Agency: Central Intelligence",
        "The Agency",
    ]
    assert search_name_variants("Star Trek: Starfleet Academy") == [
        "Star Trek: Starfleet Academy"
    ]
    assert search_name_variants("Supergirl") == ["Supergirl"]


@pytest.mark.parametrize(
    ("title", "media_name", "media_year", "expected"),
    [
        ("The Bear 2022 1080p WEB-DL x264-GRP", "The Bear", 2022, True),
        ("[GRP] The Bear 2022 1080p WEB-DL x264-GRP", "The Bear", 2022, True),
        (
            "The.Agency.2024.S01E01.1080p.WEB-DL.x265-GRP",
            "The Agency: Central Intelligence",
            2024,
            True,
        ),
        ("Masha and the Bear S01E01 1080p WEB-DL", "The Bear", 2022, False),
        (
            "Star.Trek.Strange.New.Worlds.S01E01.1080p.WEB-DL",
            "Star Trek: Discovery",
            2017,
            False,
        ),
    ],
)
def test_title_relevance_hoisted_path(title, media_name, media_year, expected) -> None:
    norm_variants = _normalized_name_variants(media_name)
    assert _is_title_relevant(title, norm_variants, media_year) is expected


def test_title_relevance_empty_variants_rejects() -> None:
    assert _normalized_name_variants("[only punctuation]") == []
    assert _is_title_relevant("Some Movie 2024 1080p WEB-DL", []) is False


def test_preview_reports_rule_missing_from_every_ruleset(monkeypatch) -> None:
    """A Title Rule no ruleset references never fires on a real search, so the
    preview must not credit it either."""
    from miramedia.config import MiraMediaConfig
    from miramedia.indexers.config import ScoringRuleSet, TitleScoringRule
    from miramedia.indexers.utils import preview_score

    config = MiraMediaConfig()
    monkeypatch.setattr(
        config.indexers,
        "title_scoring_rules",
        [
            TitleScoringRule(name="linked", keywords=["exe"], score_modifier=-10000),
            TitleScoringRule(name="orphan", keywords=["exe"], score_modifier=-10000),
        ],
    )
    monkeypatch.setattr(
        config.indexers,
        "scoring_rule_sets",
        [
            ScoringRuleSet(
                name="default", libraries=["ALL_MOVIES"], rule_names=["linked"]
            )
        ],
    )
    monkeypatch.setattr("miramedia.indexers.scoring.MiraMediaConfig", lambda: config)

    result = preview_score("Some Movie 2024 1080p WEB-DL x265-GRP exe")
    entries = {e["rule"]: e for e in result["breakdown"]}

    assert entries["title:linked"]["matched"] is True
    assert entries["title:linked"]["delta"] == -10000
    assert entries["title:orphan"]["matched"] is False
    assert entries["title:orphan"]["delta"] == 0
    assert entries["title:orphan"]["reason"] == "not in any ruleset"


def _with_shipped_defaults(monkeypatch):
    """Point the scorer at the shipped IndexerConfig defaults, ignoring whatever
    the local config.toml overrides."""
    from miramedia.config import MiraMediaConfig
    from miramedia.indexers.config import IndexerConfig

    config = MiraMediaConfig()
    defaults = IndexerConfig()
    monkeypatch.setattr(
        config.indexers, "title_scoring_rules", defaults.title_scoring_rules
    )
    monkeypatch.setattr(
        config.indexers, "scoring_rule_sets", defaults.scoring_rule_sets
    )
    monkeypatch.setattr("miramedia.indexers.scoring.MiraMediaConfig", lambda: config)


EXECUTABLE_PAYLOAD = [
    "Some Movie 2024 1080p WEB-DL x265-GRP exe",
    "Some Movie 2024 1080p WEB-DL x265-GRP.msi",
    "Some Movie 2024 1080p WEB-DL x265-GRP [apk]",
]


@pytest.mark.parametrize("dropper", EXECUTABLE_PAYLOAD)
def test_default_rule_drops_executable_payload_titles(dropper, monkeypatch) -> None:
    _with_shipped_defaults(monkeypatch)
    kept = evaluate_indexer_query_results(
        [_result(dropper), _result(LEGIT[0])], _movie(), is_tv=False
    )
    titles = [r.title for r in kept]
    assert dropper not in titles
    assert LEGIT[0] in titles


@pytest.mark.parametrize(
    "legit",
    [
        # Tokens deliberately outside the rule: site tags and real titles.
        "Some Movie 2024 1080p BluRay x264-GRP [rarbg.com]",
        "Some Movie 2024 1080p BluRay x264-SCR-GRP",
    ],
)
def test_default_executable_rule_keeps_legit_titles(legit, monkeypatch) -> None:
    _with_shipped_defaults(monkeypatch)
    kept = evaluate_indexer_query_results([_result(legit)], _movie(), is_tv=False)
    assert [r.title for r in kept] == [legit]


def test_default_executable_rule_tracks_the_release_name_screen() -> None:
    """The Title Rule and is_malware_release_title screen the same tokens —
    keep them in sync so a title cannot pass one gate and fail the other."""
    from miramedia.indexers.config import _REJECT_EXECUTABLE_RULE, IndexerConfig
    from miramedia.torrents.parsing import EXECUTABLE_TITLE_TOKENS

    rule = next(
        r
        for r in IndexerConfig().title_scoring_rules
        if r.name == _REJECT_EXECUTABLE_RULE
    )
    assert tuple(rule.keywords) == EXECUTABLE_TITLE_TOKENS


def test_contract_first_gate_leaves_score_and_last_gate_drops_zero(monkeypatch) -> None:
    """Minimum seeders runs before rules. A zero score is the last drop."""
    _indexer_config(monkeypatch, minimum_seeders=5)
    early = _result("Some Movie 2024 1080p HDCAM x264-GRP", seeders=1)
    before_early = early.model_copy(deep=True)

    kept = evaluate_indexer_query_results([early], _movie(), is_tv=False)

    assert kept == []
    assert early.score == before_early.score == 0

    _indexer_config(monkeypatch, scoring_rule_sets=[])
    late = _result("Some Movie 2024 1080p BluRay x264-GRP")
    before_late = late.model_copy(deep=True)
    kept = evaluate_indexer_query_results(
        [late], _movie(), is_tv=False, quality_allowed=[], codec_allowed=[]
    )

    assert kept == []
    assert late.score == before_late.score == 0


def test_contract_usenet_bypasses_seeder_gates_and_size_gate_mutates_nothing(
    monkeypatch,
) -> None:
    _indexer_config(
        monkeypatch,
        minimum_seeders=5,
        maximum_seeders=100,
        min_size_mb=10,
        max_size_mb=5000,
        scoring_rule_sets=[],
    )
    low = _result("Some Movie 2024 1080p BluRay x264-GRP", seeders=1)
    usenet_low = _result(
        "Some Movie 2024 1080p BluRay x264-GRP", seeders=1, usenet=True
    )
    usenet_high = _result(
        "Some Movie 2024 1080p BluRay x264-GRP", seeders=500, usenet=True, age=4
    )
    high = _result("Some Movie 2024 1080p BluRay x264-GRP", seeders=500)
    tiny = _result("Some Movie 2024 1080p BluRay x264-GRP", size=1000)
    huge = _result("Some Movie 2024 1080p BluRay x264-GRP", size=9_000_000_000)
    ok = _result("Some Movie 2024 1080p BluRay x264-GRP", seeders=10)
    rows = [low, usenet_low, usenet_high, high, tiny, huge, ok]
    before = [row.model_copy(deep=True) for row in rows]

    kept = evaluate_indexer_query_results(rows, _movie(), is_tv=False)

    assert kept == [usenet_high, usenet_low, ok]
    assert [row.score for row in kept] == [500, 500, 500]
    assert [row.score for row in before] == [0, 0, 0, 0, 0, 0, 0]
    assert [low.score, high.score, tiny.score, huge.score] == [0, 0, 0, 0]


def test_contract_id_match_and_alias_relevance(monkeypatch) -> None:
    _indexer_config(monkeypatch)
    unrelated = _result("Totally Unrelated 1080p BluRay x264-GRP")
    matched = _result("Totally Unrelated 1080p BluRay x264-GRP", id_matched=True)
    before = [row.model_copy(deep=True) for row in (unrelated, matched)]

    kept = evaluate_indexer_query_results([unrelated, matched], _movie(), is_tv=False)

    assert kept == [matched]
    assert unrelated.score == before[0].score == 0
    assert matched.score == 500

    show = _show_named("Alpha Series", 2015)
    show.alternative_titles = ["Beta Alias"]
    alias = _result("Beta Alias S01E01 1080p WEB-DL x264-GRP")
    other = _result("Gamma Other S01E01 1080p WEB-DL x264-GRP")
    kept = evaluate_indexer_query_results([alias, other], show, is_tv=True)

    assert kept == [alias]
    assert alias.score == 500
    assert other.score == 0


def test_contract_custom_tv_query_special_and_episode_marker(monkeypatch) -> None:
    _indexer_config(monkeypatch)
    show = _show_named("Doctor Who", 2005)
    markerless = _result("Doctor Who Christmas Concert 2025 1080p WEB-DL x264-GRP")
    before = markerless.model_copy(deep=True)

    kept = evaluate_indexer_query_results(
        [markerless],
        show,
        is_tv=True,
        query_override="Doctor Who Christmas",
    )

    assert kept == []
    assert markerless.score == before.score == 0

    episode = _result("Doctor Who S01E01 1080p WEB-DL x264-GRP")
    kept = evaluate_indexer_query_results(
        [episode], show, is_tv=True, query_override="Doctor Who"
    )
    assert kept == [episode]
    assert episode.score == 500

    special = _result("Doctor Who Christmas Special 2025 1080p WEB-DL x264-GRP")
    kept = evaluate_indexer_query_results(
        [special],
        show,
        is_tv=True,
        query_override="Doctor Who Christmas Special",
    )
    assert kept == [special]
    assert special.score == 500


def test_contract_movie_year_gate_does_not_mutate_score(monkeypatch) -> None:
    _indexer_config(monkeypatch)
    media = _movie_named("Supergirl", 2026)
    wrong = _result("Supergirl 1984 1080p BluRay x264-GRP")
    right = _result("Supergirl 2026 1080p WEB-DL x265-GRP")
    before = [row.model_copy(deep=True) for row in (wrong, right)]

    kept = evaluate_indexer_query_results([wrong, right], media, is_tv=False)

    assert kept == [right]
    assert wrong.score == before[0].score == 0
    assert right.score == 600


def test_contract_later_ruleset_recovers_negative_score(monkeypatch) -> None:
    """passed=False from the first ruleset must not drop the row."""
    from miramedia.indexers.config import (
        IndexerFlagScoringRule,
        ScoringRuleSet,
        TitleScoringRule,
    )

    _indexer_config(
        monkeypatch,
        title_scoring_rules=[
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
        indexer_flag_scoring_rules=[
            IndexerFlagScoringRule(name="free", flags=["freeleech"], score_modifier=15),
        ],
        scoring_rule_sets=[
            ScoringRuleSet(
                name="first", libraries=["ALL_MOVIES"], rule_names=["pen", "off"]
            ),
            ScoringRuleSet(
                name="second", libraries=["/movies"], rule_names=["boost", "free"]
            ),
            ScoringRuleSet(name="tv-only", libraries=["ALL_TV"], rule_names=["pen"]),
        ],
    )
    movie_row = _result(
        "Some Movie 2024 zzpen zzboost 1080p BluRay x264-GRP",
        flags=["freeleech"],
    )
    before = movie_row.model_copy(deep=True)

    kept = evaluate_indexer_query_results([movie_row], _movie(), is_tv=False)

    # -10000 + 11000 + 15 + 300 + 200. Disabled and unreferenced rules add nothing.
    assert kept == [movie_row]
    assert before.score == 0
    assert movie_row.score == 1515

    show = _show_named("Some Movie", 2024)
    tv_row = _result(
        "Some Movie 2024 zzpen zzboost S01E01 1080p BluRay x264-GRP",
        flags=["freeleech"],
    )
    tv_kept = evaluate_indexer_query_results([tv_row], show, is_tv=True)

    assert tv_kept == []
    assert tv_row.score == -9500


def test_contract_codec_rejection_keeps_quality_mutation(monkeypatch) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    row = _result("Some Movie 2024 1080p BluRay x264-GRP")
    before = row.model_copy(deep=True)

    kept = evaluate_indexer_query_results(
        [row], _movie(), is_tv=False, codec_allowed=["AV1"]
    )

    assert kept == []
    assert before.score == 0
    assert row.score == 300


def test_contract_comparator_orders_quality_score_usenet_and_seeders(
    monkeypatch,
) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    low_quality = _result("Some Movie 2024 720p WEB-DL x264-GRP", seeders=100)
    high_score = _result("Some Movie 2024 1080p WEB-DL x265-GRP", seeders=1)
    mid_score = _result("Some Movie 2024 1080p WEB-DL x264-GRP", seeders=1)
    kept = evaluate_indexer_query_results(
        [low_quality, mid_score, high_score], _movie(), is_tv=False
    )

    assert kept == [high_score, mid_score, low_quality]
    assert [row.score for row in kept] == [600, 500, 400]

    torrent_lo = _result("Some Movie 2024 1080p BluRay x264-GRP", seeders=3)
    usenet_new = _result(
        "Some Movie 2024 1080p BluRay x264-GRP", usenet=True, age=2, seeders=0
    )
    torrent_hi = _result("Some Movie 2024 1080p BluRay x264-GRP", seeders=30)
    usenet_old = _result(
        "Some Movie 2024 1080p BluRay x264-GRP", usenet=True, age=40, seeders=0
    )
    rows = [torrent_lo, usenet_new, torrent_hi, usenet_old]
    before = [row.model_copy(deep=True) for row in rows]
    kept = evaluate_indexer_query_results(rows, _movie(), is_tv=False)

    assert kept == [usenet_old, usenet_new, torrent_hi, torrent_lo]
    assert [row.score for row in kept] == [500, 500, 500, 500]
    assert [row.score for row in before] == [0, 0, 0, 0]


def test_contract_duplicate_occurrence_is_scored_on_every_visit(monkeypatch) -> None:
    _indexer_config(monkeypatch, scoring_rule_sets=[])
    one = _result("Some Movie 2024 1080p BluRay x264-GRP")
    before = one.model_copy(deep=True)

    kept = evaluate_indexer_query_results([one, one], _movie(), is_tv=False)

    assert kept == [one, one]
    assert before.score == 0
    assert one.score == 1000
