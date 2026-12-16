"""The legacy indexer utility path keeps its search behavior."""

from miramedia.indexers import utils


def test_legacy_query_sanitizer_keeps_normalizing_names() -> None:
    assert utils.sanitize_search_query("Pokémon & Grey's (2024)") == "Pokemon and Greys"
