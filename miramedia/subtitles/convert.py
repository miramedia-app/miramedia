"""Convert a subtitle file to WebVTT, the only format that a browser reads."""

from __future__ import annotations

import re

import pysubs2

# A MicroDVD file (.sub) counts frames. Most of them do not name their rate.
_DEFAULT_FPS = 23.976
_SRT_TIME = re.compile(r"(\d{2}:\d{2}:\d{2}),(\d{3})")
_STYLE_OVERRIDE = re.compile(r"\{\\[^}]*\}")


class SubtitleConversionError(ValueError):
    pass


def decode_subtitle(raw: bytes, language: str) -> str:
    """Decode the text. The language helps to find an old encoding."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    from babelfish import Language
    from subliminal.subtitle import Subtitle

    subtitle = Subtitle(Language.fromietf(language))
    subtitle.set_content(raw, fix=False)
    return subtitle.text or raw.decode("utf-8", errors="replace")


def to_vtt(raw: bytes, extension: str, language: str) -> str:
    text = decode_subtitle(raw, language)
    if extension == ".vtt":
        return text
    if extension == ".srt":
        return "WEBVTT\n\n" + _SRT_TIME.sub(r"\1.\2", _STYLE_OVERRIDE.sub("", text))
    format_ = None if extension == ".sub" else "ass"
    try:
        try:
            subtitles = pysubs2.SSAFile.from_string(text, format_)
        except pysubs2.exceptions.UnknownFPSError:
            subtitles = pysubs2.SSAFile.from_string(text, format_, fps=_DEFAULT_FPS)
    except Exception as exc:
        msg = "This subtitle file has no readable text"
        raise SubtitleConversionError(msg) from exc
    return subtitles.to_string("vtt")
