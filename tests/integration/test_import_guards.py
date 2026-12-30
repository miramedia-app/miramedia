"""Imports of one title take turns, and small import writes repeat safely."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import func, select

from miramedia.exceptions import ConflictError
from miramedia.file_status import ImportOutcome
from miramedia.imports.models import IgnoredImportPath, ImportBatch
from miramedia.imports.repository import ImportsRepository
from miramedia.media_mutation_lock import import_media_files
from miramedia.movies.models import MovieFile
from miramedia.torrents.models import Torrent
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.schemas import Quality, TorrentStatus
from miramedia.torrents.service import TorrentService
from tests.integration.builders import (
    insert_movie_file,
    seed_import_batch,
    seed_pending_scan_row,
)

pytestmark = pytest.mark.integration


def test_imports_of_one_title_take_turns(
    db, run_async, integration_engine, monkeypatch
) -> None:
    monkeypatch.setattr("miramedia.database.engine", integration_engine)
    title, episode = uuid.uuid4(), uuid.uuid4()

    async def _run() -> None:
        inside, leave = asyncio.Event(), asyncio.Event()

        async def _slow() -> str:
            inside.set()
            await leave.wait()
            return "first"

        async def _fast() -> str:
            return "second"

        first = asyncio.create_task(
            import_media_files(db, [("show", title), ("episode", episode)], _slow)
        )
        await asyncio.wait_for(inside.wait(), 10)
        with pytest.raises(ConflictError):
            await import_media_files(
                db, [("episode", episode)], _fast, wait_seconds=0.2
            )
        other = [("episode", uuid.uuid4())]
        assert await import_media_files(db, other, _fast) == "second"
        leave.set()
        assert await first == "first"
        assert await import_media_files(db, [("episode", episode)], _fast) == "second"

    run_async(_run())


def test_a_reset_keeps_imported_files_and_starts_the_count_again(db, run_async) -> None:
    async def _run() -> None:
        torrent = Torrent(
            id=uuid.uuid4(),
            title="Release",
            hash=uuid.uuid4().hex + "0" * 8,
            usenet=False,
            quality=Quality.fullhd,
            status=TorrentStatus.finished,
        )
        db.add(torrent)
        await db.flush()
        rows = {}
        for status in (ImportOutcome.imported, ImportOutcome.failed_io):
            _, row = await insert_movie_file(db, import_status=status)
            row.torrent_id, row.attempt_count = torrent.id, 4
            rows[status] = row.id
        await db.commit()

        count = await TorrentService(TorrentRepository(db)).reset_import_status(torrent)
        assert count == 1
        db.expire_all()
        done = await db.get_one(MovieFile, rows[ImportOutcome.imported])
        failed = await db.get_one(MovieFile, rows[ImportOutcome.failed_io])
        assert (done.import_status, done.attempt_count) == (ImportOutcome.imported, 4)
        assert (failed.import_status, failed.attempt_count) == (
            ImportOutcome.pending,
            0,
        )

    run_async(_run())


def test_an_ignored_queued_folder_ends_the_batch(db, run_async) -> None:
    async def _run() -> None:
        repo = ImportsRepository(db)
        await seed_import_batch(db, total=1)
        await seed_pending_scan_row(db, directory="/media/one", status="queued")
        for _ in range(2):
            await repo.add_ignored_path("/media/one")
        assert await repo.delete_scan_cache_entry("/media/one")
        count = select(func.count()).select_from(IgnoredImportPath)
        assert await db.scalar(count) == 1
        assert await db.scalar(select(ImportBatch.total)) == 0

    run_async(_run())


def test_only_an_old_download_without_a_title_is_removed(
    db, run_async, integration_engine, monkeypatch
) -> None:
    monkeypatch.setattr("miramedia.database.engine", integration_engine)

    async def _run() -> None:
        old = datetime.now(UTC) - timedelta(hours=2)
        torrents = {
            name: Torrent(
                id=uuid.uuid4(),
                title=name,
                hash=uuid.uuid4().hex + "0" * 8,
                usenet=False,
                quality=Quality.fullhd,
                status=TorrentStatus.finished,
                created_at=created,
            )
            for name, created in (("linked", old), ("old", old), ("new", None))
        }
        torrents["new"].created_at = datetime.now(UTC)
        db.add_all(torrents.values())
        await db.flush()
        _, row = await insert_movie_file(db)
        row.torrent_id = torrents["linked"].id
        await db.commit()

        manager = MagicMock()
        service = TorrentService(TorrentRepository(db), manager)
        assert await service.remove_unlinked_torrents() == 1
        manager.remove_torrent.assert_called_once()
        titles = (await db.scalars(select(Torrent.title))).all()
        assert set(titles) == {"linked", "new"}

    run_async(_run())
