"""Alternative show titles: cleaning, search queries and the relevance filter."""

import pytest

from miramedia.indexers.query_text import (
    _normalized_name_variants,
    alias_search_names,
    clean_alternative_titles,
    normalized_alias_names,
)
from miramedia.indexers.relevance import _is_title_relevant
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.scoring import evaluate_indexer_query_results
from miramedia.indexers.service import _query_variants
from miramedia.shows.schemas import Show

SVU = "Law & Order: Special Victims Unit"


def _show(
    name: str = SVU,
    *,
    custom: list[str] | None = None,
    provider: list[str] | None = None,
) -> Show:
    return Show(
        name=name,
        year=1999,
        library="/tv",
        overview="",
        external_id="tt0203259",
        metadata_provider="native",
        alternative_titles=provider,
        custom_alternative_titles=custom,
    )


def _result(title: str, *, id_matched: bool = False) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url=f"magnet:?xt=urn:btih:{abs(hash(title))}",
        seeders=10,
        flags=[],
        size=2_000_000_000,
        usenet=False,
        age=1,
        indexer="x",
        id_matched=id_matched,
    )


def test_clean_drops_name_duplicates_and_blank_entries() -> None:
    assert clean_alternative_titles(
        SVU,
        [
            "  Law and Order   SVU ",
            "law.and.order.svu",
            "Law and Order Special Victims Unit",
            "",
            "!",
            None,
            "SVU",
        ],
    ) == ["Law and Order SVU", "SVU"]


@pytest.mark.parametrize(
    ("name", "alias"),
    [
        ("Star Trek: Starfleet Academy", "Star Trek"),
        (SVU, "Law & Order"),
        (SVU, "Law and Order Special"),
    ],
)
def test_clean_drops_alias_that_is_only_the_start_of_the_name(
    name: str, alias: str
) -> None:
    assert clean_alternative_titles(name, [alias]) == []
    assert normalized_alias_names(_show(name, custom=[alias], provider=[alias])) == []


def test_user_titles_are_all_searched_and_provider_titles_fill_two_slots() -> None:
    provider = ["Provider One", "Provider Two", "Provider Three"]

    assert alias_search_names(_show(provider=provider)) == [
        "Provider One",
        "Provider Two",
    ]
    assert alias_search_names(_show(custom=["Mine"], provider=provider)) == [
        "Mine",
        "Provider One",
    ]
    assert alias_search_names(_show(custom=["A1", "B2", "C3"], provider=provider)) == [
        "A1",
        "B2",
        "C3",
    ]
    # Every title still counts for the relevance filter.
    assert normalized_alias_names(_show(custom=["Mine"], provider=provider)) == [
        "mine",
        "provider one",
        "provider two",
        "provider three",
    ]


def test_media_without_alternative_titles_has_no_aliases() -> None:
    assert alias_search_names(_show()) == []
    assert normalized_alias_names(object()) == []


def test_query_variants_append_alias_queries_after_existing_ones() -> None:
    assert _query_variants(SVU, " S26", year=1999) == [
        "Law and Order Special Victims Unit S26",
        "Law and Order 1999 S26",
    ]
    assert _query_variants(
        SVU, " S26", year=1999, aliases=["Law & Order: SVU", "Law and Order SVU"]
    ) == [
        "Law and Order Special Victims Unit S26",
        "Law and Order 1999 S26",
        "Law and Order SVU S26",
    ]


def test_title_filter_accepts_alias_like_the_name() -> None:
    variants = _normalized_name_variants(SVU)
    aliases = ["law and order svu"]
    title = "Law.and.Order.SVU.S26.1080p.x265-ELiTE"

    assert not _is_title_relevant(title, variants, 1999)
    assert _is_title_relevant(title, variants, 1999, aliases)
    assert _is_title_relevant("Law and Order SVU", variants, 1999, aliases)
    # The alias must lead the title and be followed by a release marker.
    assert not _is_title_relevant(
        "Law and Order SVU Fan Film S01E01 1080p", variants, 1999, aliases
    )
    assert not _is_title_relevant(
        "Best of Law and Order SVU S26E01 1080p", variants, 1999, aliases
    )
    # Other shows of the franchise stay rejected.
    assert not _is_title_relevant(
        "Law and Order S26E01 1080p WEB h264", variants, 1999, aliases
    )
    assert not _is_title_relevant(
        "Law and Order Organized Crime S05E01 1080p", variants, 1999, aliases
    )


def test_pipeline_keeps_alias_and_id_matched_results_only() -> None:
    alias_named = "Law and Order SVU S26E01 1080p WEB h264-GRP"
    other_show = "Law and Order S26E01 1080p WEB h264-GRP"
    results = [_result(alias_named), _result(other_show)]

    assert evaluate_indexer_query_results(list(results), _show(), is_tv=True) == []

    kept = evaluate_indexer_query_results(
        list(results), _show(custom=["Law and Order SVU"]), is_tv=True
    )
    assert [r.title for r in kept] == [alias_named]

    # A site that looked the release up by IMDb id vouches for it.
    kept = evaluate_indexer_query_results(
        [_result(alias_named, id_matched=True), _result(other_show)],
        _show(),
        is_tv=True,
    )
    assert [r.title for r in kept] == [alias_named]


def test_id_matched_flag_is_not_serialized() -> None:
    result = _result("Some Show S01E01 1080p", id_matched=True)

    assert "id_matched" not in result.model_dump()
