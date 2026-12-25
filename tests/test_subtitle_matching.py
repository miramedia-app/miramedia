"""Tests for subtitle file names, the desired languages, and the matching rules."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from miramedia.subtitles.file_names import (
    best_subtitle,
    missing_languages,
    parse_subtitle_name,
)
from miramedia.subtitles.service import SubtitleService
from miramedia.torrents.parsing import parse_subtitle_filename


@pytest.mark.parametrize(
    ("file_name", "expected"),
    [
        ("Movie.en.srt", ("Movie", "en", False, False, 1)),
        ("Movie.eng.srt", ("Movie", "en", False, False, 1)),
        ("Movie.fre.srt", ("Movie", "fr", False, False, 1)),
        ("Movie.en.sdh.srt", ("Movie", "en", False, True, 1)),
        ("Movie.en.hi.srt", ("Movie", "en", False, True, 1)),
        ("Movie.hi.srt", ("Movie", "hi", False, False, 1)),
        ("Movie.en.forced.srt", ("Movie", "en", True, False, 1)),
        ("Movie.en.sdh.2.ass", ("Movie", "en", False, True, 2)),
        ("Movie.pt-BR.srt", ("Movie", "pt-BR", False, False, 1)),
        ("Movie.zh-hant.srt", ("Movie", "zh-Hant", False, False, 1)),
        ("Dr. No (1962).EN.SRT", ("Dr. No (1962)", "en", False, False, 1)),
    ],
)
def test_file_name_parts(file_name: str, expected: tuple) -> None:
    name = parse_subtitle_name(file_name)
    assert name is not None
    assert (
        name.video_name,
        name.language,
        name.forced,
        name.hearing_impaired,
        name.number,
    ) == expected


@pytest.mark.parametrize(
    "file_name",
    ["Movie.srt", "Movie.HDR.srt", "Movie.sdh.srt", "Movie.2.srt", "Movie.en.txt", ""],
)
def test_file_name_without_a_language(file_name: str) -> None:
    assert parse_subtitle_name(file_name) is None


def _names(*file_names: str) -> list:
    return [parse_subtitle_name(name) for name in file_names]


@pytest.mark.parametrize(
    ("on_disk", "missing"),
    [
        (["M.eng.srt"], ["pt-BR"]),
        (["M.en.sdh.srt", "M.pt-BR.srt"], []),
        # A forced file has only the foreign parts of the dialogue.
        (["M.en.forced.srt"], ["en", "pt-BR"]),
        (["M.en.srt", "M.pt.srt"], ["pt-BR"]),
    ],
)
def test_missing_languages(on_disk: list[str], missing: list[str]) -> None:
    assert missing_languages(["en", "pt-BR"], _names(*on_disk)) == missing


def test_region_file_covers_the_plain_language() -> None:
    assert missing_languages(["pt"], _names("M.pt-BR.srt")) == []


def test_playback_prefers_the_full_plain_file_of_the_same_video() -> None:
    names = _names(
        "M - 720P.en.srt",
        "M - 1080P.en.forced.srt",
        "M - 1080P.en.sdh.srt",
        "M - 1080P.en.ass",
        "M - 1080P.en.2.srt",
    )
    best = best_subtitle(names, "M - 1080P", "en")
    assert best is not None
    assert best.file_name == "M - 1080P.en.2.srt"
    assert best_subtitle(names, "M - 1080P", "de") is None


def test_importer_writes_the_names_that_the_parser_reads() -> None:
    for source, target in (
        ("Show.S01E01.pt-BR.forced.srt", ".pt-BR.forced.srt"),
        ("Show.S01E01.eng.SDH.srt", ".en.sdh.srt"),
        ("2_en.srt", ".en.srt"),
    ):
        info = parse_subtitle_filename(source)
        assert info is not None
        assert info.suffix(1) == target
        assert parse_subtitle_name(f"Library name{info.suffix(2)}") is not None


def _movie(languages: list[str] | None) -> SimpleNamespace:
    return SimpleNamespace(
        id="00000000-0000-0000-0000-000000000001",
        name="Movie",
        year=2020,
        imdb_id=None,
        subtitle_languages=languages,
    )


def _status(tmp_path: Path, languages: list[str] | None) -> Any:
    movie_service = MagicMock()
    movie_service.get_movie_by_id = AsyncMock(return_value=_movie(languages))
    movie_service.get_movie_root_path.return_value = tmp_path
    service = SubtitleService(movie_service=movie_service)
    config = SimpleNamespace(subtitles=SimpleNamespace(desired_languages=["en"]))
    with (
        patch.object(service, "_get_config", return_value=config),
        patch(
            "miramedia.subtitles.service.movie_file_stem_candidates",
            return_value=["Movie (2020)"],
        ),
    ):
        return asyncio.run(service.get_movie_subtitle_status(MagicMock()))


def test_the_languages_of_a_title_replace_the_global_list(tmp_path: Path) -> None:
    (tmp_path / "Movie (2020) - 1080P.en.srt").write_text("1")
    (tmp_path / "Other.de.srt").write_text("1")

    assert _status(tmp_path, None).missing_languages == []
    assert _status(tmp_path, []).missing_languages == []
    own = _status(tmp_path, ["de", "en"])
    assert own.desired_languages == ["de", "en"]
    assert own.available_languages == ["en"]
    assert own.missing_languages == ["de"]


def test_missing_directory_has_no_files(tmp_path: Path) -> None:
    assert SubtitleService._scan_subtitle_names(tmp_path / "nope") == []
