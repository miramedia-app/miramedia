"""Deprecated import path — re-exports only. New code imports from
``miramedia.indexers.scoring``, ``.relevance`` or ``.query_text``."""

from miramedia.indexers.query_text import (
    _normalized_name_variants,
    sanitize_search_query,
    search_name_variants,
)
from miramedia.indexers.relevance import (
    _is_title_relevant,
    _is_year_relevant,
    _looks_like_episode,
    is_search_query_relevant,
)
from miramedia.indexers.scoring import (
    evaluate_indexer_query_result,
    evaluate_indexer_query_results,
    preview_score,
)

__all__ = [
    "_is_title_relevant",
    "_is_year_relevant",
    "_looks_like_episode",
    "_normalized_name_variants",
    "evaluate_indexer_query_result",
    "evaluate_indexer_query_results",
    "is_search_query_relevant",
    "preview_score",
    "sanitize_search_query",
    "search_name_variants",
]
