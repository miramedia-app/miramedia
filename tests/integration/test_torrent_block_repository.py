"""PostgreSQL tests for the torrent deny-list repository."""

import pytest

from miramedia.torrents.models import TorrentBlock
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.schemas import Quality, Torrent, TorrentStatus

pytestmark = pytest.mark.integration

LOWER = "ab" * 20
UPPER = LOWER.upper()


def test_add_stores_normalized_hash(db, run_async) -> None:
    async def _run() -> None:
        repo = TorrentRepository(db)
        await repo.add_blocked_hash(f"  {UPPER} ", title="T", reason="user_blocked")
        rows = await repo.list_blocked_hashes()
        assert len(rows) == 1
        assert (rows[0].info_hash, rows[0].title, rows[0].reason) == (
            LOWER,
            "T",
            "user_blocked",
        )
        assert rows[0].blocked_at is not None

    run_async(_run())


def test_add_is_idempotent(db, run_async) -> None:
    async def _run() -> None:
        repo = TorrentRepository(db)
        await repo.add_blocked_hash(LOWER, title="First", reason="user_blocked")
        await repo.add_blocked_hash(LOWER, title="Second")
        await repo.add_blocked_hash(UPPER, title="Third")
        rows = await repo.list_blocked_hashes()
        assert len(rows) == 1
        assert rows[0].title == "First"
        assert rows[0].reason == "user_blocked"

    run_async(_run())


def test_is_hash_blocked_is_case_insensitive_on_query(db, run_async) -> None:
    async def _run() -> None:
        repo = TorrentRepository(db)
        await repo.add_blocked_hash(LOWER)
        assert await repo.is_hash_blocked(UPPER)
        assert await repo.is_hash_blocked(f" {LOWER} ")
        assert not await repo.is_hash_blocked("cd" * 20)

    run_async(_run())


def test_readers_match_legacy_uppercase_row(db, run_async) -> None:
    async def _run() -> None:
        db.add(TorrentBlock(info_hash=UPPER, reason="legacy"))
        await db.commit()
        repo = TorrentRepository(db)
        assert await repo.is_hash_blocked(LOWER)
        assert await repo.get_blocked_hashes([LOWER, "cd" * 20]) == {LOWER}

    run_async(_run())


def test_get_blocked_hashes_returns_normalized_subset(db, run_async) -> None:
    async def _run() -> None:
        repo = TorrentRepository(db)
        await repo.add_blocked_hash(LOWER)
        await repo.add_blocked_hash("cd" * 20)
        assert await repo.get_blocked_hashes([UPPER, "CD" * 20, "ef" * 20, ""]) == {
            LOWER,
            "cd" * 20,
        }

    run_async(_run())


def test_remove_blocked_hash(db, run_async) -> None:
    async def _run() -> None:
        repo = TorrentRepository(db)
        await repo.add_blocked_hash(LOWER)
        assert await repo.remove_blocked_hash(UPPER)
        assert not await repo.is_hash_blocked(LOWER)
        assert not await repo.remove_blocked_hash(LOWER)

    run_async(_run())


def test_legacy_uppercase_row_can_be_unblocked_and_is_not_duplicated(
    db, run_async
) -> None:
    async def _run() -> None:
        db.add(TorrentBlock(info_hash=UPPER, reason="legacy"))
        await db.commit()
        repo = TorrentRepository(db)
        await repo.add_blocked_hash(LOWER)
        assert len(await repo.list_blocked_hashes()) == 1
        assert await repo.remove_blocked_hash(LOWER)
        assert not await repo.is_hash_blocked(LOWER)

    run_async(_run())


def test_status_save_keeps_the_release_key(db, run_async) -> None:
    async def _run() -> None:
        repo = TorrentRepository(db)
        saved = await repo.save_torrent(
            Torrent(
                status=TorrentStatus.downloading,
                title="Usenet",
                quality=Quality.hd,
                hash="SABnzbd_nzo_key",
                usenet=True,
                release_key=LOWER,
            )
        )
        assert saved.deny_key == LOWER
        again = await repo.save_torrent(
            saved.model_copy(update={"status": TorrentStatus.finished})
        )
        assert (again.status, again.deny_key) == (TorrentStatus.finished, LOWER)

    run_async(_run())
