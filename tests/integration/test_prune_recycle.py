"""Prune moves a title to the recycle bin, and a restore brings all of it back."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from miramedia import database
from miramedia.exceptions import ConflictError
from miramedia.movies.models import Movie, MovieFile
from miramedia.movies.repository import MovieRepository
from miramedia.movies.service import MovieService
from miramedia.prune import recycle
from miramedia.prune import service as prune_service
from miramedia.prune.backends import native
from miramedia.prune.config import PruneConfig
from miramedia.prune.models import PruneRun
from miramedia.prune.service import PruneService
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.service import TorrentService
from tests.integration.builders import insert_movie_file

pytestmark = pytest.mark.integration


@pytest.fixture
def library(tmp_path: Path, monkeypatch, integration_engine, session_factory):
    """One movie with a video and a subtitle in a library that prune can use."""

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

    folder = tmp_path / "Film (2026)"
    folder.mkdir()
    (folder / "Film.mkv").write_bytes(b"video")
    (folder / "Film.en.srt").write_text("subtitle")
    monkeypatch.setattr(native, "bg_movie_service", bg_movie_service)
    monkeypatch.setattr(database, "engine", integration_engine)
    monkeypatch.setattr(database, "SessionLocalBackground", session_factory)
    monkeypatch.setattr(prune_service, "library_roots", lambda: [tmp_path])
    monkeypatch.setattr(
        MovieService, "get_movie_root_path", lambda _self, **_kwargs: folder
    )
    monkeypatch.setattr(
        "miramedia.movies.service.movie_file_stem_candidates", lambda *_args: ["Film"]
    )
    return folder


async def _candidate(db, library: Path):
    from miramedia.prune.eligibility import PruneCandidate

    movie, file = await insert_movie_file(db)
    file.imported_at = datetime.now(UTC) - timedelta(days=90)
    await db.commit()
    return PruneCandidate(
        "movie",
        movie.id,
        None,
        "Film",
        "Default",
        str(library.parent),
        5,
        file.imported_at,
        None,
        (file.id,),
        reclaimable_bytes=5,
    )


def _service(monkeypatch, candidate, **policy) -> PruneService:
    async def load(_self, **_kwargs):
        return [candidate]

    monkeypatch.setattr(prune_service.PruneRepository, "load_candidates", load)
    config = PruneConfig(
        enabled=True,
        apply=True,
        added_days=30,
        expiry_enabled=True,
        notify=False,
        **policy,
    )
    return PruneService(SimpleNamespace(prune=config))


def test_a_recycled_title_can_be_restored(db, run_async, monkeypatch, library) -> None:
    async def _run() -> None:
        candidate = await _candidate(db, library)
        service = _service(monkeypatch, candidate, recycle_days=7)
        await service.run_once(trigger="manual")
        db.expire_all()

        assert list(library.iterdir()) == []
        movie = await db.get(Movie, candidate.media_id)
        assert movie.skipped
        assert await db.get(MovieFile, candidate.file_ids[0]) is None
        run = (await prune_service.PruneRepository(db).list_runs(1))[0]
        assert isinstance(run, PruneRun)
        assert [(item["result"], item["message"]) for item in run.items] == [
            ("deleted", None)
        ]
        [(entry, size)] = await service.list_recycled()
        assert (entry.title, size) == ("Film", len("video") + len("subtitle"))
        await db.commit()

        # A file that took the old name must stay.
        (library / "Film.mkv").write_bytes(b"new")
        with pytest.raises(ConflictError, match=r"Film\.mkv"):
            await service.restore_recycled(db, entry.id)
        await db.rollback()
        assert (library / "Film.mkv").read_bytes() == b"new"
        (library / "Film.mkv").unlink()

        await service.restore_recycled(db, entry.id)
        db.expire_all()
        assert (library / "Film.mkv").read_bytes() == b"video"
        assert (library / "Film.en.srt").read_text() == "subtitle"
        file = await db.get(MovieFile, candidate.file_ids[0])
        assert file.movie_id == candidate.media_id
        assert datetime.now(UTC) - file.imported_at < timedelta(minutes=1)
        assert not (await db.get(Movie, candidate.media_id)).skipped
        assert await service.list_recycled() == []

    run_async(_run())


def test_a_failed_title_keeps_its_reason_and_leaves_no_entry(
    db, run_async, monkeypatch, library
) -> None:
    async def _run() -> None:
        candidate = await _candidate(db, library)
        service = _service(monkeypatch, candidate, recycle_days=7)

        def fail(*_args) -> None:
            msg = "disk is read-only"
            raise OSError(msg)

        monkeypatch.setattr(recycle, "move_to_entry", fail)
        await service.run_once(trigger="manual")

        run = (await prune_service.PruneRepository(db).list_runs(1))[0]
        assert [(item["result"], item["message"]) for item in run.items] == [
            ("failed", "disk is read-only")
        ]
        assert await service.list_recycled() == []
        assert (library / "Film.mkv").exists()

    run_async(_run())


def test_the_bin_empties_by_time_and_for_free_space(tmp_path: Path) -> None:
    def add(keep: timedelta) -> uuid.UUID:
        entry, path = recycle.create_entry(
            tmp_path,
            tmp_path / "Film",
            kind="movie",
            media_id=uuid.uuid4(),
            title="Film",
            rows=[],
            keep=keep,
        )
        (path / "Film.mkv").write_bytes(b"x" * 10)
        return entry.id

    expired, first, second = add(timedelta(0)), add(timedelta(1)), add(timedelta(1))
    assert recycle.delete_expired([tmp_path]) == 1
    left = [entry.id for entry, _ in recycle.list_entries(tmp_path)]
    assert expired not in left
    assert left == [first, second]
    assert recycle.free_space(tmp_path, 5) == 10
    assert [entry.id for entry, _ in recycle.list_entries(tmp_path)] == [second]


def test_an_entry_cannot_restore_outside_the_library(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    entry, path = recycle.create_entry(
        root,
        root / "Film",
        kind="movie",
        media_id=uuid.uuid4(),
        title="Film",
        rows=[],
        keep=timedelta(1),
    )
    (path / "Film.mkv").write_bytes(b"x")
    for folder in ("../outside", ".", str(tmp_path / "outside")):
        with pytest.raises(recycle.RecycleBinError):
            recycle.restore_files(root, entry.model_copy(update={"folder": folder}))
    assert not (tmp_path / "outside").exists()


def test_history_keeps_the_rows_that_code_reads(
    db, run_async, monkeypatch, session_factory
) -> None:
    from miramedia.encode.models import EncodeJob
    from miramedia.scheduler_tasks.maintenance import purge_history

    async def _run() -> None:
        old = datetime.now(UTC) - timedelta(days=400)

        def job(file_id: uuid.UUID, status: str, age: int) -> EncodeJob:
            at = old + timedelta(days=age)
            return EncodeJob(
                id=uuid.uuid4(),
                kind="movie",
                file_id=file_id,
                status=status,
                created_at=at,
                finished_at=at,
            )

        retried, failed_once = uuid.uuid4(), uuid.uuid4()
        superseded = job(retried, "failed", 0)
        kept = [job(retried, "completed", 1), job(failed_once, "failed", 0)]
        db.add_all([superseded, *kept])
        await db.flush()
        superseded_id, kept_ids = superseded.id, [row.id for row in kept]
        await db.commit()
        monkeypatch.setattr(database, "SessionLocalBackground", session_factory)
        await purge_history()
        db.expire_all()
        assert await db.get(EncodeJob, superseded_id) is None
        for row_id in kept_ids:
            assert await db.get(EncodeJob, row_id) is not None

    run_async(_run())
