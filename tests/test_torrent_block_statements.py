"""The deny-list writes must match rows as the readers do: without case."""

from unittest.mock import AsyncMock, MagicMock

from sqlalchemy.dialects import postgresql

from miramedia.torrents.repository import TorrentRepository
from tests.fakes import run_async

LOWER = "ab" * 20


def _repository(result: MagicMock) -> tuple[TorrentRepository, MagicMock]:
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)
    db.commit = AsyncMock()
    return TorrentRepository(db), db


def _where(db: MagicMock) -> str:
    compiled = db.execute.await_args.args[0].compile(dialect=postgresql.dialect())
    assert LOWER in compiled.params.values()
    return str(compiled).split("WHERE", 1)[1]


def test_unblock_matches_an_uppercase_row() -> None:
    repository, db = _repository(MagicMock(rowcount=1))
    assert run_async(repository.remove_blocked_hash(LOWER.upper()))
    assert "lower(torrent_block.info_hash)" in _where(db)


def test_block_does_not_duplicate_an_uppercase_row() -> None:
    result = MagicMock()
    result.first.return_value = (LOWER.upper(),)
    repository, db = _repository(result)
    run_async(repository.add_blocked_hash(LOWER))
    assert "lower(torrent_block.info_hash)" in _where(db)
    db.add.assert_not_called()
