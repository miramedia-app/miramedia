"""The one parser for the names of subtitle files.

A name has the form ``<video name>.<language>[.<flag>][.<number>].<extension>``,
for example ``Movie (2020).pt-BR.sdh.2.srt``. The importer, the providers, and
Bazarr write this form.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from babelfish import Language

SUBTITLE_EXTENSIONS = (".srt", ".vtt", ".ass", ".ssa", ".sub")

_FORCED = frozenset({"forced", "foreign"})
_HEARING_IMPAIRED = frozenset({"sdh", "cc", "hi"})
_FLAGS = _FORCED | _HEARING_IMPAIRED | {"default"}
_LANGUAGE = re.compile(r"([a-z]{2,3})(?:[-_]([a-z]{2}|[a-z]{4}))?", re.IGNORECASE)


@dataclass(frozen=True)
class SubtitleName:
    file_name: str
    video_name: str
    """The part before the language. It is the name of the video file."""
    language: str
    """Code such as ``en``, ``pt-BR``, or ``zh-Hant``."""
    extension: str
    forced: bool = False
    hearing_impaired: bool = False
    number: int = 1


def normalize_language(value: str) -> str | None:
    """Give the short form of a language code (``eng`` is ``en``), or None."""
    match = _LANGUAGE.fullmatch(value.strip())
    if match is None:
        return None
    code, region = match.group(1).lower(), match.group(2)
    language = None
    parsers = (
        (Language.fromalpha2,)
        if len(code) == 2
        else (Language, Language.fromalpha3b, Language.fromalpha3t)
    )
    for parse in parsers:
        try:
            language = parse(code)
            break
        except Exception:  # noqa: S112 - babelfish has a different error for each converter
            continue
    if language is None:
        return None
    try:
        short = language.alpha2
    except Exception:
        short = language.alpha3
    if not region:
        return short
    return f"{short}-{region.upper() if len(region) == 2 else region.title()}"


def parse_subtitle_name(file_name: str) -> SubtitleName | None:
    """Read a subtitle name. Return None for another file or a name without language."""
    *tokens, extension = file_name.split(".")
    extension = f".{extension.lower()}"
    if extension not in SUBTITLE_EXTENSIONS or len(tokens) < 2:
        return None

    number = 1
    if len(tokens) > 2 and re.fullmatch(r"\d{1,2}", tokens[-1]):
        number = int(tokens.pop())
    flags: set[str] = set()
    # "hi" is a flag only after a language. Alone it is the language Hindi.
    while (
        len(tokens) > 2
        and tokens[-1].lower() in _FLAGS
        and (tokens[-2].lower() in _FLAGS or normalize_language(tokens[-2]) is not None)
    ):
        flags.add(tokens.pop().lower())
    # "sdh" is also the code of a language, but in a file name it is the flag.
    flag_only = tokens[-1].lower() in _FLAGS - {"hi"}
    language = None if flag_only else normalize_language(tokens[-1])
    if language is None:
        return None
    return SubtitleName(
        file_name=file_name,
        video_name=".".join(tokens[:-1]),
        language=language,
        extension=extension,
        forced=bool(flags & _FORCED),
        hearing_impaired=bool(flags & _HEARING_IMPAIRED),
        number=number,
    )


def belongs_to(video_name: str, stem: str) -> bool:
    """True when a video name is the stem, or the stem with a quality part.

    The stem of episode 10 is not the start of the name of episode 100.
    """
    name, start = video_name.casefold(), stem.casefold()
    rest = name[len(start) :]
    return name.startswith(start) and not (start[-1:].isdigit() and rest[:1].isdigit())


def _covers(available: str, wanted: str) -> bool:
    """``pt-BR`` covers ``pt``. ``pt`` does not cover ``pt-BR``."""
    return available == wanted or available.startswith(f"{wanted}-")


def missing_languages(
    desired: Iterable[str], available: Iterable[SubtitleName]
) -> list[str]:
    """Give the desired languages without a full subtitle file.

    A forced file has only the foreign parts, so it does not count.
    """
    full = [name.language for name in available if not name.forced]
    return [
        code
        for code in desired
        if not any(_covers(have, normalize_language(code) or code) for have in full)
    ]


def best_subtitle(
    names: Iterable[SubtitleName], video_name: str, language: str
) -> SubtitleName | None:
    """Select the file of one video for playback: full before forced, text before styled."""
    wanted = normalize_language(language)
    if wanted is None:
        return None
    matches = [
        name
        for name in names
        if name.video_name.casefold() == video_name.casefold()
        and _covers(name.language, wanted)
    ]
    return min(
        matches,
        key=lambda name: (
            name.language != wanted,
            name.forced,
            name.hearing_impaired,
            SUBTITLE_EXTENSIONS.index(name.extension),
            name.number,
            name.file_name,
        ),
        default=None,
    )
