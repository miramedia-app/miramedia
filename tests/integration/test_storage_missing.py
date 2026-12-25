"""The daily check finds missing files, and one repair removes one stale record."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from miramedia import database
from miramedia.background_services import bg_movie_service, bg_show_service
from miramedia.config import MiraMediaConfig
from miramedia.exceptions import ConflictError
from miramedia.file_status import ImportOutcome
from miramedia.logs.models import ActivityLog
from miramedia.movies.models import MovieFile
from miramedia.movies.repository import MovieRepository
from miramedia.movies.schemas import MovieId
from miramedia.naming import movie_file_stem_candidates
from miramedia.shows.models import EpisodeFile
from miramedia.storage.missing import check_missing_files, look_on_disk
from miramedia.storage.repairs import StorageRepairService
from miramedia.storage.repository import StorageHealthRepository
from miramedia.storage.service import StorageHealthService
from miramedia.torrents.integrity import IntegrityPathLayout
from miramedia.torrents.quality_naming import NameParts
from tests.integration.builders import (
    insert_movie_file,
    insert_movie_mismatch,
    insert_show_episode_file,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def config(tmp_path: Path, monkeypatch, integration_engine, session_factory):
    config = MiraMediaConfig()
    monkeypatch.setattr(database, "engine", integration_engine)
    monkeypatch.setattr(database, "SessionLocalBackground", session_factory)
    for kind in ("show", "movie"):
        (tmp_path / kind).mkdir()
        monkeypatch.setattr(config.misc, f"{kind}_directory", tmp_path / kind)
        monkeypatch.setattr(config.misc, f"{kind}_libraries", [])
    return config


async def _movie_path(db, movie_id, file: MovieFile, config) -> Path:
    movie = await MovieRepository(db).get_movie_by_id(MovieId(movie_id))
    stem = movie_file_stem_candidates(movie, file.quality, NameParts.from_row(file))[0]
    return IntegrityPathLayout.from_config(config).movie_root(movie) / f"{stem}.mkv"


async def _missing(db, model) -> bool:
    db.expire_all()
    found = await db.scalar(select(model.missing_since))
    await db.commit()
    return found is not None


async def _repair(media_type: str, file_id, action: str, user_id=None) -> None:
    async with bg_show_service() as shows, bg_movie_service() as movies:
        db = shows.show_repository.db
        movies.movie_repository.db = db
        health = StorageHealthService(
            db,
            show_repository=shows.show_repository,
            movie_repository=movies.movie_repository,
        )
        await StorageRepairService(health, shows.torrent_service, shows, movies).repair(
            media_type=media_type,
            file_id=file_id,
            action=action,
            user_id=user_id or uuid4(),
        )


def test_the_check_marks_a_lost_file_and_clears_it_when_it_is_back(
    db, run_async, config
) -> None:
    async def _run() -> None:
        movie, file = await insert_movie_file(db, sha1="a" * 40)
        path = await _movie_path(db, movie.id, file, config)
        await db.commit()
        path.parent.mkdir(parents=True)

        await check_missing_files()
        assert await _missing(db, MovieFile)
        counts = await StorageHealthRepository(db).count_buckets()
        assert (counts["missing"], counts["healthy"], counts["imported"]) == (1, 0, 1)
        page = await StorageHealthRepository(db).paginate_keys(
            offset=0, limit=10, state="missing"
        )
        assert page.total == 1
        await db.commit()

        path.touch()
        await check_missing_files()
        assert not await _missing(db, MovieFile)

    run_async(_run())


@pytest.mark.parametrize("cause", ["empty", "absent", "unknown_library", "unreadable"])
def test_a_folder_without_an_answer_marks_nothing(db, run_async, config, cause) -> None:
    async def _run() -> None:
        show, file = await insert_show_episode_file(db)
        root: Path = config.misc.show_directory
        folder = root / "x"
        if cause == "absent":
            root.rmdir()  # noqa: ASYNC240
        elif cause != "empty":
            folder.mkdir()
        if cause == "unknown_library":
            show.library = "NAS"
        await db.commit()
        if cause == "unreadable":
            from miramedia.shows.repository import ShowRepository

            loaded = await ShowRepository(db).get_show_by_id(show.id)
            await db.commit()
            folder = IntegrityPathLayout.from_config(config).show_root(loaded)
            folder.mkdir()
            folder.chmod(0)
        try:
            found = await look_on_disk(db, "show", [file.id], config)
            await check_missing_files()
        finally:
            if folder.exists():
                folder.chmod(0o755)
        assert found == {file.id: None}
        assert not await _missing(db, EpisodeFile)

    run_async(_run())


@pytest.mark.parametrize("media_type", ["movie", "show"])
def test_remove_record_deletes_the_record_of_a_missing_file(
    db, run_async, config, media_type
) -> None:
    async def _run() -> None:
        insert, model = (
            (insert_movie_file, MovieFile)
            if media_type == "movie"
            else (insert_show_episode_file, EpisodeFile)
        )
        _title, file = await insert(db)
        file_id = file.id
        await db.commit()
        (getattr(config.misc, f"{media_type}_directory") / "x").mkdir()
        user_id = uuid4()

        await _repair(media_type, file_id, "remove_record", user_id)
        assert await db.scalar(select(func.count()).select_from(model)) == 0
        audit = (await db.scalars(select(ActivityLog))).one()
        assert audit.extra["user_id"] == str(user_id)
        assert audit.extra["action"] == "remove_record"
        assert audit.extra["state"] == "missing"

    run_async(_run())


@pytest.mark.usefixtures("config")
def test_remove_record_refuses_a_disk_that_is_not_mounted(db, run_async) -> None:
    async def _run() -> None:
        _movie, file = await insert_movie_file(db)
        file_id = file.id
        await db.commit()
        # The folder is there but empty, as a mount point without its disk.
        with pytest.raises(ConflictError, match="empty"):
            await _repair("movie", file_id, "remove_record")
        assert await db.scalar(select(func.count()).select_from(MovieFile)) == 1
        assert await db.scalar(select(func.count()).select_from(ActivityLog)) == 0

    run_async(_run())


def test_a_checksum_repair_keeps_the_file_and_the_record(db, run_async, config) -> None:
    async def _run() -> None:
        movie, file = await insert_movie_mismatch(
            db, file_id=uuid4(), library="Default"
        )
        file_id = file.id
        path = await _movie_path(db, movie.id, file, config)
        await db.commit()
        path.parent.mkdir(parents=True)
        path.touch()

        with pytest.raises(ConflictError, match="corrupt"):
            await _repair("movie", file_id, "remove_record")
        await _repair("movie", file_id, "accept_checksum")
        db.expire_all()
        row = (await db.scalars(select(MovieFile))).one()
        assert (row.sha1, row.import_error) == (None, None)
        assert row.import_status == ImportOutcome.imported
        assert path.exists()
        await db.commit()
        with pytest.raises(ConflictError):
            await _repair("movie", file_id, "dismiss_mismatch")
        assert await db.scalar(select(func.count()).select_from(ActivityLog)) == 1

    run_async(_run())
