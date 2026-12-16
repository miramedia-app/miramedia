"""Tests for parsing binary size labels from scraper results."""

from __future__ import annotations

import pytest

from miramedia.indexers.sites.base import parse_size_to_bytes


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.5 GB", int(1.5 * 1024**3)),
        ("700MB", 700 * 1024**2),
        ("700 mb", 700 * 1024**2),
        ("512 KB", 512 * 1024),
        ("2 TB", 2 * 1024**4),
        ("1.4 GB12", int(1.4 * 1024**3)),
        ("1.5 GiB", int(1.5 * 1024**3)),
        ("Size: 700 MB", 700 * 1024**2),
        ("1,023.5 MB", int(1023.5 * 1024**2)),
        ("", 0),
        ("n/a", 0),
        ("123", 0),
        ("5 bytes", 0),
    ],
)
def test_parse_size_to_bytes(text: str, expected: int) -> None:
    assert parse_size_to_bytes(text) == expected


def test_malformed_size_does_not_raise() -> None:
    result = parse_size_to_bytes("1.2.3 GB")

    assert isinstance(result, int)


@pytest.mark.parametrize("unit", ["GB", "TB"])
def test_extreme_remote_size_returns_unknown(unit: str) -> None:
    assert parse_size_to_bytes(f"{'9' * 400} {unit}") == 0
