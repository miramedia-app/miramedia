"""Tests for ``parse_seeders``."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders

_MAX_INT4 = 2_147_483_647


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("  ", None),
        ("oops", None),
        (True, None),
        (-1, None),
        ("-5", None),
        (0, 0),
        ("0", 0),
        (42, 42),
        ("1,234", 1234),
        (2_147_483_648, _MAX_INT4),
    ],
)
def test_parse_seeders(raw: object, expected: int | None) -> None:
    assert parse_seeders(raw) == expected


def test_schema_rejects_negative_seeders() -> None:
    with pytest.raises(ValidationError):
        IndexerQueryResult(
            title="Example",
            download_url="magnet:?xt=urn:btih:aabbccddeeff00112233445566778899aabbccdd",
            seeders=-1,
            flags=[],
            size=1,
            usenet=False,
            age=0,
            indexer="test",
        )
