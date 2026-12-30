"""The local release filter has a small grammar and no provider side effects."""

import pytest

from miramedia.indexers.release_filters import FilterSyntaxError, ReleaseFilter, matches


def test_terms_are_bounded_words() -> None:
    assert matches("Sintel 720p|1080p -cam", "Sintel.2010.1080p")
    assert not matches("Sintel -cam", "Sintel.2010.CAM")
    assert matches("Movie 4", "Movie.4")
    assert not matches("Movie 4", "Movie.40")
    assert matches('"大きな うさぎ" 108*', "大きな.うさぎ_1080p")
    assert not matches('"big bunny"', "Big.Buck.Bunny")
    assert matches("pokemon 2010", "Pokémon (2010) [1080p]")
    assert not matches("-cam|ts", "Sintel.2010.TS")


@pytest.mark.parametrize(
    "query",
    [
        "a" * 257,
        "a " * 25,
        "a|b|c|d|e",
        "a||b",
        "a|",
        "|a",
        '"bad',
        "foo*bar",
        "*",
        "-",
    ],
)
def test_invalid_filter_has_a_location(query: str) -> None:
    with pytest.raises(FilterSyntaxError, match=r"character [0-9]+"):
        matches(query, "Sintel")


def test_field_filters_use_real_known_counts_and_file_evidence() -> None:
    filters = ReleaseFilter(
        expression="bunny -cam",
        source="example",
        max_age=3,
        min_bytes=3,
        max_bytes=10,
        seeds="known",
        fields="files",
    )
    args = {
        "title": "Bunny",
        "source": "Example",
        "age": 1,
        "size": 5,
        "seeders": 0,
        "names": ["bunny.mkv"],
    }
    assert filters.accepts(**args)
    for changes in [
        {"seeders": None},
        {"size": 11},
        {"size": 2},
        {"age": None},
        {"age": 4},
        {"source": "other"},
        {"names": []},
        {"names": ["Bunny.cam.mkv"]},
    ]:
        assert not filters.accepts(**(args | changes))
    assert ReleaseFilter(expression="bunny", fields="title").accepts(
        **(args | {"names": []})
    )
    assert ReleaseFilter(seeds="unknown").accepts(**(args | {"seeders": None}))
