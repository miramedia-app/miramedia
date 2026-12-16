"""Directory-name sanitizing used to find a client-sanitized torrent folder."""

import pytest

from miramedia.torrents.paths import _sanitized_dir_name


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Movie: The Sequel (2024) [1080p]", "Movie The Sequel (2024) [1080p]"),
        ("What If...?", "What If"),
        ('a/b\\c*d?e"f<g>h|i', "abcdefghi"),
        ("tab\there\nnewline", "tabherenewline"),
        ("  leading and trailing. . ", "leading and trailing"),
        ("..", ".."),
        ("Some.Show.S01.1080p.WEB-DL", "Some.Show.S01.1080p.WEB-DL"),
        ("", ""),
    ],
)
def test_sanitized_dir_name(title: str, expected: str) -> None:
    assert _sanitized_dir_name(title) == expected


def test_sanitized_dir_name_keeps_at_most_255_utf8_bytes() -> None:
    name = _sanitized_dir_name("日本語" * 100)
    assert len(name.encode()) <= 255
    assert name == "日本語" * 28 + "日"
