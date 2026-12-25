"""Opt-in: a lost file and a finally failed import make room for a new release."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from miramedia import database
from miramedia.config import MiraMediaConfig
from miramedia.file_status import STUCK_IMPORT_ATTEMPTS, ImportOutcome
from miramedia.movies.models import MovieFile
from miramedia.movies.repository import MovieRepository
from miramedia.movies.schemas import MovieId
from miramedia.movies.service import MovieService
from miramedia.notifications.models import Notification
from miramedia.shows.models import EpisodeFile, Season
from miramedia.shows.repository import ShowRepository
from miramedia.shows.schemas import ShowId
from miramedia.shows.service import ShowService
from miramedia.torrents.models import Torrent, TorrentBlock
from miramedia.torrents.schemas import Quality, TorrentStatus
from miramedia.torrents.service import TorrentService
from tests.integration.builders import insert_movie_file, insert_show_episode_file

pytestmark = pytest.mark.integration


@pytest.fixture
def config(tmp_path: Path, monkeypatch, integration_engine, session_factory):
    config = MiraMediaConfig()
    monkeypatch.setattr(database, "engine", integration_engine)
    monkeypatch.setattr(database, "SessionLocalBackground", session_factory)
    monkeypatch.setattr(config.misc, "show_directory", tmp_path)
    monkeypatch.setattr(config.misc, "movie_directory", tmp_path)
    monkeypatch.setattr(config.misc, "show_libraries", [])
    monkeypatch.setattr(config.misc, "movie_libraries", [])
    monkeypatch.setattr(config.misc, "continuous_download", True)
    monkeypatch.setattr(config.misc, "replace_lost_files", True)
    return config


@pytest.mark.parametrize(
    ("enabled", "folder", "status", "searches"),
    [
        (True, True, ImportOutcome.imported, 1),
        (False, True, ImportOutcome.imported, 0),
        (True, False, ImportOutcome.imported, 0),
        (True, True, ImportOutcome.ambiguous, 0),
    ],
    ids=["lost", "off", "disk_not_mounted", "needs_a_person"],
)
def test_a_lost_episode_is_searched_again(
    db, run_async, config, monkeypatch, enabled, folder, status, searches
) -> None:
    from miramedia.media_service import _auto_download_for_show_impl

    async def _run() -> None:
        monkeypatch.setattr(config.misc, "replace_lost_files", enabled)
        search = AsyncMock(return_value=[])
        monkeypatch.setattr(
            ShowService, "get_all_available_torrents_for_a_season", search
        )
        _show, file = await insert_show_episode_file(db)
        file.import_status = status
        await db.commit()
        show_id = await db.scalar(select(Season.show_id))
        show = await ShowRepository(db).get_show_by_id(ShowId(show_id))
        await db.commit()
        if folder:
            ShowService.__new__(ShowService).get_root_show_directory(show).mkdir(
                parents=True
            )
        await _auto_download_for_show_impl(show, 1)
        db.expire_all()
        assert bool(search.await_count) is bool(searches)
        rows = await db.scalar(select(func.count()).select_from(EpisodeFile))
        assert rows == 1 - searches

    run_async(_run())


@pytest.mark.parametrize("enabled", [True, False])
def test_a_lost_movie_file_goes_away(
    db, run_async, config, monkeypatch, enabled
) -> None:
    from miramedia.media_service import _auto_download_for_movie_impl

    async def _run() -> None:
        monkeypatch.setattr(config.misc, "replace_lost_files", enabled)
        monkeypatch.setattr(
            MovieService,
            "get_all_available_torrents_for_movie",
            AsyncMock(return_value=[]),
        )
        row, _file = await insert_movie_file(db)
        movie = await MovieRepository(db).get_movie_by_id(MovieId(row.id))
        await db.commit()
        MovieService.__new__(MovieService).get_movie_root_path(movie=movie).mkdir(
            parents=True
        )
        await _auto_download_for_movie_impl(movie, 1)
        rows = await db.scalar(select(func.count()).select_from(MovieFile))
        assert rows == (0 if enabled else 1)

    run_async(_run())


@pytest.mark.parametrize(
    ("enabled", "attempts", "skipped", "stays"),
    [
        (True, STUCK_IMPORT_ATTEMPTS, False, False),
        (True, STUCK_IMPORT_ATTEMPTS - 1, False, True),
        (True, STUCK_IMPORT_ATTEMPTS, True, True),
        (False, STUCK_IMPORT_ATTEMPTS, False, True),
    ],
    ids=["gave_up", "tries_again", "skipped_title", "off"],
)
def test_a_finally_failed_download_is_blocked_and_removed(
    db, run_async, config, monkeypatch, enabled, attempts, skipped, stays
) -> None:
    from miramedia.background_services import bg_movie_service

    async def _run() -> None:
        monkeypatch.setattr(config.misc, "replace_lost_files", enabled)
        remove = AsyncMock(return_value=True)
        monkeypatch.setattr(TorrentService, "_remove_from_client", remove)
        monkeypatch.setattr(
            TorrentService, "is_due_for_retry", AsyncMock(return_value=False)
        )
        movie, file = await insert_movie_file(
            db, import_status=ImportOutcome.failed_no_match
        )
        torrent = Torrent(
            id=uuid4(),
            status=TorrentStatus.finished,
            title="Film.2026.1080p",
            quality=Quality.fullhd,
            hash="a" * 40,
            usenet=False,
        )
        db.add(torrent)
        await db.flush()
        movie.skipped = skipped
        file.torrent_id, file.attempt_count = torrent.id, attempts
        await db.commit()

        event_key = f"import-stuck:{torrent.id}"
        for _ in range(2):
            async with bg_movie_service() as service:
                await service.import_all_torrents()
        db.expire_all()
        gave_up = attempts == STUCK_IMPORT_ATTEMPTS
        messages = await db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.event_key == event_key)
        )
        assert messages == (1 if gave_up and stays else 0)
        assert (await db.scalar(select(Torrent.id)) is not None) is stays
        assert (await db.scalar(select(MovieFile.id)) is not None) is stays
        blocked = await db.scalar(select(TorrentBlock.reason))
        assert blocked == (None if stays else "import_failed")
        assert remove.call_count == (0 if stays else 1)

    run_async(_run())
