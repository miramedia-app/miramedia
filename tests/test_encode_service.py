from __future__ import annotations

import asyncio
import os
import threading
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError

from miramedia.encode.backends.abstract_encode_backend import (
    EncodeArtifact,
    EncodeHandle,
    EncodeProgress,
)
from miramedia.encode.service import EncodeService
from miramedia.torrents.mediainfo import MediaFileInfo


class _Session:
    def __init__(self):
        self.transaction_open = False
        self.fail_on_exit = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        if self.fail_on_exit:
            msg = "session teardown failed after publication"
            raise RuntimeError(msg)
        return

    async def commit(self):
        self.transaction_open = False
        return

    async def rollback(self):
        return None


_active_sessions: list[_Session] = []

_OWNERSHIP_JOB_ID = UUID("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
_OWNERSHIP_POLICY = {
    "target_video_codec": "h265",
    "target_audio_codec": "aac",
    "target_container": "mkv",
    "max_height": 0,
    "reencode_hdr": False,
    "max_concurrent": 1,
    "window_start": "",
    "window_end": "",
    "scan_interval_hours": 24,
    "replace_only_if_smaller": False,
    "crf": 20,
    "preset": "medium",
}


def _ownership_work_path(source: Path) -> Path:
    return source.with_name(
        f"{source.stem}.miramedia-encode-{_OWNERSHIP_JOB_ID.hex[:8]}.mkv"
    )


def _encoded(info: MediaFileInfo) -> MediaFileInfo:
    """The probe of an output that follows the h265 target of these tests."""
    return replace(info, video_codec="hevc")


def _patch_encode_run_job(
    monkeypatch,
    *,
    source: Path,
    finish_calls: list[str],
    cancel: bool = False,
) -> None:
    from miramedia.encode import repository
    from miramedia.encode import service as service_module

    info = MediaFileInfo(
        height=1080,
        video_codec="h264",
        audio_codec="aac",
        container="matroska",
        duration_s=10,
        source="mediainfo",
    )

    async def context(_self, _kind, _file_id):
        _self.db.transaction_open = True
        return None, source.parent, [source.stem], None, None

    async def resolve(_self, _kind, _file_id, _inventory, _root, _stems):
        return source

    async def analyze(path):
        return info if path == source else _encoded(info)

    async def finish(_db, _id, *, status, **_kwargs):
        finish_calls.append(status)

    _active_sessions.clear()

    def session_factory():
        session = _Session()
        _active_sessions.append(session)
        return session

    monkeypatch.setattr(
        service_module.database, "SessionLocalBackground", session_factory
    )
    monkeypatch.setattr(service_module.EncodeService, "_source_context", context)
    monkeypatch.setattr(
        service_module.EncodeService, "_resolve_source_for_job", resolve
    )
    monkeypatch.setattr(service_module, "analyze_async", analyze)
    monkeypatch.setattr(
        repository, "job_cancel_requested", AsyncMock(return_value=cancel)
    )
    monkeypatch.setattr(repository, "set_progress", AsyncMock())
    monkeypatch.setattr(repository, "finish", finish)
    monkeypatch.setattr(
        service_module,
        "repository_job_snapshot",
        AsyncMock(return_value=("movie", uuid4(), _OWNERSHIP_POLICY)),
    )
    monkeypatch.setattr(service_module, "publish_encode_update", lambda _id: None)
    monkeypatch.setattr(
        service_module, "_logical_media_id", AsyncMock(return_value=uuid4())
    )

    @asynccontextmanager
    async def acquired_lock(*_args, **_kwargs):
        yield True

    monkeypatch.setattr(service_module, "media_mutation_lock", acquired_lock)


class _Backend:
    name = "fake"

    def __init__(self, working: Path, *, fail: bool = False):
        self.working = working
        self.fail = fail
        self.cancelled = False

    async def is_available(self):
        return True

    async def start(self, work):
        assert not any(session.transaction_open for session in _active_sessions)
        self.working = work.working
        self.working.write_bytes(b"partial")
        self.process = None
        return EncodeHandle(work.job_id, work.working, None)

    async def poll(self, _handle):
        return EncodeProgress(50, None, None, 500)

    async def wait(self, _handle):
        if self.fail:
            msg = "ffmpeg failed"
            raise RuntimeError(msg)
        return EncodeArtifact(self.working, self.working.stat().st_size)

    async def cancel(self, _handle):
        self.cancelled = True


def test_disabled_native_backend_does_not_start_library_scan() -> None:
    service = EncodeService(None)
    assert asyncio.run(service.scan_library()) == 0


class _ScanResult:
    def __init__(self, values: list[UUID]):
        self.values = values

    def all(self) -> list[UUID]:
        return self.values


class _ScanLibrary:
    """In-memory stand-in for imported-file id pages.

    The fake applies the same imported filter, keyset cursor, and limit the
    query asks for. It records each limit so a preview budget cannot leak
    into the unbounded scan.
    """

    def __init__(self, movies: list[UUID], episodes: list[UUID]) -> None:
        self.movies = movies
        self.episodes = episodes
        self.limits: list[tuple[object, int]] = []
        self.cursors: list[UUID | None] = []
        self.open_sessions = 0

    def bind(self, query, suffix: str):
        for expr in query._where_criteria:
            if str(expr.left).endswith(suffix):
                return expr.right.value
        return None

    def session(self):
        library = self

        class Session:
            async def __aenter__(self):
                library.open_sessions += 1
                return self

            async def __aexit__(self, *_args):
                library.open_sessions -= 1
                return

            async def scalars(self, query):
                model = query.column_descriptions[0]["entity"]
                status = library.bind(query, "import_status")
                if status != "imported":
                    msg = "scan must select imported files only"
                    raise AssertionError(msg)
                order_sql = str(query.compile(dialect=postgresql.dialect()))
                if (
                    "ORDER BY" not in order_sql
                    or ".id" not in order_sql.split("ORDER BY", 1)[1]
                ):
                    msg = "scan must order file ids"
                    raise AssertionError(msg)
                cursor = library.bind(query, ".id")
                limit = query._limit_clause.value
                pool = (
                    library.movies
                    if model.__name__ == "MovieFile"
                    else library.episodes
                )
                rows = [
                    file_id for file_id in pool if cursor is None or file_id > cursor
                ]
                page = rows[:limit]
                library.limits.append((model, limit))
                library.cursors.append(cursor)
                return _ScanResult(page)

        return Session()


def test_disabled_scan_does_not_open_a_selection_session(monkeypatch) -> None:
    from miramedia.encode import service as service_module

    def forbid_session():
        msg = "disabled scan must not query"
        raise AssertionError(msg)

    monkeypatch.setattr(service_module, "_background_sessionmaker", forbid_session)
    service = EncodeService(None)

    assert service.config.enabled is False
    assert asyncio.run(service.scan_library()) == 0


def test_scan_selects_imported_ids_in_movie_then_episode_keyset_order(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import repository
    from miramedia.encode import service as service_module
    from miramedia.encode.config import EncodeConfig

    movie_ids = sorted(uuid4() for _ in range(4))
    episode_ids = sorted(uuid4() for _ in range(1))
    library = _ScanLibrary(movie_ids, episode_ids)
    source = tmp_path / "library.mkv"
    source.write_bytes(b"source-bytes")
    resolved: list[tuple[str, UUID]] = []
    probed: list[UUID] = []
    enqueued: list[tuple[str, UUID]] = []
    infos = {
        movie_ids[1]: MediaFileInfo(
            height=2160,
            video_codec="hevc",
            audio_codec="dts",
            container="matroska",
            hdr=True,
            source="mediainfo",
        ),
        movie_ids[2]: MediaFileInfo(
            height=1080,
            video_codec="h264",
            audio_codec="aac",
            container="mp4",
            source="mediainfo",
        ),
        movie_ids[3]: MediaFileInfo(
            height=1080,
            video_codec="hevc",
            audio_codec="aac",
            container="mp4",
            source="mediainfo",
        ),
        episode_ids[0]: MediaFileInfo(
            height=720,
            video_codec="hevc",
            audio_codec="aac",
            container="mp4",
            source="mediainfo",
        ),
    }

    async def resolve(_kind, file_id):
        assert library.open_sessions == 0
        resolved.append((_kind, file_id))
        if file_id == movie_ids[0]:
            return None
        return source

    async def analyze(path):
        assert library.open_sessions == 0
        assert path == source
        file_id = resolved[-1][1]
        probed.append(file_id)
        return infos[file_id]

    async def enqueue(_db, kind, file_id, _snapshot):
        enqueued.append((kind, file_id))
        return object()

    monkeypatch.setattr(
        service_module, "_background_sessionmaker", lambda: library.session
    )
    monkeypatch.setattr(repository, "enqueue", enqueue)
    monkeypatch.setattr(
        repository, "last_finished_attempt", AsyncMock(return_value=None)
    )
    service = EncodeService(None)
    service.config = EncodeConfig(native={"enabled": True})
    service._resolve_source = resolve
    monkeypatch.setattr(service_module, "analyze_async", analyze)

    assert asyncio.run(service.scan_library(chunk_size=2)) == 2
    assert resolved == [
        ("movie", movie_ids[0]),
        ("movie", movie_ids[1]),
        ("movie", movie_ids[2]),
        ("movie", movie_ids[3]),
        ("episode", episode_ids[0]),
    ]
    assert probed == [movie_ids[1], movie_ids[2], movie_ids[3], episode_ids[0]]
    assert enqueued == [("movie", movie_ids[3]), ("episode", episode_ids[0])]
    assert [model.__name__ for model, _limit in library.limits] == [
        "MovieFile",
        "MovieFile",
        "MovieFile",
        "EpisodeFile",
        "EpisodeFile",
    ]
    assert [limit for _model, limit in library.limits] == [2, 2, 2, 2, 2]
    assert library.cursors == [None, movie_ids[1], movie_ids[3], None, episode_ids[0]]


def test_scan_uses_unbounded_chunks_of_100(monkeypatch) -> None:
    from miramedia.encode import repository
    from miramedia.encode import service as service_module
    from miramedia.encode.config import EncodeConfig

    movie_ids = sorted(uuid4() for _ in range(101))
    library = _ScanLibrary(movie_ids, [])
    info = MediaFileInfo(
        height=1080,
        video_codec="h264",
        audio_codec="aac",
        container="mp4",
        source="mediainfo",
    )

    async def resolve(_kind, _file_id):
        assert library.open_sessions == 0
        return Path("unused.mkv")

    async def analyze(_path):
        assert library.open_sessions == 0
        return info

    monkeypatch.setattr(
        service_module, "_background_sessionmaker", lambda: library.session
    )
    monkeypatch.setattr(repository, "enqueue", AsyncMock())
    monkeypatch.setattr(service_module, "analyze_async", analyze)
    service = EncodeService(None)
    service.config = EncodeConfig(native={"enabled": True})
    service._resolve_source = resolve

    assert asyncio.run(service.scan_library()) == 0
    assert [limit for _model, limit in library.limits] == [100, 100, 100, 100]
    assert library.cursors[1] == movie_ids[99]
    repository.enqueue.assert_not_awaited()


def test_scan_does_not_enqueue_hdr_with_profile_mismatch(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import repository
    from miramedia.encode import service as service_module
    from miramedia.encode.config import EncodeConfig
    from miramedia.movies.models import MovieFile
    from miramedia.shows.models import EpisodeFile

    file_id = uuid4()
    source = tmp_path / "protected.mkv"
    info = MediaFileInfo(
        height=2160,
        video_codec="hevc",
        audio_codec="dts",
        container="matroska",
        hdr=True,
        source="mediainfo",
    )
    batches = {MovieFile: 0, EpisodeFile: 0}

    class Result:
        def __init__(self, values):
            self.values = values

        def all(self):
            return self.values

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def scalars(self, query):
            model = query.column_descriptions[0]["entity"]
            batches[model] += 1
            return Result(
                [file_id] if model is MovieFile and batches[model] == 1 else []
            )

    monkeypatch.setattr(
        service_module,
        "_background_sessionmaker",
        lambda: lambda: Session(),
    )
    monkeypatch.setattr(service_module, "analyze_async", AsyncMock(return_value=info))
    monkeypatch.setattr(repository, "enqueue", AsyncMock())
    service = EncodeService(None)
    service.config = EncodeConfig(native={"enabled": True})
    service._resolve_source = AsyncMock(return_value=source)

    assert asyncio.run(service.scan_library()) == 0
    repository.enqueue.assert_not_awaited()


def test_scan_does_not_enqueue_source_without_a_real_probe(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import repository
    from miramedia.encode import service as service_module
    from miramedia.encode.config import EncodeConfig

    library = _ScanLibrary([uuid4()], [])
    source = tmp_path / "Film.2160p.HDR.mkv"
    source.write_bytes(b"ffprobe cannot read this")
    monkeypatch.setattr(
        service_module, "_background_sessionmaker", lambda: library.session
    )
    monkeypatch.setattr(repository, "enqueue", AsyncMock())
    service = EncodeService(None)
    service.config = EncodeConfig(native={"enabled": True})
    service._resolve_source = AsyncMock(return_value=source)

    assert asyncio.run(service.scan_library()) == 0
    repository.enqueue.assert_not_awaited()


@pytest.mark.parametrize(
    ("change", "queued"),
    [
        ("nothing", 0),
        ("schedule", 0),
        ("policy", 1),
        ("size", 1),
        ("time", 1),
        ("no attempt", 1),
    ],
)
def test_scan_repeats_an_attempt_only_after_a_change(
    tmp_path: Path, monkeypatch, change: str, queued: int
) -> None:
    from miramedia.encode import repository
    from miramedia.encode import service as service_module
    from miramedia.encode.config import EncodeConfig
    from miramedia.encode.models import EncodeJob

    library = _ScanLibrary([uuid4()], [])
    source = tmp_path / "Film.mkv"
    source.write_bytes(b"source-bytes")
    stat = source.stat()
    old = {"max_concurrent": 4, "window_start": "01:00", "window_end": "02:00"}
    settings = old if change == "schedule" else {}
    snapshot = service_module.policy_snapshot(
        EncodeConfig(native={"enabled": True}, **settings)
    )
    if change == "policy":
        snapshot["crf"] = 28
    attempt = EncodeJob(
        kind="movie",
        file_id=library.movies[0],
        status="failed",
        policy_snapshot=snapshot,
        source_size_bytes=stat.st_size + (change == "size"),
        source_mtime_ns=stat.st_mtime_ns + (change == "time"),
    )
    info = MediaFileInfo(
        height=1080,
        video_codec="hevc",
        audio_codec="aac",
        container="matroska",
        source="mediainfo",
    )
    monkeypatch.setattr(
        service_module, "_background_sessionmaker", lambda: library.session
    )
    monkeypatch.setattr(service_module, "analyze_async", AsyncMock(return_value=info))
    monkeypatch.setattr(service_module, "publish_encode_update", lambda _id: None)
    monkeypatch.setattr(
        repository,
        "last_finished_attempt",
        AsyncMock(return_value=None if change == "no attempt" else attempt),
    )
    monkeypatch.setattr(repository, "enqueue", AsyncMock(return_value=object()))
    service = EncodeService(None)
    service.config = EncodeConfig(native={"enabled": True})
    service._resolve_source = AsyncMock(return_value=source)

    assert asyncio.run(service.scan_library()) == queued
    assert repository.enqueue.await_count == queued


def test_run_job_rejects_an_output_that_misses_the_policy(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import service as service_module

    source = tmp_path / "source.mkv"
    source.write_bytes(b"keep-original")
    finish_calls: list[str] = []
    info = MediaFileInfo(
        height=1080,
        video_codec="h264",
        audio_codec="aac",
        container="matroska",
        duration_s=10,
        source="mediainfo",
    )
    commit = AsyncMock()
    _patch_encode_run_job(monkeypatch, source=source, finish_calls=finish_calls)
    monkeypatch.setattr(service_module, "analyze_async", AsyncMock(return_value=info))
    monkeypatch.setattr(service_module, "commit_encoded_file", commit)

    backend = _Backend(tmp_path / "unused.mkv")
    asyncio.run(EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend))

    assert finish_calls == ["failed"]
    commit.assert_not_awaited()
    assert source.read_bytes() == b"keep-original"


@pytest.mark.parametrize("unprobed", ["source", "output"])
def test_run_job_fails_without_a_real_probe(
    tmp_path: Path, monkeypatch, unprobed: str
) -> None:
    from miramedia.encode import service as service_module

    source = tmp_path / "source.mkv"
    source.write_bytes(b"keep-original")
    finish_calls: list[str] = []
    started: list[Path] = []
    published: list[Path] = []

    class Backend(_Backend):
        async def start(self, work):
            started.append(work.source)
            return await super().start(work)

    async def analyze(path):
        failed = (path == source) == (unprobed == "source")
        return MediaFileInfo(
            height=1080,
            video_codec="h264",
            audio_codec="aac",
            container="matroska",
            duration_s=None if failed else 10,
            source="filename" if failed else "mediainfo",
        )

    async def commit(**kwargs):
        published.append(kwargs["working"])
        return source

    _patch_encode_run_job(monkeypatch, source=source, finish_calls=finish_calls)
    monkeypatch.setattr(service_module, "analyze_async", analyze)
    monkeypatch.setattr(service_module, "commit_encoded_file", commit)

    backend = Backend(tmp_path / "unused.mkv")
    asyncio.run(EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend))

    assert finish_calls == ["failed"]
    assert published == []
    assert started == ([] if unprobed == "source" else [source])
    assert [path.name for path in tmp_path.iterdir()] == ["source.mkv"]
    assert source.read_bytes() == b"keep-original"


def test_an_encoder_without_progress_is_stopped(tmp_path: Path, monkeypatch) -> None:
    from miramedia.encode import service as service_module

    source = tmp_path / "source.mkv"
    source.write_bytes(b"keep-original")
    finish_calls: list[str] = []

    class Backend(_Backend):
        async def wait(self, _handle):
            await asyncio.Event().wait()

    async def analyze(_path):
        return MediaFileInfo(
            height=1080,
            video_codec="h264",
            audio_codec="aac",
            container="matroska",
            duration_s=10,
            source="mediainfo",
        )

    _patch_encode_run_job(monkeypatch, source=source, finish_calls=finish_calls)
    monkeypatch.setattr(service_module, "analyze_async", analyze)
    monkeypatch.setattr(service_module, "_ENCODE_STALL_SECONDS", 0.0)

    backend = Backend(tmp_path / "unused.mkv")

    async def _run() -> None:
        async with asyncio.timeout(10):
            await EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend)

    asyncio.run(_run())
    assert finish_calls == ["failed"]
    assert backend.cancelled
    assert [path.name for path in tmp_path.iterdir()] == ["source.mkv"]


@pytest.mark.parametrize(
    ("cancel", "fail", "duration_mismatch"),
    [(True, False, False), (False, True, False), (False, False, True)],
)
def test_failure_or_cancel_keeps_original_and_removes_working(
    tmp_path: Path,
    monkeypatch,
    cancel: bool,
    fail: bool,
    duration_mismatch: bool,
) -> None:
    from miramedia.encode import repository
    from miramedia.encode import service as service_module

    original = tmp_path / "source.mkv"
    original.write_bytes(b"keep-original")
    backend = _Backend(tmp_path / "working.mkv", fail=fail)
    output = MediaFileInfo(
        height=1080,
        video_codec="h264",
        audio_codec="aac",
        container="matroska",
        duration_s=12 if duration_mismatch else 10,
        source="mediainfo",
    )
    calls = {"finish": []}

    async def context(_self, _kind, _file_id):
        _self.db.transaction_open = True
        return None, tmp_path, ["source"], None, None

    async def resolve(_self, _kind, _file_id, _inventory, _root, _stems):
        return original

    async def analyze(path):
        return (
            MediaFileInfo(
                height=1080,
                video_codec="h264",
                audio_codec="aac",
                container="matroska",
                duration_s=10,
                source="mediainfo",
            )
            if path == original
            else output
        )

    async def cancel_requested(_db, _id):
        return cancel

    async def finish(_db, _id, *, status, **_kwargs):
        calls["finish"].append(status)

    _active_sessions.clear()

    def session_factory():
        session = _Session()
        _active_sessions.append(session)
        return session

    monkeypatch.setattr(
        service_module.database, "SessionLocalBackground", session_factory
    )
    monkeypatch.setattr(service_module.EncodeService, "_source_context", context)
    monkeypatch.setattr(
        service_module.EncodeService, "_resolve_source_for_job", resolve
    )
    monkeypatch.setattr(service_module, "analyze_async", analyze)
    monkeypatch.setattr(repository, "job_cancel_requested", cancel_requested)
    monkeypatch.setattr(repository, "set_progress", AsyncMock())
    monkeypatch.setattr(repository, "finish", finish)
    monkeypatch.setattr(
        service_module,
        "repository_job_snapshot",
        AsyncMock(
            return_value=(
                "movie",
                uuid4(),
                {
                    "target_video_codec": "h265",
                    "target_audio_codec": "aac",
                    "target_container": "mkv",
                    "max_height": 0,
                    "reencode_hdr": False,
                    "max_concurrent": 1,
                    "window_start": "",
                    "window_end": "",
                    "scan_interval_hours": 24,
                    "replace_only_if_smaller": False,
                    "crf": 20,
                    "preset": "medium",
                },
            )
        ),
    )
    monkeypatch.setattr(service_module, "publish_encode_update", lambda _id: None)
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def acquired_lock(*_args, **_kwargs):
        yield True

    monkeypatch.setattr(
        service_module, "_logical_media_id", AsyncMock(return_value=uuid4())
    )
    monkeypatch.setattr(service_module, "media_mutation_lock", acquired_lock)

    asyncio.run(EncodeService(None, backend).run_job(uuid4(), backend))
    assert original.read_bytes() == b"keep-original"
    assert not backend.working.exists()
    assert backend.cancelled
    assert calls["finish"] == (["cancelled"] if cancel else ["failed"])


def test_preexisting_work_file_survives_collision_guard(
    tmp_path: Path, monkeypatch
) -> None:
    original = tmp_path / "source.mkv"
    original.write_bytes(b"keep-original")
    preexisting = _ownership_work_path(original)
    preexisting.write_bytes(b"foreign-work")
    finish_calls: list[str] = []
    backend = _Backend(tmp_path / "unused.mkv")
    _patch_encode_run_job(monkeypatch, source=original, finish_calls=finish_calls)
    asyncio.run(EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend))
    assert original.read_bytes() == b"keep-original"
    assert preexisting.read_bytes() == b"foreign-work"
    assert finish_calls == ["failed"]


@pytest.mark.parametrize("dangling", [False, True])
def test_symlink_at_work_path_is_not_unlinked(
    tmp_path: Path, monkeypatch, dangling: bool
) -> None:
    original = tmp_path / "source.mkv"
    original.write_bytes(b"keep-original")
    work = _ownership_work_path(original)
    if dangling:
        work.symlink_to(tmp_path / "missing.mkv")
    else:
        target = tmp_path / "target.mkv"
        target.write_bytes(b"target-bytes")
        work.symlink_to(target)
    finish_calls: list[str] = []
    backend = _Backend(tmp_path / "unused.mkv")
    _patch_encode_run_job(monkeypatch, source=original, finish_calls=finish_calls)
    asyncio.run(EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend))
    assert original.read_bytes() == b"keep-original"
    assert work.is_symlink()
    assert finish_calls == ["failed"]


def test_failure_before_backend_start_keeps_preexisting_work_file(
    tmp_path: Path, monkeypatch
) -> None:
    original = tmp_path / "source.mkv"
    original.write_bytes(b"keep-original")
    finish_calls: list[str] = []

    class UnavailableBackend:
        name = "fake"

        async def is_available(self):
            return False

    _patch_encode_run_job(monkeypatch, source=original, finish_calls=finish_calls)
    asyncio.run(EncodeService(None, UnavailableBackend()).run_job(_OWNERSHIP_JOB_ID))
    assert original.read_bytes() == b"keep-original"
    assert not _ownership_work_path(original).exists()
    assert finish_calls == ["failed"]


def test_startup_failure_cleans_owned_work_not_foreign(
    tmp_path: Path, monkeypatch
) -> None:
    original = tmp_path / "source.mkv"
    original.write_bytes(b"keep-original")
    finish_calls: list[str] = []

    class FailingStartBackend(_Backend):
        async def start(self, work):
            self.working = work.working
            self.working.write_bytes(b"partial")
            msg = "startup failed after partial output"
            raise RuntimeError(msg)

    backend = FailingStartBackend(tmp_path / "unused.mkv")
    _patch_encode_run_job(monkeypatch, source=original, finish_calls=finish_calls)
    asyncio.run(EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend))
    assert original.read_bytes() == b"keep-original"
    assert not backend.working.exists()
    assert finish_calls == ["failed"]


def test_cancel_before_reservation_does_not_touch_library(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import service as service_module

    original = tmp_path / "source.mkv"
    original.write_bytes(b"keep-original")
    finish_calls: list[str] = []
    gate = threading.Event()
    released = threading.Event()
    real_reserve = service_module._reserve_encode_work

    async def slow_reserve(working):
        gate.set()
        await asyncio.to_thread(released.wait, 5)
        return await real_reserve(working)

    backend = _Backend(tmp_path / "unused.mkv")
    _patch_encode_run_job(monkeypatch, source=original, finish_calls=finish_calls)
    monkeypatch.setattr(service_module, "_reserve_encode_work", slow_reserve)

    async def main() -> None:
        job = asyncio.create_task(
            EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend)
        )
        assert await asyncio.to_thread(gate.wait, 2)
        job.cancel()
        released.set()
        with pytest.raises(asyncio.CancelledError):
            await job

    asyncio.run(main())
    assert original.read_bytes() == b"keep-original"
    assert not _ownership_work_path(original).exists()


def test_cancel_during_backend_start_stops_backend_and_cleans_owned_work(
    tmp_path: Path, monkeypatch
) -> None:
    original = tmp_path / "source.mkv"
    original.write_bytes(b"keep-original")
    finish_calls: list[str] = []
    entered = threading.Event()
    release = threading.Event()

    class SlowStartBackend(_Backend):
        async def start(self, work):
            entered.set()
            await asyncio.to_thread(release.wait, 5)
            return await super().start(work)

    backend = SlowStartBackend(tmp_path / "unused.mkv")
    _patch_encode_run_job(monkeypatch, source=original, finish_calls=finish_calls)

    async def main() -> None:
        job = asyncio.create_task(
            EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend)
        )
        assert await asyncio.to_thread(entered.wait, 2)
        job.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await job

    asyncio.run(main())
    assert original.read_bytes() == b"keep-original"
    assert not _ownership_work_path(original).exists()


def test_exclusive_reservation_race_leaves_competitor_untouched(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import service as service_module

    original = tmp_path / "source.mkv"
    original.write_bytes(b"keep-original")
    work = _ownership_work_path(original)
    finish_calls: list[str] = []
    real_reserve = service_module._reserve_encode_work

    async def racing_reserve(path):
        if not work.exists():
            work.write_bytes(b"competitor")
        return await real_reserve(path)

    backend = _Backend(tmp_path / "unused.mkv")
    _patch_encode_run_job(monkeypatch, source=original, finish_calls=finish_calls)
    monkeypatch.setattr(service_module, "_reserve_encode_work", racing_reserve)
    asyncio.run(EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend))
    assert original.read_bytes() == b"keep-original"
    assert work.read_bytes() == b"competitor"
    assert finish_calls == ["failed"]


def test_cleanup_leaves_replacement_when_work_identity_changed(
    tmp_path: Path,
) -> None:
    from miramedia.encode.service import (
        _EncodeWorkOwnership,
        _unlink_encode_work_if_owned,
    )

    work = tmp_path / "work.mkv"
    work.write_bytes(b"owned-bytes")
    stat = work.stat()
    ownership = _EncodeWorkOwnership(work, stat.st_dev, stat.st_ino)
    # Allocate the replacement while the old inode is still in use.
    replacement = tmp_path / "replacement.mkv"
    replacement.write_bytes(b"replacement-bytes")
    replacement.replace(work)
    _unlink_encode_work_if_owned(ownership)
    assert work.read_bytes() == b"replacement-bytes"


def test_cleanup_unlink_race_leaves_replacement_bytes(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode.service import (
        _EncodeWorkOwnership,
        _unlink_encode_work_if_owned,
    )

    work = tmp_path / "work.mkv"
    work.write_bytes(b"owned-bytes")
    stat = work.stat()
    ownership = _EncodeWorkOwnership(work, stat.st_dev, stat.st_ino)
    hidden = tmp_path / "hidden-owned.mkv"
    real_unlink = os.unlink

    def swap_then_unlink(path: str) -> None:
        owned_path = Path(path)
        owned_path.rename(hidden)
        work.write_bytes(b"replacement-bytes")
        real_unlink(path)

    monkeypatch.setattr(os, "unlink", swap_then_unlink)
    _unlink_encode_work_if_owned(ownership)
    assert hidden.read_bytes() == b"owned-bytes"
    assert not work.exists()


def test_identity_change_before_commit_fails_without_publish(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import service as service_module

    original = tmp_path / "source.mkv"
    original.write_bytes(b"keep-original")
    finish_calls: list[str] = []
    commit_called = {"value": False}

    class ReplacingWaitBackend(_Backend):
        async def wait(self, handle):
            artifact = await super().wait(handle)
            replacement = handle.working_path.with_name("replacement.mkv")
            replacement.write_bytes(b"replaced-before-commit")
            replacement.replace(handle.working_path)
            return artifact

    backend = ReplacingWaitBackend(tmp_path / "unused.mkv")

    async def commit(**_kwargs):
        commit_called["value"] = True
        return original

    _patch_encode_run_job(monkeypatch, source=original, finish_calls=finish_calls)
    monkeypatch.setattr(service_module, "commit_encoded_file", commit)

    asyncio.run(EncodeService(None, backend).run_job(_OWNERSHIP_JOB_ID, backend))
    assert original.read_bytes() == b"keep-original"
    assert _ownership_work_path(original).read_bytes() == b"replaced-before-commit"
    assert not commit_called["value"]
    assert finish_calls == ["failed"]


def test_run_job_never_starts_native_backend_for_protected_hdr(
    tmp_path: Path, monkeypatch
) -> None:
    from contextlib import asynccontextmanager

    from miramedia.encode import repository
    from miramedia.encode import service as service_module

    source = tmp_path / "protected.mkv"
    source.write_bytes(b"protected source")
    info = MediaFileInfo(
        height=2160,
        video_codec="hevc",
        audio_codec="dts",
        container="matroska",
        hdr=True,
        source="mediainfo",
    )
    snapshot = {
        "target_video_codec": "h264",
        "target_audio_codec": "aac",
        "target_container": "mp4",
        "max_height": 1080,
        "reencode_hdr": False,
        "max_concurrent": 1,
        "window_start": "",
        "window_end": "",
        "scan_interval_hours": 24,
        "replace_only_if_smaller": False,
        "crf": 20,
        "preset": "medium",
    }
    state = {"started": False}

    class ProtectedBackend:
        async def is_available(self):
            return True

        async def start(self, _work):
            state["started"] = True
            message = "protected HDR reached backend"
            raise RuntimeError(message)

    async def context(_self, _kind, _file_id):
        return None, tmp_path, ["source"], None, None

    async def resolve(_self, _kind, _file_id, _inventory, _root, _stems):
        return source

    monkeypatch.setattr(
        service_module.database, "SessionLocalBackground", lambda: _Session()
    )
    monkeypatch.setattr(service_module.EncodeService, "_source_context", context)
    monkeypatch.setattr(
        service_module.EncodeService, "_resolve_source_for_job", resolve
    )
    monkeypatch.setattr(service_module, "analyze_async", AsyncMock(return_value=info))
    monkeypatch.setattr(
        service_module,
        "repository_job_snapshot",
        AsyncMock(return_value=("movie", uuid4(), snapshot)),
    )
    monkeypatch.setattr(repository, "finish", AsyncMock())
    monkeypatch.setattr(service_module, "publish_encode_update", lambda _id: None)
    monkeypatch.setattr(
        service_module, "_logical_media_id", AsyncMock(return_value=uuid4())
    )

    @asynccontextmanager
    async def acquired_lock(*_args, **_kwargs):
        yield True

    monkeypatch.setattr(service_module, "media_mutation_lock", acquired_lock)

    asyncio.run(EncodeService(None, ProtectedBackend()).run_job(uuid4()))

    assert not state["started"]


def test_startup_recovery_path_guard_rejects_untrusted_files(
    tmp_path: Path, monkeypatch
) -> None:
    from types import SimpleNamespace

    from miramedia.encode import worker

    library = tmp_path / "library"
    library.mkdir()
    job_id = uuid4()
    source = library / "source.mkv"
    safe = library / f"source.miramedia-encode-{job_id.hex[:8]}.mkv"
    unsafe = tmp_path / f"source.miramedia-encode-{job_id.hex[:8]}.mkv"
    config = SimpleNamespace(
        misc=SimpleNamespace(
            movie_directory=library,
            show_directory=library,
            movie_libraries=[],
            show_libraries=[],
        )
    )
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: config)
    assert worker._is_safe_working_path(job_id, source, safe)
    assert not worker._is_safe_working_path(job_id, source, unsafe)


def test_worker_does_not_claim_outside_schedule_window(monkeypatch) -> None:
    from miramedia.encode import repository, worker

    class Session(_Session):
        pass

    class Backend:
        name = "fake"

    config = SimpleNamespace(
        encode=SimpleNamespace(max_concurrent=1, window_start="", window_end=""),
        misc=SimpleNamespace(timezone="UTC"),
    )
    monkeypatch.setattr(worker.database, "SessionLocalBackground", lambda: Session())
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: config)
    monkeypatch.setattr(worker.EncodeManager, "active", lambda _self: Backend())
    monkeypatch.setattr(
        repository,
        "ensure_queue_state",
        AsyncMock(return_value=SimpleNamespace(paused=False)),
    )
    monkeypatch.setattr(repository, "reclaim_running_local", AsyncMock(return_value=[]))
    monkeypatch.setattr(repository, "requeue_reclaimed", AsyncMock())
    monkeypatch.setattr(worker, "_finish_committed_publish_manifests", AsyncMock())
    monkeypatch.setattr(worker, "in_schedule_window", lambda *_args: False)
    claim = AsyncMock()
    monkeypatch.setattr(worker, "_claim_one", claim)

    async def stop_on_sleep(stop, _seconds):
        stop.set()

    monkeypatch.setattr(worker, "_sleep", stop_on_sleep)
    stop = asyncio.Event()
    asyncio.run(worker.run_encode_worker_loop(stop))
    claim.assert_not_awaited()


@pytest.mark.parametrize(
    ("source_bytes", "replace_only_if_smaller", "expected_status"),
    [(b"original", False, "completed"), (b"tiny", True, "failed")],
)
def test_fake_backend_full_pipeline_and_size_policy(
    tmp_path: Path,
    monkeypatch,
    source_bytes: bytes,
    replace_only_if_smaller: bool,
    expected_status: str,
) -> None:
    from miramedia.encode import repository
    from miramedia.encode import service as service_module

    source = tmp_path / "source.mkv"
    source.write_bytes(source_bytes)
    sidecar = tmp_path / "source.en.srt"
    sidecar.write_text("subtitle")
    backend = _Backend(tmp_path / "unused.mkv")
    calls: list[str] = []
    info = MediaFileInfo(
        height=1080,
        video_codec="h264",
        audio_codec="aac",
        container="matroska",
        duration_s=10,
        source="mediainfo",
    )

    async def context(_self, _kind, _file_id):
        return None, tmp_path, ["source"], None, None

    async def resolve(_self, _kind, _file_id, _inventory, _root, _stems):
        return source

    async def analyze(path):
        return info if path == source else _encoded(info)

    async def commit(**kwargs):
        calls.append("commit")
        kwargs["working"].replace(source)
        calls.append("completed")
        return source

    async def finish(_db, _id, *, status, **_kwargs):
        calls.append(status)

    monkeypatch.setattr(
        service_module.database, "SessionLocalBackground", lambda: _Session()
    )
    monkeypatch.setattr(service_module.EncodeService, "_source_context", context)
    monkeypatch.setattr(
        service_module.EncodeService, "_resolve_source_for_job", resolve
    )
    monkeypatch.setattr(service_module, "analyze_async", analyze)
    monkeypatch.setattr(service_module, "commit_encoded_file", commit)
    monkeypatch.setattr(
        service_module,
        "repository_job_snapshot",
        AsyncMock(
            return_value=(
                "movie",
                uuid4(),
                {
                    "target_video_codec": "h265",
                    "target_audio_codec": "aac",
                    "target_container": "mkv",
                    "max_height": 0,
                    "reencode_hdr": False,
                    "max_concurrent": 1,
                    "window_start": "",
                    "window_end": "",
                    "scan_interval_hours": 24,
                    "replace_only_if_smaller": replace_only_if_smaller,
                    "crf": 20,
                    "preset": "medium",
                },
            )
        ),
    )
    monkeypatch.setattr(repository, "set_progress", AsyncMock())
    monkeypatch.setattr(
        repository, "job_cancel_requested", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(repository, "finish", finish)
    monkeypatch.setattr(service_module, "publish_encode_update", lambda _id: None)
    monkeypatch.setattr(
        service_module, "_logical_media_id", AsyncMock(return_value=uuid4())
    )

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def acquired_lock(*_args, **_kwargs):
        yield True

    monkeypatch.setattr(service_module, "media_mutation_lock", acquired_lock)

    asyncio.run(EncodeService(None, backend).run_job(uuid4(), backend))
    assert source.read_bytes() == (
        b"partial" if expected_status == "completed" else source_bytes
    )
    assert sidecar.read_text() == "subtitle"
    assert calls == (
        ["commit", "completed"] if expected_status == "completed" else ["failed"]
    )


def test_cancel_during_finalization_holds_title_lock(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import repository
    from miramedia.encode import service as service_module

    source = tmp_path / "source.mkv"
    source.write_bytes(b"original-video")
    sidecar = tmp_path / "source.en.srt"
    sidecar.write_text("subtitle")
    encoded = tmp_path / "encoded.mkv"
    backend = _Backend(tmp_path / "unused.mkv")
    calls: list[str] = []
    entered = threading.Event()
    release = threading.Event()
    lock_state = {"held": False, "released_early": False}
    info = MediaFileInfo(
        height=1080,
        video_codec="h264",
        audio_codec="aac",
        container="matroska",
        duration_s=10,
        source="mediainfo",
    )

    async def context(_self, _kind, _file_id):
        return None, tmp_path, ["source"], None, None

    async def resolve(_self, _kind, _file_id, _inventory, _root, _stems):
        return source

    async def analyze(path):
        return info if path == source else _encoded(info)

    async def commit(**kwargs):
        kwargs["working"].replace(encoded)
        calls.append("completed")
        return encoded

    async def finish(_db, _id, *, status, **_kwargs):
        calls.append(status)

    def blocked_finalize(**_kwargs):
        entered.set()
        if not release.wait(timeout=5):
            msg = "finalization barrier timed out"
            raise TimeoutError(msg)
        if not lock_state["held"]:
            lock_state["released_early"] = True

    @asynccontextmanager
    async def title_lock(*_args, **_kwargs):
        lock_state["held"] = True
        try:
            yield True
        finally:
            lock_state["held"] = False

    monkeypatch.setattr(
        service_module.database, "SessionLocalBackground", lambda: _Session()
    )
    monkeypatch.setattr(service_module.EncodeService, "_source_context", context)
    monkeypatch.setattr(
        service_module.EncodeService, "_resolve_source_for_job", resolve
    )
    monkeypatch.setattr(service_module, "analyze_async", analyze)
    monkeypatch.setattr(service_module, "commit_encoded_file", commit)
    monkeypatch.setattr(service_module, "finalize_published_file", blocked_finalize)
    monkeypatch.setattr(
        service_module,
        "repository_job_snapshot",
        AsyncMock(
            return_value=(
                "movie",
                uuid4(),
                {
                    "target_video_codec": "h265",
                    "target_audio_codec": "aac",
                    "target_container": "mkv",
                    "max_height": 0,
                    "reencode_hdr": False,
                    "max_concurrent": 1,
                    "window_start": "",
                    "window_end": "",
                    "scan_interval_hours": 24,
                    "replace_only_if_smaller": False,
                    "crf": 20,
                    "preset": "medium",
                },
            )
        ),
    )
    monkeypatch.setattr(repository, "set_progress", AsyncMock())
    monkeypatch.setattr(
        repository, "job_cancel_requested", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(repository, "finish", finish)
    monkeypatch.setattr(service_module, "publish_encode_update", lambda _id: None)
    monkeypatch.setattr(
        service_module, "_logical_media_id", AsyncMock(return_value=uuid4())
    )
    monkeypatch.setattr(service_module, "media_mutation_lock", title_lock)

    async def main() -> None:
        job = asyncio.create_task(
            EncodeService(None, backend).run_job(uuid4(), backend)
        )
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            assert lock_state["held"]
            job.cancel()
            await asyncio.sleep(0)
            job.cancel()
            for _yield in range(8):
                await asyncio.sleep(0)
            assert lock_state["held"]
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(job, timeout=5)
        finally:
            release.set()
            if not job.done():
                job.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(job, timeout=5)

    asyncio.run(main())
    assert not lock_state["held"]
    assert not lock_state["released_early"]
    assert encoded.read_bytes() == b"partial"
    assert source.read_bytes() == b"original-video"
    assert sidecar.read_text() == "subtitle"
    assert calls == ["completed"]


def test_uncertain_publication_commit_preserves_job_state(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import service as service_module
    from miramedia.encode.commit import UncertainPublicationCommitError

    source = tmp_path / "source.mkv"
    source.write_bytes(b"original")
    finish_calls: list[str] = []

    async def commit(**_kwargs):
        msg = "synthetic publication acknowledgement loss"
        raise UncertainPublicationCommitError(msg)

    _patch_encode_run_job(monkeypatch, source=source, finish_calls=finish_calls)
    monkeypatch.setattr(service_module, "commit_encoded_file", commit)

    asyncio.run(
        EncodeService(None, _Backend(tmp_path / "unused.mkv")).run_job(
            _OWNERSHIP_JOB_ID
        )
    )
    assert finish_calls == []
    assert source.read_bytes() == b"original"


def test_confirmed_publication_session_exit_does_not_mark_failed(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import service as service_module
    from miramedia.encode.commit import apply_on_disk

    source = tmp_path / "source.mkv"
    sidecar = tmp_path / "source.en.srt"
    dest = tmp_path / "source.h264.mp4"
    source.write_bytes(b"library-original")
    sidecar.write_text("subtitle-track")
    backup = source.with_name(f".{source.name}.encode-{_OWNERSHIP_JOB_ID.hex}.backup")
    manifest = tmp_path / f".miramedia-encode-{_OWNERSHIP_JOB_ID.hex}.json"
    finish_calls: list[str] = []
    preserved: dict[str, bytes | str] = {}

    async def commit(db, **kwargs):
        kwargs["working"].write_bytes(b"published-bytes")
        apply_on_disk(
            source=source,
            working=kwargs["working"],
            dest=dest,
            job_id=_OWNERSHIP_JOB_ID,
        )
        preserved["dest"] = dest.read_bytes()
        preserved["backup"] = backup.read_bytes()
        preserved["manifest"] = manifest.read_text()
        preserved["source"] = source.read_bytes()
        preserved["sidecar"] = (tmp_path / "source.h264.en.srt").read_text()
        db.fail_on_exit = True
        return dest

    _patch_encode_run_job(monkeypatch, source=source, finish_calls=finish_calls)
    monkeypatch.setattr(service_module, "commit_encoded_file", commit)
    monkeypatch.setattr(
        service_module,
        "finalize_published_file",
        lambda **_kwargs: None,
    )

    asyncio.run(
        EncodeService(None, _Backend(tmp_path / "unused.mkv")).run_job(
            _OWNERSHIP_JOB_ID
        )
    )
    assert "failed" not in finish_calls
    assert dest.read_bytes() == preserved["dest"]
    assert backup.read_bytes() == preserved["backup"]
    assert manifest.read_text() == preserved["manifest"]
    assert source.read_bytes() == preserved["source"]
    assert (tmp_path / "source.h264.en.srt").read_text() == preserved["sidecar"]


def test_uncertain_publication_masked_by_session_exit_preserves_job_state(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import service as service_module
    from miramedia.encode.commit import UncertainPublicationCommitError, apply_on_disk

    source = tmp_path / "source.mkv"
    sidecar = tmp_path / "source.en.srt"
    dest = tmp_path / "source.h264.mp4"
    source.write_bytes(b"library-original")
    sidecar.write_text("subtitle-track")
    backup = source.with_name(f".{source.name}.encode-{_OWNERSHIP_JOB_ID.hex}.backup")
    manifest = tmp_path / f".miramedia-encode-{_OWNERSHIP_JOB_ID.hex}.json"
    finish_calls: list[str] = []
    preserved: dict[str, bytes | str] = {}

    async def commit(db, **kwargs):
        kwargs["working"].write_bytes(b"published-bytes")
        apply_on_disk(
            source=source,
            working=kwargs["working"],
            dest=dest,
            job_id=_OWNERSHIP_JOB_ID,
        )
        preserved["dest"] = dest.read_bytes()
        preserved["backup"] = backup.read_bytes()
        preserved["manifest"] = manifest.read_text()
        preserved["source"] = source.read_bytes()
        preserved["sidecar"] = (tmp_path / "source.h264.en.srt").read_text()
        db.fail_on_exit = True
        msg = "synthetic publication acknowledgement loss"
        raise UncertainPublicationCommitError(msg)

    _patch_encode_run_job(monkeypatch, source=source, finish_calls=finish_calls)
    monkeypatch.setattr(service_module, "commit_encoded_file", commit)

    asyncio.run(
        EncodeService(None, _Backend(tmp_path / "unused.mkv")).run_job(
            _OWNERSHIP_JOB_ID
        )
    )
    assert "failed" not in finish_calls
    assert dest.read_bytes() == preserved["dest"]
    assert backup.read_bytes() == preserved["backup"]
    assert manifest.read_text() == preserved["manifest"]
    assert source.read_bytes() == preserved["source"]
    assert (tmp_path / "source.h264.en.srt").read_text() == preserved["sidecar"]


def test_session_exit_before_publication_still_marks_failed(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode import service as service_module

    source = tmp_path / "source.mkv"
    source.write_bytes(b"original")
    finish_calls: list[str] = []

    async def context(_self, _kind, _file_id):
        _self.db.fail_on_exit = True
        _self.db.transaction_open = True
        return None, source.parent, [source.stem], None, None

    _patch_encode_run_job(monkeypatch, source=source, finish_calls=finish_calls)
    monkeypatch.setattr(service_module.EncodeService, "_source_context", context)

    asyncio.run(
        EncodeService(None, _Backend(tmp_path / "unused.mkv")).run_job(
            _OWNERSHIP_JOB_ID
        )
    )
    assert finish_calls == ["failed"]


class _LockTimeoutError(Exception):
    sqlstate = "55P03"


def _lock_timeout() -> DBAPIError:
    return DBAPIError("SELECT pg_advisory_lock($1)", None, _LockTimeoutError())


class _JobSession(_Session):
    """Serve one job row to the real queue repository."""

    def __init__(self, job: SimpleNamespace, failures: list[Exception]):
        super().__init__()
        self.job = job
        self.failures = failures

    async def scalars(self, _query):
        if self.failures:
            raise self.failures.pop()
        return SimpleNamespace(
            all=lambda: [self.job] if self.job.status == "running" else []
        )


@pytest.mark.parametrize(
    ("cancel_requested", "write_failures", "status"),
    [(False, 0, "pending"), (True, 0, "cancelled"), (False, 2, "pending")],
)
def test_failed_lock_wait_returns_the_job_to_the_queue_after_a_pause(
    monkeypatch, cancel_requested: bool, write_failures: int, status: str
) -> None:
    from miramedia.encode import service as service_module

    job = SimpleNamespace(
        id=uuid4(),
        status="running",
        cancel_requested=cancel_requested,
        finished_at=None,
        claim_token=uuid4(),
        working_path=None,
        progress_pct=0,
    )
    failures: list[Exception] = [_lock_timeout() for _ in range(write_failures)]
    monkeypatch.setattr(
        service_module.database,
        "SessionLocalBackground",
        lambda: _JobSession(job, failures),
    )
    monkeypatch.setattr(
        service_module,
        "repository_job_snapshot",
        AsyncMock(return_value=("movie", uuid4(), {})),
    )
    monkeypatch.setattr(
        service_module, "_logical_media_id", AsyncMock(return_value=uuid4())
    )
    monkeypatch.setattr(service_module, "publish_encode_update", lambda _id: None)
    monkeypatch.setattr(service_module, "LOCK_RETRY_PAUSE_SECONDS", 0.05, raising=False)

    async def run() -> None:
        refused = asyncio.Event()

        @asynccontextmanager
        async def busy_lock(*_args, **_kwargs):
            refused.set()
            raise _lock_timeout()
            yield

        monkeypatch.setattr(service_module, "media_mutation_lock", busy_lock)
        task = asyncio.create_task(EncodeService(None).run_job(job.id))
        await refused.wait()
        await asyncio.sleep(0)
        # The worker claims a pending job at once, so the pause comes first.
        assert job.status == "running"
        async with asyncio.timeout(5):
            await task

    asyncio.run(run())
    assert job.status == status


def test_error_after_the_lock_does_not_requeue_the_job(monkeypatch) -> None:
    from miramedia.encode import service as service_module

    requeue = AsyncMock()
    monkeypatch.setattr(service_module.repository, "requeue_reclaimed", requeue)
    monkeypatch.setattr(service_module, "LOCK_RETRY_PAUSE_SECONDS", 0)
    monkeypatch.setattr(service_module.database, "SessionLocalBackground", _Session)
    monkeypatch.setattr(service_module, "publish_encode_update", lambda _id: None)
    monkeypatch.setattr(
        service_module,
        "repository_job_snapshot",
        AsyncMock(return_value=("movie", uuid4(), {})),
    )
    monkeypatch.setattr(
        service_module, "_logical_media_id", AsyncMock(return_value=uuid4())
    )
    monkeypatch.setattr(
        EncodeService, "_run_job_locked", AsyncMock(side_effect=_lock_timeout())
    )

    @asynccontextmanager
    async def free_lock(*_args, **_kwargs):
        yield True

    monkeypatch.setattr(service_module, "media_mutation_lock", free_lock)
    with pytest.raises(DBAPIError):
        asyncio.run(EncodeService(None).run_job(uuid4()))
    # A published file can wait for startup recovery. It must not run again.
    requeue.assert_not_awaited()
