"""DB-free tests for batched torrent deny-list lookups."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

from miramedia.exceptions import NoVideoFilesError
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.parsing import usenet_release_key
from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository

_HASH_A = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
_HASH_B = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
_HASH_C = "cccccccccccccccccccccccccccccccccccccccc"


def _magnet(info_hash: str) -> str:
    return f"magnet:?xt=urn:btih:{info_hash}"


def _result(download_url: str, *, title: str = "release") -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url=download_url,
        seeders=10,
        flags=[],
        size=1_000_000,
        usenet=False,
        age=1,
        indexer="test",
    )


def test_get_blocked_hashes_returns_only_listed() -> None:
    torrent_repo = FakeTorrentRepository()
    torrent_repo.blocked_hashes = {_HASH_A, _HASH_C}

    blocked = asyncio.run(torrent_repo.get_blocked_hashes([_HASH_A, _HASH_B, _HASH_C]))

    assert blocked == {_HASH_A, _HASH_C}


def test_get_blocked_hashes_is_case_insensitive() -> None:
    torrent_repo = FakeTorrentRepository()
    torrent_repo.blocked_hashes = {_HASH_A}

    assert asyncio.run(torrent_repo.get_blocked_hashes([_HASH_A.upper()])) == {_HASH_A}
    assert asyncio.run(torrent_repo.is_hash_blocked(_HASH_A.upper())) is True


def test_get_blocked_hashes_empty_input_skips_lookup() -> None:
    torrent_repo = FakeTorrentRepository()
    torrent_repo.blocked_hashes = {_HASH_A}

    assert asyncio.run(torrent_repo.get_blocked_hashes([])) == set()
    assert asyncio.run(torrent_repo.get_blocked_hashes(["", "   "])) == set()
    assert getattr(torrent_repo, "get_blocked_hashes_calls", 0) == 0


def test_filter_deny_listed_calls_repository_once() -> None:
    torrent_repo = FakeTorrentRepository()
    torrent_repo.blocked_hashes = {_HASH_B}
    svc = TorrentService(torrent_repository=torrent_repo)  # type: ignore[arg-type]
    results = [
        _result(_magnet(_HASH_A), title="clean-a"),
        _result(_magnet(_HASH_B), title="blocked"),
        _result(_magnet(_HASH_C), title="clean-c"),
    ]

    filtered = asyncio.run(svc.filter_deny_listed(results))

    assert [r.title for r in filtered] == ["clean-a", "clean-c"]
    assert torrent_repo.get_blocked_hashes_calls == 1


def _usenet(title: str, size: int, url: str) -> IndexerQueryResult:
    return _result(url, title=title).model_copy(update={"usenet": True, "size": size})


def test_a_blocked_usenet_release_is_found_at_each_indexer() -> None:
    torrent_repo = FakeTorrentRepository()
    torrent_repo.blocked_hashes = {usenet_release_key("Bad.Movie.2024-GRP", 500)}
    svc = TorrentService(torrent_repository=torrent_repo)  # type: ignore[arg-type]
    results = [
        _usenet("Bad.Movie.2024-GRP", 500, "https://one.example/1.nzb"),
        _usenet("bad movie 2024 GRP", 500, "https://two.example/9.nzb"),
        _usenet("Bad.Movie.2024-GRP", 501, "https://one.example/2.nzb"),
    ]

    filtered = asyncio.run(svc.filter_deny_listed(results))

    assert [r.size for r in filtered] == [501]


@pytest.mark.parametrize(
    ("title", "message"),
    [("Bad.Movie.2024", "deny-list"), ("Movie.2024.1080p.exe", "executable")],
)
def test_usenet_download_gets_the_name_and_block_checks(
    title: str, message: str
) -> None:
    torrent_repo = FakeTorrentRepository()
    torrent_repo.blocked_hashes = {usenet_release_key("Bad.Movie.2024", 500)}
    manager = MagicMock()
    svc = TorrentService(
        torrent_repository=torrent_repo,  # type: ignore[arg-type]
        download_manager=manager,
    )

    with pytest.raises(NoVideoFilesError, match=message):
        asyncio.run(svc.download(_usenet(title, 500, "https://one.example/1.nzb")))

    manager.download.assert_not_called()
