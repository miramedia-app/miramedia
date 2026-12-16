"""Title / year / episode relevance filters for indexer results."""

import re
from collections.abc import Sequence

from miramedia.indexers.query_text import sanitize_search_query
from miramedia.indexers.schemas import IndexerQueryResult

_RELEASE_MARKERS = re.compile(
    r"^(?:"
    r"\d{4}"
    r"|s\d{1,3}(?:e\d{1,4})?"
    r"|e\d{1,4}"
    r"|\d{3,4}p"
    r"|x26[45]|h26[45]|hevc|av1"
    r"|web|webrip|webdl"
    r"|bluray|brrip|bdrip|hdtv|hdrip|dvdrip"
    r"|repack|proper|extended|remastered|complete|uncut|multi"
    r"|part\d+"
    r")$"
)


def _names_release(candidate_title: str, candidate_name: str) -> bool:
    """``candidate_title`` is the name alone, or the name then a release marker."""
    if candidate_title == candidate_name:
        return True
    if not candidate_title.startswith(candidate_name + " "):
        return False
    next_token = candidate_title[len(candidate_name) + 1 :].split(" ", 1)[0]
    return bool(_RELEASE_MARKERS.match(next_token))


def _is_title_relevant(
    title: str,
    norm_variants: list[str],
    media_year: int | None = None,
    norm_aliases: Sequence[str] = (),
) -> bool:
    """Reject torrent titles whose leading segment doesn't equal the media name.

    A loose substring check accepted things like ``Masha and the Bear`` when
    asked for ``The Bear``, because every word from the query appeared
    somewhere in the title. Stricter rule: after stripping any leading
    [group] prefix and normalising separators, the title must START with the
    media name, immediately followed by a release marker (year, SxxEyy,
    resolution, codec, source, …) or the end of the string.

    The media name's pre-colon main title is accepted too, but only when the
    release also states the media's premiere year. Without that
    disambiguation, franchise titles such as ``Star Trek: Starfleet Academy``
    would accept releases from the original ``Star Trek`` series.

    ``norm_aliases`` are alternative titles of the media (``Law and Order
    SVU``). Each is a complete title in its own right, so it is matched like
    the media name itself and needs no year.

    Uses the same normalisation as the query sanitizer so a torrent fetched
    with ``Greys Anatomy`` is not rejected against the raw name ``Grey's
    Anatomy``.
    """
    norm_title = sanitize_search_query(title).lower()
    title_with_parenthesized_years = re.sub(r"\((\d{4})\)", r" \1 ", title)
    norm_title_with_years = sanitize_search_query(
        title_with_parenthesized_years
    ).lower()
    title_years = _extract_years(title)

    for index, norm_name in enumerate(norm_variants):
        if index == 0:
            candidate_title = norm_title
            candidate_name = norm_name
        else:
            if media_year is None or title_years != {media_year}:
                continue
            candidate_title = norm_title_with_years
            candidate_name = f"{norm_name} {media_year}"

        if _names_release(candidate_title, candidate_name):
            return True

    return any(_names_release(norm_title, alias) for alias in norm_aliases)


def is_search_query_relevant(result: IndexerQueryResult, query: str) -> bool:
    """Return whether a result contains every term and TV marker in a query.

    Custom queries may intentionally use an alternate title (for example,
    ``Lioness`` releases are often named ``Special Ops Lioness``), so they
    cannot use the stricter media-name prefix check above. Match ordinary
    words anywhere as whole normalized tokens and compare Sxx/Eyy markers
    against the result's parsed season/episode fields.
    """
    query_tokens = sanitize_search_query(query).lower().split()
    if not query_tokens:
        return False

    title_tokens = set(sanitize_search_query(result.title).lower().split())
    for token in query_tokens:
        season_episode = re.fullmatch(r"s0*(\d+)(?:e0*(\d+))?", token)
        if season_episode:
            season = int(season_episode.group(1))
            episode = season_episode.group(2)
            if season not in result.season:
                return False
            if episode is not None and int(episode) not in result.episode:
                return False
            continue

        alternate_episode = re.fullmatch(r"0*(\d+)x0*(\d+)", token)
        if alternate_episode:
            if int(alternate_episode.group(1)) not in result.season:
                return False
            if int(alternate_episode.group(2)) not in result.episode:
                return False
            continue

        episode_only = re.fullmatch(r"e0*(\d+)", token)
        if episode_only:
            if int(episode_only.group(1)) not in result.episode:
                return False
            continue

        if token not in title_tokens:
            return False

    return True


_YEAR_TOKEN = re.compile(r"\b(19\d{2}|20\d{2})\b")


def _extract_years(title: str) -> set[int]:
    """All 4-digit 19xx/20xx tokens in a release title."""
    return {int(m) for m in _YEAR_TOKEN.findall(title)}


_TV_MARKER = re.compile(
    r"(?:\bs\d{1,3}(?:e\d{1,4})*\b"  # S05E12, S01E01E02, bare season pack S05
    r"|\bs\d{1,3}[ ._-]?-[ ._-]?s\d{1,3}\b"  # S01-S03 season range
    r"|\b\d{1,2}x\d{2,3}\b"  # 5x12
    r"|\bseason[ ._-]?\d{1,3}\b"  # Season 5
    r"|\bcomplete[ ._-]?series\b)",
    re.IGNORECASE,
)


def _looks_like_episode(title: str) -> bool:
    """True when a release title carries TV season/episode markers.

    Used to keep an episode/season pack (``Supergirl S05E12 ...``) from being
    grabbed for a movie of the same name.
    """
    return bool(_TV_MARKER.search(title))


def _is_year_relevant(title: str, media_year: int | None) -> bool:
    """Reject a release whose title carries a year that excludes ``media_year``.

    Tolerant by design: a title with no year is kept (many legit releases omit
    it), and a title that mentions several years (e.g. ``Blade Runner 2049
    (2017)``) is kept as long as ``media_year`` is among them. Only a title that
    states one or more years, none of which is the media's year, is rejected —
    that is the ``Supergirl 2026`` vs ``Supergirl 1984`` case.
    """
    if not media_year:
        return True
    years = _extract_years(title)
    if not years:
        return True
    return media_year in years
