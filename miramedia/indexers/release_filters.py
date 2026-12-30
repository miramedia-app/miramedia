"""Bounded, local word filters. These expressions are never provider queries."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from miramedia.indexers.query_text import sanitize_search_query

if TYPE_CHECKING:
    from collections.abc import Sequence

    from miramedia.indexers.schemas import IndexerQueryResult

SeedFilter = Literal["any", "known", "unknown"]
MatchFields = Literal["title", "files", "all"]


class FilterSyntaxError(ValueError):
    def __init__(self, position: int, reason: str) -> None:
        super().__init__(f"Local filter, character {position + 1}. {reason}")


def _words(value: str) -> tuple[str, ...]:
    # Keep bracketed release markers and parenthesized years. Reuse the same
    # accent, apostrophe and punctuation folding as ordinary title matching.
    text = value.translate(str.maketrans("[]{}()_", "       "))
    return tuple(sanitize_search_query(text).casefold().split())


@dataclass(frozen=True, slots=True)
class _Phrase:
    words: tuple[str, ...]
    prefix: bool

    def occurs(self, tokens: tuple[str, ...]) -> bool:
        for start in range(len(tokens) - len(self.words) + 1):
            last = start + len(self.words) - 1
            if self.words[:-1] != tokens[start:last]:
                continue
            if self.prefix and tokens[last].startswith(self.words[-1]):
                return True
            if tokens[last] == self.words[-1]:
                return True
        return False


@dataclass(frozen=True, slots=True)
class _Term:
    exclude: bool
    alternatives: tuple[_Phrase, ...]


def _phrase(text: str, start: int) -> tuple[_Phrase, int]:
    if start >= len(text) or text[start] in "-|" or text[start].isspace():
        raise FilterSyntaxError(start, "Enter a word or a quoted phrase.")
    if text[start] == '"':
        close = text.find('"', start + 1)
        if close < 0:
            raise FilterSyntaxError(start, "Close the quoted phrase.")
        value = text[start + 1 : close]
        if "*" in value:
            raise FilterSyntaxError(
                start + 1 + value.index("*"), "Put * after the phrase."
            )
        end = close + 1
    else:
        end = start
        while end < len(text) and not text[end].isspace() and text[end] not in '|*"':
            end += 1
        value = text[start:end]
    prefix = text[end : end + 1] == "*"
    if prefix:
        end += 1
    if end < len(text) and text[end] != "|" and not text[end].isspace():
        raise FilterSyntaxError(end, "Separate terms with a space.")
    words = _words(value)
    if not words:
        raise FilterSyntaxError(start, "Enter a word before the operator.")
    return _Phrase(words, prefix), end


def _parse(text: str) -> tuple[_Term, ...]:
    if len(text) > 256:
        raise FilterSyntaxError(256, "Use at most 256 characters.")
    terms: list[_Term] = []
    cursor = 0
    while cursor < len(text):
        if text[cursor].isspace():
            cursor += 1
            continue
        if len(terms) >= 24:
            raise FilterSyntaxError(cursor, "Use at most 24 terms.")
        exclude = text[cursor] == "-"
        if exclude:
            cursor += 1
        alternatives: list[_Phrase] = []
        while True:
            if len(alternatives) >= 4:
                raise FilterSyntaxError(
                    cursor, "Use at most four alternatives per term."
                )
            phrase, cursor = _phrase(text, cursor)
            alternatives.append(phrase)
            if cursor >= len(text) or text[cursor] != "|":
                break
            cursor += 1
        terms.append(_Term(exclude, tuple(alternatives)))
    return tuple(terms)


@dataclass(frozen=True, slots=True)
class ReleaseFilter:
    expression: str = ""
    source: str = ""
    max_age: int | None = None
    min_bytes: int | None = None
    max_bytes: int | None = None
    seeds: SeedFilter = "any"
    fields: MatchFields = "title"
    quality: list[str] | None = None
    codec: list[str] | None = None
    _terms: tuple[_Term, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_terms", _parse(self.expression))
        if (
            self.min_bytes is not None
            and self.max_bytes is not None
            and self.min_bytes > self.max_bytes
        ):
            raise FilterSyntaxError(0, "Minimum bytes must not exceed maximum bytes.")

    @property
    def needs_files(self) -> bool:
        return self.fields != "title" and bool(self._terms)

    def accepts(
        self,
        *,
        title: str,
        source: str | None = None,
        age: int | None = None,
        size: int = 0,
        seeders: int | None = None,
        names: Sequence[str] = (),
    ) -> bool:
        if self.source and self.source.casefold().strip() != (source or "").casefold():
            return False
        if self.max_age is not None and (age is None or age > self.max_age):
            return False
        if self.min_bytes is not None and size < self.min_bytes:
            return False
        if self.max_bytes is not None and size > self.max_bytes:
            return False
        if self.seeds != "any" and (seeders is None) != (self.seeds == "unknown"):
            return False
        if not self._terms:
            return True
        values = [] if self.fields == "files" else [_words(title[:512])]
        if self.fields != "title":
            values.extend(_words(name[:128]) for name in names[:20])
        if not values:
            return False
        return all(
            term.exclude
            != any(
                option.occurs(value) for option in term.alternatives for value in values
            )
            for term in self._terms
        )

    def includes(self, result: IndexerQueryResult, names: Sequence[str] = ()) -> bool:
        return self.accepts(
            title=result.title,
            source=result.indexer,
            age=result.age,
            size=result.size,
            seeders=result.seeders,
            names=names,
        )


def filter_results_by_options(
    results: list[IndexerQueryResult],
    quality_names: list[str] | None,
    codec_names: list[str] | None,
) -> list[IndexerQueryResult]:
    """Keep results whose title matches selected quality/codec option keywords."""
    if not quality_names and not codec_names:
        return results

    import re

    from miramedia.config import MiraMediaConfig

    cfg = MiraMediaConfig().indexers

    def keywords_for(options: list, selected: list[str] | None) -> list[str]:
        sel = set(selected or [])
        kws: list[str] = []
        for opt in options:
            if opt.name in sel:
                kws.extend(opt.keywords)
        return kws

    quality_kws = keywords_for(cfg.quality_options, quality_names)
    codec_kws = keywords_for(cfg.codec_options, codec_names)

    def matches(title: str, kws: list[str]) -> bool:
        if not kws:
            return True
        title_lower = title.lower()
        return any(
            re.search(r"\b" + re.escape(k.lower()) + r"\b", title_lower) for k in kws
        )

    return [
        result
        for result in results
        if matches(result.title, quality_kws) and matches(result.title, codec_kws)
    ]


def matches(expression: str, title: str) -> bool:
    return ReleaseFilter(expression=expression).accepts(title=title)
