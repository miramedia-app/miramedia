"""A better file replaces an old copy, and only that copy can be deleted."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from miramedia import database
from miramedia.auth.db import User
from miramedia.config import MiraMediaConfig
from miramedia.file_status import ImportOutcome
from miramedia.movies.models import Movie, MovieFile
from miramedia.movies.repository import MovieRepository
from miramedia.movies.schemas import Movie as MovieSchema
from miramedia.movies.service import MovieService
from miramedia.naming import movie_file_stem_candidates
from miramedia.playback.models import PlaybackProgress
from miramedia.prune import replaced
from miramedia.prune import service as prune_service
from miramedia.prune.service import PruneService
from miramedia.torrents.quality_naming import NameParts
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.schemas import Quality
from miramedia.torrents.service import TorrentService

pytestmark = pytest.mark.integration


@pytest.fixture
def config(tmp_path: Path, monkeypatch, integration_engine, session_factory):
    @asynccontextmanager
    async def bg_movie_service():
        async with session_factory() as session:
            yield MovieService(
                MovieRepository(session),
                TorrentService(torrent_repository=TorrentRepository(session)),
                None,
                None,
            )
            await session.commit()

    config = MiraMediaConfig()
    monkeypatch.setattr(replaced, "bg_movie_service", bg_movie_service)
    monkeypatch.setattr(database, "engine", integration_engine)
    monkeypatch.setattr(database, "SessionLocalBackground", session_factory)
    monkeypatch.setattr(prune_service, "library_roots", lambda: [tmp_path])
    monkeypatch.setattr(config.misc, "movie_directory", tmp_path)
    monkeypatch.setattr(config.misc, "movie_libraries", [])
    monkeypatch.setattr(config.misc, "quality_upgrades_codec_hdr", False)
    monkeypatch.setattr(config.prune, "recycle_days", 0)
    monkeypatch.setattr(config.prune, "notify", False)
    return config


async def _movie(db, *files: tuple[Quality, str]) -> tuple[Movie, list[MovieFile]]:
    movie = Movie(
        id=uuid4(),
        external_id=uuid4().hex,
        metadata_provider="native",
        name="Film",
        overview="",
        year=2026,
    )
    rows = [
        MovieFile(
            id=uuid4(),
            movie_id=movie.id,
            quality=quality,
            variant=variant,
            import_status=ImportOutcome.imported,
            imported_at=datetime.now(UTC) - timedelta(days=10),
        )
        for quality, variant in files
    ]
    db.add(movie)
    await db.flush()
    db.add_all(rows)
    await db.commit()
    schema = MovieSchema.model_validate(movie)
    folder = MovieService.__new__(MovieService).get_movie_root_path(movie=schema)
    folder.mkdir(parents=True, exist_ok=True)
    for row in rows:
        stem = movie_file_stem_candidates(schema, row.quality, NameParts.from_row(row))[
            0
        ]
        (folder / f"{stem}.mkv").write_bytes(row.quality.name.encode())
        (folder / f"{stem}.en.srt").write_text("subtitle")
    return movie, rows


def _videos(root: Path) -> set[bytes]:
    return {path.read_bytes() for path in root.rglob("Film*/*.mkv")}


def test_only_the_poorer_copy_is_listed_and_deleted(
    db, run_async, tmp_path, config
) -> None:
    async def _run() -> None:
        movie, (old, new, cut) = await _movie(
            db, (Quality.hd, ""), (Quality.fullhd, ""), (Quality.sd, "extended")
        )
        # One file, and two files of one quality, replace nothing.
        await _movie(db, (Quality.sd, "other"))
        ids, movie_id = (old.id, new.id, cut.id), movie.id

        (found,) = await replaced.list_replaced(config)
        assert (found.file_id, found.file, found.kept) == (ids[0], "720p", "1080p")
        assert found.title == "Film (2026)"

        assert await replaced.delete_replaced([found], config) == (1, 2, {})
        db.expire_all()
        assert [await db.get(MovieFile, i) is not None for i in ids] == [
            False,
            True,
            True,
        ]
        assert not (await db.get(Movie, movie_id)).skipped
        assert b"hd" not in _videos(tmp_path)
        assert b"fullhd" in _videos(tmp_path)

        # A repeated request finds nothing to delete.
        _count, _bytes, failed = await replaced.delete_replaced([found], config)
        assert list(failed) == [ids[0]]
        assert b"fullhd" in _videos(tmp_path)

    run_async(_run())


@pytest.mark.parametrize("why", ["exempt", "unfinished", "better_file_lost"])
def test_a_protected_copy_stays(db, run_async, tmp_path, config, why) -> None:
    async def _run() -> None:
        movie, (old, _new) = await _movie(db, (Quality.hd, ""), (Quality.fullhd, ""))
        if why == "exempt":
            movie.prune_exempt = True
        elif why == "unfinished":
            user = User(id=uuid4(), email="viewer@example.test", hashed_password="x")
            db.add(user)
            await db.flush()
            db.add(
                PlaybackProgress(
                    user_id=user.id,
                    movie_file_id=old.id,
                    position_ms=60_000,
                    duration_ms=600_000,
                )
            )
        else:
            for path in tmp_path.rglob("*.mkv"):
                if path.read_bytes() == b"fullhd":
                    path.unlink()
        await db.commit()
        assert await replaced.list_replaced(config) == []

    run_async(_run())


def test_the_scheduled_step_waits_and_uses_the_recycle_bin(
    db, run_async, tmp_path, config, monkeypatch
) -> None:
    async def _run() -> None:
        movie, (old, _new) = await _movie(db, (Quality.hd, ""), (Quality.fullhd, ""))
        movie.skipped = True
        old_id, movie_id = old.id, movie.id
        await db.commit()
        monkeypatch.setattr(config.prune, "recycle_days", 7)
        for days, left in ((0, 2), (11, 2), (10, 1)):
            monkeypatch.setattr(config.prune, "replaced_after_days", days)
            await replaced.delete_old_replaced()
            assert len(_videos(tmp_path)) == left
        db.expire_all()
        assert await db.get(MovieFile, old_id) is None
        await db.commit()

        service = PruneService(config)
        ((entry, _size),) = await service.list_recycled()
        assert entry.replaced
        await service.restore_recycled(db, entry.id)
        db.expire_all()
        assert await db.get(MovieFile, old_id) is not None
        assert (await db.get(Movie, movie_id)).skipped
        assert len(_videos(tmp_path)) == 2
        await db.commit()

        # The waiting time starts again after a restore.
        await replaced.delete_old_replaced()
        assert len(_videos(tmp_path)) == 2

    run_async(_run())
