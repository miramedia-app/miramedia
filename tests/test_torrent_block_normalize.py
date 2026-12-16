import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from miramedia.torrents.repository import TorrentRepository


@pytest.mark.parametrize(
    ("value", "expected"),
    [("ABCDEF", "abcdef"), ("  AbC \n", "abc"), ("abc", "abc")],
)
def test_normalize_lowercases_and_strips(value: str, expected: str) -> None:
    assert TorrentRepository._normalize_hash(value) == expected


def test_empty_hash_is_never_blocked_and_skips_db() -> None:
    db = MagicMock()
    db.execute = AsyncMock()
    repo = TorrentRepository(db)

    assert asyncio.run(repo.is_hash_blocked("")) is False
    db.execute.assert_not_awaited()


def test_get_blocked_hashes_with_only_blank_input_skips_db() -> None:
    db = MagicMock()
    db.execute = AsyncMock()
    repo = TorrentRepository(db)

    assert asyncio.run(repo.get_blocked_hashes(["", "   "])) == set()
    db.execute.assert_not_awaited()


def test_add_blocked_hash_ignores_empty() -> None:
    db = MagicMock()
    db.execute = AsyncMock()
    db.commit = AsyncMock()
    repo = TorrentRepository(db)

    asyncio.run(repo.add_blocked_hash(""))

    db.execute.assert_not_awaited()
    db.commit.assert_not_awaited()
    db.add.assert_not_called()
