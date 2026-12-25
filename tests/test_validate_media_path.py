import os
from pathlib import Path

import pytest
from fastapi import HTTPException

from miramedia.streams.router import (
    _MAX_SUBTITLE_BYTES,
    _subtitle_vtt,
    _validate_media_path,
)


def test_path_inside_allowed_root_ok(tmp_path: Path) -> None:
    (tmp_path / "dir").mkdir()
    file_path = tmp_path / "dir" / "file.mkv"
    file_path.touch()
    _validate_media_path(file_path, [tmp_path])


def test_dotdot_traversal_rejected(tmp_path: Path) -> None:
    (tmp_path / "subdir").mkdir()
    with pytest.raises(HTTPException) as exc_info:
        _validate_media_path(
            tmp_path / "subdir" / ".." / ".." / "outside.txt", [tmp_path]
        )
    assert exc_info.value.status_code == 404


def test_absolute_path_outside_roots_rejected(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside-target"
    outside.touch()
    with pytest.raises(HTTPException) as exc_info:
        _validate_media_path(outside, [tmp_path])
    assert exc_info.value.status_code == 404


def test_symlink_escape_rejected(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside-target"
    outside.touch()
    (tmp_path / "link").symlink_to(outside)
    with pytest.raises(HTTPException) as exc_info:
        _validate_media_path(tmp_path / "link", [tmp_path])
    assert exc_info.value.status_code == 404


def test_empty_allowed_roots_rejected(tmp_path: Path) -> None:
    (tmp_path / "file.mkv").touch()
    with pytest.raises(HTTPException) as exc_info:
        _validate_media_path(tmp_path / "file.mkv", [])
    assert exc_info.value.status_code == 404


def test_symlink_allowed_root_resolves_to_real_location(tmp_path: Path) -> None:
    real_root = tmp_path / "real"
    real_root.mkdir()
    (tmp_path / "root_link").symlink_to(real_root)
    file_path = real_root / "sub" / "file.srt"
    file_path.parent.mkdir(parents=True)
    file_path.touch()
    _validate_media_path(file_path, [tmp_path / "root_link"])


def test_oversized_srt_rejected(tmp_path: Path) -> None:
    srt_path = tmp_path / "big.en.srt"
    srt_path.touch()
    os.truncate(srt_path, _MAX_SUBTITLE_BYTES + 1)
    with pytest.raises(HTTPException) as exc_info:
        _subtitle_vtt(tmp_path / "big.mkv", "en")
    assert exc_info.value.status_code == 413
    assert exc_info.value.detail == "Subtitle file too large"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1251"])
def test_srt_text_keeps_its_characters(tmp_path: Path, encoding: str) -> None:
    line = "Привет, как дела сегодня?"
    (tmp_path / "small.ru.srt").write_text(
        f"1\n00:00:01,000 --> 00:00:02,000\n{line}\n", encoding=encoding
    )
    vtt = _subtitle_vtt(tmp_path / "small.mkv", "ru")
    assert vtt.startswith("WEBVTT")
    assert "00:00:01.000 --> 00:00:02.000" in vtt
    assert line in vtt


def test_picture_subtitle_has_a_clear_answer(tmp_path: Path) -> None:
    (tmp_path / "disc.en.sub").write_bytes(bytes(range(256)) * 8)
    with pytest.raises(HTTPException) as exc_info:
        _subtitle_vtt(tmp_path / "disc.mkv", "en")
    assert exc_info.value.status_code == 422
