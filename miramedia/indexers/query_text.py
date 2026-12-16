"""Search-query text helpers: name variants and query sanitizing."""

import re
import unicodedata
from collections.abc import Iterable

# These prefixes are both franchise namespaces and standalone series titles.
# Treating them as aliases for every colon-suffixed spinoff can select episodes
# from the base series even when the requested spinoff is unreleased.
_UNSAFE_MAIN_TITLE_FALLBACKS = {"star trek"}

# Provider alias lists can be long; only this many are kept per media.
MAX_ALTERNATIVE_TITLES = 20
# Each alias query fans out to every indexer. The user's own titles are always
# queried; provider titles only fill the slots those leave free.
_MAX_PROVIDER_ALIAS_QUERIES = 2


def search_name_variants(media_name: str) -> list[str]:
    """The full media name plus its pre-colon main title, when they differ.

    Metadata providers often title media with a subtitle after a colon
    (``The Agency: Central Intelligence``) while release groups use only the
    main title (``The.Agency.2024.S01E01``). Callers must qualify that shortened
    fallback with the media year so franchise prefixes cannot match a
    different series.
    """
    variants = [media_name]
    main, sep, _ = media_name.partition(":")
    main = main.strip()
    if sep and main and main.casefold() not in _UNSAFE_MAIN_TITLE_FALLBACKS:
        variants.append(main)
    return variants


def _normalized_name_variants(media_name: str) -> list[str]:
    """Normalized, lowercased search-name variants; empty entries dropped."""
    out = []
    for variant in search_name_variants(media_name):
        norm = sanitize_search_query(variant).lower()
        if norm:
            out.append(norm)
    return out


def is_truncated_title(media_name: str, title: str) -> bool:
    """True when ``title`` is only the leading words of ``media_name``.

    Such a title is the same hazard as the pre-colon fallback above: ``Star
    Trek`` as an alias of ``Star Trek: Starfleet Academy`` would accept every
    release of the base series.
    """
    norm_name = sanitize_search_query(media_name).lower()
    norm_title = sanitize_search_query(title).lower()
    return bool(norm_title) and norm_name.startswith(norm_title + " ")


def clean_alternative_titles(media_name: str, titles: Iterable[object]) -> list[str]:
    """Usable alternative titles for ``media_name``, in the given order.

    Compared in query-normalised form. Drops entries that are empty or a
    single character, repeat the media name or an earlier entry, or are only
    the leading words of the media name (see :func:`is_truncated_title`).
    """
    seen = {sanitize_search_query(media_name).lower()}
    cleaned: list[str] = []
    for title in titles:
        if not isinstance(title, str):
            continue
        text = " ".join(title.split())
        norm = sanitize_search_query(text).lower()
        if len(norm) < 2 or norm in seen or is_truncated_title(media_name, text):
            continue
        seen.add(norm)
        cleaned.append(text)
        if len(cleaned) == MAX_ALTERNATIVE_TITLES:
            break
    return cleaned


def _media_alternative_titles(media: object) -> tuple[list[str], list[str]]:
    """``(user titles, provider titles)`` of a media object, cleaned."""
    name = getattr(media, "name", "")
    custom = clean_alternative_titles(
        name, getattr(media, "custom_alternative_titles", None) or []
    )
    provider = clean_alternative_titles(
        name, [*custom, *(getattr(media, "alternative_titles", None) or [])]
    )[len(custom) :]
    return custom, provider


def alias_search_names(media: object) -> list[str]:
    """Alternative titles that get their own indexer query."""
    custom, provider = _media_alternative_titles(media)
    return [*custom, *provider[: max(0, _MAX_PROVIDER_ALIAS_QUERIES - len(custom))]]


def normalized_alias_names(media: object) -> list[str]:
    """Every alternative title, normalised like ``_normalized_name_variants``."""
    custom, provider = _media_alternative_titles(media)
    return [sanitize_search_query(title).lower() for title in (*custom, *provider)]


def sanitize_search_query(title: str) -> str:
    """
    Sanitize a title for use as an indexer search query.

    Scene/P2P release names elide diacritics, apostrophes, and most
    punctuation (``Grey's Anatomy`` → ``Greys.Anatomy``, ``Pokémon`` →
    ``Pokemon``), so any of those in the query causes trackers to return
    far fewer (or zero) results. We:

    * Strip bracketed/curly content and ``(YYYY)`` year suffixes.
    * Drop diacritics (``é`` → ``e``) via NFKD normalisation.
    * Drop contraction/possessive marks entirely (``Grey's`` → ``Greys``).
    * Expand ``&`` to ``and``.
    * Replace remaining punctuation with spaces and collapse whitespace.

    :param title: The original title.
    :return: A sanitized version of the title suitable for tracker search.
    """

    # Remove content within brackets
    sanitized = re.sub(r"\[.*?\]", "", title)

    # Remove content within curly brackets
    sanitized = re.sub(r"\{.*?\}", "", sanitized)

    # Remove year within parentheses
    sanitized = re.sub(r"\(\d{4}\)", "", sanitized)

    # Fold diacritics: "Pokémon" -> "Pokemon", "Pásha" -> "Pasha".
    # NFKD splits accented letters into base + combining mark; we then
    # drop the combining marks. Non-decomposable scripts (CJK, Cyrillic)
    # are left untouched.
    sanitized = "".join(
        c
        for c in unicodedata.normalize("NFKD", sanitized)
        if not unicodedata.combining(c)
    )

    # Drop contractions/possessives entirely so "Grey's" -> "Greys"
    sanitized = re.sub(r"[‘’'`]", "", sanitized)  # noqa: RUF001 — intentional curly-quote chars

    # Replace ampersand with " and " (matches common release naming)
    sanitized = sanitized.replace("&", " and ")

    # Replace remaining punctuation/separators with a space (unicode-aware:
    # keeps letters from non-Latin scripts intact)
    sanitized = re.sub(r"[^\w\s]+", " ", sanitized, flags=re.UNICODE)

    # Collapse multiple whitespace characters and trim the result
    return re.sub(r"\s+", " ", sanitized).strip()
