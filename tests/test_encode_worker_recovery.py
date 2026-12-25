from __future__ import annotations

import asyncio
import json
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError

from miramedia.encode import worker


def test_recovery_holds_title_lock_and_leaves_uncertain_job_running(
    tmp_path: Path, monkeypatch
) -> None:
    job_id, file_id, media_id = uuid4(), uuid4(), uuid4()
    source = tmp_path / "Movie.mkv"
    working = tmp_path / f"Movie.miramedia-encode-{job_id.hex[:8]}.mkv"
    source.write_bytes(b"source")
    working.write_bytes(b"partial")
    config = SimpleNamespace(
        misc=SimpleNamespace(
            movie_directory=tmp_path,
            show_directory=tmp_path,
            movie_libraries=[],
            show_libraries=[],
        )
    )
    state = {"locked": False, "restore_called": False}
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: config)
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(media_id))
    monkeypatch.setattr(worker.EncodeService, "_resolve_source", _async_value(source))

    @asynccontextmanager
    async def title_lock(kind, locked_media_id, *, wait=False):
        assert (kind, locked_media_id, wait) == ("movie", media_id, True)
        state["locked"] = True
        try:
            yield True
        finally:
            state["locked"] = False

    def fail_recovery(*_args, **_kwargs):
        assert state["locked"]
        state["restore_called"] = True
        raise ValueError

    monkeypatch.setattr(worker, "media_mutation_lock", title_lock)
    monkeypatch.setattr(worker, "recover_interrupted_publish", fail_recovery)
    recovered = asyncio.run(
        worker._recover_leftovers(
            [(job_id, "movie", file_id, str(source), str(working))]
        )
    )

    assert recovered == []
    assert state["restore_called"]
    assert not state["locked"]
    assert source.read_bytes() == b"source"
    assert working.read_bytes() == b"partial"


def test_pathless_claim_recovery_requeues_only_local_native_jobs(monkeypatch) -> None:
    from miramedia.encode import repository

    pending = _job(cancel_requested=False)
    cancelled = _job(cancel_requested=True)
    external = _job(cancel_requested=False, executor="external", external_ref="abc")
    selected = [pending, cancelled]

    class Result:
        def all(self):
            return selected

    class Session:
        async def scalars(self, query):
            sql = str(query.compile(dialect=postgresql.dialect()))
            assert "encode_job.executor =" in sql
            assert "encode_job.external_ref IS NULL" in sql
            return Result()

    db = Session()
    leftovers = asyncio.run(repository.reclaim_running_local(db))
    assert {row[0] for row in leftovers} == {pending.id, cancelled.id}
    assert external.status == "running"

    monkeypatch.setattr(
        worker,
        "_logical_media_id",
        lambda *_args: (_ for _ in ()).throw(AssertionError("must not resolve")),
    )
    recovered = asyncio.run(worker._recover_leftovers(leftovers))
    assert set(recovered) == {pending.id, cancelled.id}

    asyncio.run(repository.requeue_reclaimed(db, recovered))
    assert pending.status == "pending"
    assert cancelled.status == "cancelled"
    assert external.status == "running"


def _job(*, cancel_requested: bool, executor: str = "native", external_ref=None):
    return SimpleNamespace(
        id=uuid4(),
        kind="movie",
        file_id=uuid4(),
        source_path=None,
        working_path=None,
        status="running",
        executor=executor,
        external_ref=external_ref,
        cancel_requested=cancel_requested,
        finished_at=None,
        claim_token=uuid4(),
        progress_pct=35,
    )


def _async_value(value):
    async def get_value(*_args, **_kwargs):
        return value

    return get_value


def _recovery_config(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        misc=SimpleNamespace(
            movie_directory=tmp_path,
            show_directory=tmp_path,
            movie_libraries=[],
            show_libraries=[],
        )
    )


def _install_title_lock(monkeypatch, media_id: UUID) -> dict[str, bool]:
    state = {"locked": False}

    @asynccontextmanager
    async def title_lock(kind, locked_media_id, *, wait=False):
        assert (kind, locked_media_id, wait) == ("movie", media_id, True)
        state["locked"] = True
        try:
            yield True
        finally:
            state["locked"] = False

    monkeypatch.setattr(worker, "media_mutation_lock", title_lock)
    return state


def test_recovery_holds_lock_when_restore_cancelled(
    tmp_path: Path, monkeypatch
) -> None:
    job_id, file_id, media_id = uuid4(), uuid4(), uuid4()
    source = tmp_path / "Movie.mkv"
    working = tmp_path / f"Movie.miramedia-encode-{job_id.hex[:8]}.mkv"
    source.write_bytes(b"source")
    working.write_bytes(b"partial")
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(media_id))
    monkeypatch.setattr(worker.EncodeService, "_resolve_source", _async_value(source))
    lock_state = _install_title_lock(monkeypatch, media_id)
    entered = threading.Event()
    release = threading.Event()

    def blocked_restore(*_args, **_kwargs) -> None:
        assert lock_state["locked"]
        entered.set()
        assert release.wait(timeout=5.0)

    monkeypatch.setattr(worker, "recover_interrupted_publish", blocked_restore)

    async def run() -> None:
        recovery = asyncio.create_task(
            worker._recover_leftovers(
                [(job_id, "movie", file_id, str(source), str(working))]
            )
        )
        assert await asyncio.to_thread(entered.wait, timeout=5.0)
        recovery.cancel()
        await asyncio.sleep(0)
        assert lock_state["locked"]
        assert not recovery.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await recovery
        assert not lock_state["locked"]

    asyncio.run(run())
    assert working.read_bytes() == b"partial"


def test_recovery_holds_lock_when_restore_cancelled_twice(
    tmp_path: Path, monkeypatch
) -> None:
    job_id, file_id, media_id = uuid4(), uuid4(), uuid4()
    source = tmp_path / "Movie.mkv"
    working = tmp_path / f"Movie.miramedia-encode-{job_id.hex[:8]}.mkv"
    source.write_bytes(b"source")
    working.write_bytes(b"partial")
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(media_id))
    monkeypatch.setattr(worker.EncodeService, "_resolve_source", _async_value(source))
    lock_state = _install_title_lock(monkeypatch, media_id)
    entered = threading.Event()
    release = threading.Event()

    def blocked_restore(*_args, **_kwargs) -> None:
        entered.set()
        assert release.wait(timeout=5.0)

    monkeypatch.setattr(worker, "recover_interrupted_publish", blocked_restore)

    async def run() -> None:
        recovery = asyncio.create_task(
            worker._recover_leftovers(
                [(job_id, "movie", file_id, str(source), str(working))]
            )
        )
        assert await asyncio.to_thread(entered.wait, timeout=5.0)
        recovery.cancel()
        await asyncio.sleep(0)
        recovery.cancel()
        await asyncio.sleep(0)
        assert lock_state["locked"]
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await recovery

    asyncio.run(run())


def test_recovery_holds_lock_when_unlink_cancelled(tmp_path: Path, monkeypatch) -> None:
    job_id, file_id, media_id = uuid4(), uuid4(), uuid4()
    source = tmp_path / "Movie.mkv"
    working = tmp_path / f"Movie.miramedia-encode-{job_id.hex[:8]}.mkv"
    other = tmp_path / "other.bin"
    source.write_bytes(b"source")
    working.write_bytes(b"partial")
    other.write_bytes(b"keep")
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(media_id))
    monkeypatch.setattr(worker.EncodeService, "_resolve_source", _async_value(source))
    lock_state = _install_title_lock(monkeypatch, media_id)
    entered = threading.Event()
    release = threading.Event()
    original_unlink = Path.unlink

    def slow_unlink(self: Path, missing_ok: bool = False) -> None:
        if self == working:
            assert lock_state["locked"]
            entered.set()
            assert release.wait(timeout=5.0)
        original_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", slow_unlink)
    monkeypatch.setattr(worker, "recover_interrupted_publish", lambda **_kwargs: None)

    async def run() -> None:
        recovery = asyncio.create_task(
            worker._recover_leftovers(
                [(job_id, "movie", file_id, str(source), str(working))]
            )
        )
        assert await asyncio.to_thread(entered.wait, timeout=5.0)
        recovery.cancel()
        await asyncio.sleep(0)
        assert lock_state["locked"]
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await recovery

    asyncio.run(run())
    assert other.read_bytes() == b"keep"


def test_recovery_cancel_during_restore_with_disk_error_does_not_requeue(
    tmp_path: Path, monkeypatch
) -> None:
    job_id, file_id, media_id = uuid4(), uuid4(), uuid4()
    source = tmp_path / "Movie.mkv"
    working = tmp_path / f"Movie.miramedia-encode-{job_id.hex[:8]}.mkv"
    source.write_bytes(b"source")
    working.write_bytes(b"partial")
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(media_id))
    monkeypatch.setattr(worker.EncodeService, "_resolve_source", _async_value(source))
    _install_title_lock(monkeypatch, media_id)
    entered = threading.Event()
    release = threading.Event()

    def fail_after_block(*_args, **_kwargs) -> None:
        entered.set()
        assert release.wait(timeout=5.0)
        msg = "restore failed"
        raise OSError(msg)

    monkeypatch.setattr(worker, "recover_interrupted_publish", fail_after_block)

    async def run() -> None:
        recovery = asyncio.create_task(
            worker._recover_leftovers(
                [(job_id, "movie", file_id, str(source), str(working))]
            )
        )
        assert await asyncio.to_thread(entered.wait, timeout=5.0)
        recovery.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError) as exc_info:
            await recovery
        assert isinstance(exc_info.value.__cause__, OSError)

    asyncio.run(run())
    assert source.read_bytes() == b"source"
    assert working.read_bytes() == b"partial"


def test_recovery_success_removes_working_file(tmp_path: Path, monkeypatch) -> None:
    job_id, file_id, media_id = uuid4(), uuid4(), uuid4()
    source = tmp_path / "Movie.mkv"
    working = tmp_path / f"Movie.miramedia-encode-{job_id.hex[:8]}.mkv"
    source.write_bytes(b"source")
    working.write_bytes(b"partial")
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(media_id))
    monkeypatch.setattr(worker.EncodeService, "_resolve_source", _async_value(source))
    _install_title_lock(monkeypatch, media_id)
    monkeypatch.setattr(worker, "recover_interrupted_publish", lambda **_kwargs: None)

    recovered = asyncio.run(
        worker._recover_leftovers(
            [(job_id, "movie", file_id, str(source), str(working))]
        )
    )

    assert recovered == [job_id]
    assert not working.exists()
    assert source.read_bytes() == b"source"


def test_committed_manifest_finalization_holds_lock_when_cancelled(
    tmp_path: Path, monkeypatch
) -> None:
    job_id, file_id, media_id = uuid4(), uuid4(), uuid4()
    source = tmp_path / "Film.mkv"
    dest = tmp_path / "Film.h264.mp4"
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    manifest = tmp_path / f".miramedia-encode-{job_id.hex}.json"
    source.write_bytes(b"original")
    dest.write_bytes(b"encoded")
    backup.write_bytes(b"original")
    manifest.write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(dest),
                "backup": str(backup),
                "sidecars": [],
            }
        )
    )
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(media_id))
    lock_state = _install_title_lock(monkeypatch, media_id)
    entered = threading.Event()
    release = threading.Event()

    async def completed_info(requested_job_id: UUID):
        if requested_job_id == job_id:
            return str(source), "movie", file_id, dest
        return None

    monkeypatch.setattr(worker, "_completed_publish_info", completed_info)

    def blocked_finalize(*_args, **_kwargs) -> None:
        assert lock_state["locked"]
        entered.set()
        assert release.wait(timeout=5.0)

    monkeypatch.setattr(worker, "finalize_published_file", blocked_finalize)

    async def run() -> None:
        finalizer = asyncio.create_task(worker._finish_committed_publish_manifests())
        assert await asyncio.to_thread(entered.wait, timeout=5.0)
        finalizer.cancel()
        await asyncio.sleep(0)
        assert lock_state["locked"]
        assert not finalizer.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await finalizer
        assert not lock_state["locked"]

    asyncio.run(run())
    assert source.read_bytes() == b"original"
    assert dest.read_bytes() == b"encoded"


def test_running_job_recovery_is_idempotent(tmp_path: Path, monkeypatch) -> None:
    from miramedia.encode.commit import apply_on_disk

    job_id, file_id, media_id = uuid4(), uuid4(), uuid4()
    source = tmp_path / "Movie.mkv"
    dest = tmp_path / "Movie.h264.mp4"
    working = tmp_path / f"Movie.miramedia-encode-{job_id.hex[:8]}.mkv"
    sidecar = tmp_path / "Movie.en.srt"
    source.write_bytes(b"library-source")
    working.write_bytes(b"encoded-output")
    sidecar.write_text("subtitle-en")
    apply_on_disk(source=source, working=working, dest=dest, job_id=job_id)
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    manifest = tmp_path / f".miramedia-encode-{job_id.hex}.json"
    renamed_sidecar = tmp_path / "Movie.h264.en.srt"
    assert dest.read_bytes() == b"encoded-output"
    assert backup.read_bytes() == b"library-source"
    assert manifest.is_file()
    assert renamed_sidecar.read_text() == "subtitle-en"
    assert not sidecar.exists()

    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(media_id))
    monkeypatch.setattr(worker.EncodeService, "_resolve_source", _async_value(source))
    _install_title_lock(monkeypatch, media_id)

    leftover = (job_id, "movie", file_id, str(source), str(working))
    first = asyncio.run(worker._recover_leftovers([leftover]))
    second = asyncio.run(worker._recover_leftovers([leftover]))

    assert first == second == [job_id]
    assert source.read_bytes() == b"library-source"
    assert sidecar.read_text() == "subtitle-en"
    assert not dest.exists()
    assert not backup.exists()
    assert not manifest.exists()
    assert not working.exists()


def test_completed_manifest_finalization_is_idempotent(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia.encode.commit import finalize_published_file

    job_id, file_id, media_id = uuid4(), uuid4(), uuid4()
    source = tmp_path / "Film.mkv"
    dest = tmp_path / "Film.h264.mp4"
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    manifest = tmp_path / f".miramedia-encode-{job_id.hex}.json"
    source.write_bytes(b"original")
    dest.write_bytes(b"encoded")
    backup.write_bytes(b"original")
    manifest.write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(dest),
                "backup": str(backup),
                "sidecars": [],
            }
        )
    )
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(media_id))
    _install_title_lock(monkeypatch, media_id)
    monkeypatch.setattr(worker, "finalize_published_file", finalize_published_file)

    async def completed_info(requested_job_id: UUID):
        if requested_job_id == job_id:
            return str(source), "movie", file_id, dest
        return None

    monkeypatch.setattr(worker, "_completed_publish_info", completed_info)

    asyncio.run(worker._finish_committed_publish_manifests())
    asyncio.run(worker._finish_committed_publish_manifests())

    assert dest.read_bytes() == b"encoded"
    assert not backup.exists()
    assert not manifest.exists()
    assert not source.exists()


_ENCODE_MANIFEST_GLOB = ".miramedia-encode-*.json"


def _install_offloop_rglob(
    monkeypatch,
    *,
    loop_thread: int,
    inner,
):
    original_rglob = Path.rglob

    def offloop_rglob(self: Path, pattern: str):
        if pattern != _ENCODE_MANIFEST_GLOB:
            return original_rglob(self, pattern)

        def gen():
            assert threading.get_ident() != loop_thread
            yield from inner(self)

        return gen()

    monkeypatch.setattr(Path, "rglob", offloop_rglob)


def test_enumeration_empty_root_advances_off_event_loop(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    loop_thread = threading.get_ident()

    def empty(_root: Path):
        return iter(())

    _install_offloop_rglob(monkeypatch, loop_thread=loop_thread, inner=empty)
    asyncio.run(worker._finish_committed_publish_manifests())


def test_enumeration_with_manifest_advances_off_event_loop(
    tmp_path: Path, monkeypatch
) -> None:
    job_id = uuid4()
    manifest = tmp_path / f".miramedia-encode-{job_id.hex}.json"
    manifest.write_text("{}")
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    loop_thread = threading.get_ident()

    def inner(_root: Path):
        yield manifest

    _install_offloop_rglob(monkeypatch, loop_thread=loop_thread, inner=inner)
    monkeypatch.setattr(worker, "_completed_publish_info", _async_value(None))
    asyncio.run(worker._finish_committed_publish_manifests())


def test_enumeration_allows_event_loop_progress_during_scan(
    tmp_path: Path, monkeypatch
) -> None:
    job_id = uuid4()
    manifest = tmp_path / f".miramedia-encode-{job_id.hex}.json"
    manifest.write_text("{}")
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    loop_thread = threading.get_ident()
    entered = threading.Event()
    release = threading.Event()
    sibling_ran = asyncio.Event()

    def inner(_root: Path):
        entered.set()
        assert release.wait(timeout=5.0)
        yield manifest

    _install_offloop_rglob(monkeypatch, loop_thread=loop_thread, inner=inner)
    monkeypatch.setattr(worker, "_completed_publish_info", _async_value(None))

    async def run() -> None:
        async def sibling() -> None:
            if not await asyncio.to_thread(entered.wait, timeout=5.0):
                msg = "enumeration never blocked in worker thread"
                raise TimeoutError(msg)
            sibling_ran.set()

        scan = asyncio.create_task(worker._finish_committed_publish_manifests())
        helper = asyncio.create_task(sibling())
        try:
            await asyncio.wait_for(sibling_ran.wait(), timeout=5.0)
            release.set()
            await asyncio.gather(scan, helper)
        finally:
            release.set()
            if not helper.done():
                helper.cancel()
            await asyncio.gather(scan, helper, return_exceptions=True)

    asyncio.run(run())


def test_enumeration_buffers_at_most_one_batch_before_processing(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    loop_thread = threading.get_ident()
    processing_started = threading.Event()
    advance_count = 0
    fake_paths = [tmp_path / f".miramedia-encode-{uuid4().hex}.json" for _ in range(40)]
    index = 0

    def inner(_root: Path):
        nonlocal advance_count, index
        while index < len(fake_paths):
            advance_count += 1
            if advance_count > 32 and not processing_started.is_set():
                msg = "more than one batch buffered before processing began"
                raise AssertionError(msg)
            path = fake_paths[index]
            index += 1
            yield path

    _install_offloop_rglob(monkeypatch, loop_thread=loop_thread, inner=inner)

    async def completed_info(_job_id: UUID):
        processing_started.set()

    monkeypatch.setattr(worker, "_completed_publish_info", completed_info)
    asyncio.run(worker._finish_committed_publish_manifests())
    assert processing_started.is_set()
    assert index == 40


def test_enumeration_empty_library_skips_database(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    loop_thread = threading.get_ident()
    _install_offloop_rglob(
        monkeypatch, loop_thread=loop_thread, inner=lambda _r: iter(())
    )

    async def fail_db(*_args, **_kwargs):
        msg = "database must not be queried for empty libraries"
        raise AssertionError(msg)

    monkeypatch.setattr(worker, "_completed_publish_info", fail_db)
    asyncio.run(worker._finish_committed_publish_manifests())


def test_enumeration_duplicate_roots_scan_once(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    loop_thread = threading.get_ident()
    scan_starts = 0

    def inner(_root: Path):
        nonlocal scan_starts
        scan_starts += 1
        return iter(())

    _install_offloop_rglob(monkeypatch, loop_thread=loop_thread, inner=inner)
    asyncio.run(worker._finish_committed_publish_manifests())
    assert scan_starts == 1


def test_enumeration_cancel_during_inflight_batch_closes_iterator(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    loop_thread = threading.get_ident()
    entered = threading.Event()
    release = threading.Event()
    finalize_calls: list[UUID] = []
    iterator_close_calls = 0
    batch_calls = 0
    fake_paths = [tmp_path / f".miramedia-encode-{uuid4().hex}.json" for _ in range(40)]
    index = 0
    original_collect = worker._collect_encode_manifest_batch
    original_close = worker._close_encode_manifest_iterator

    def counting_collect(*args, **kwargs):
        nonlocal batch_calls
        batch_calls += 1
        return original_collect(*args, **kwargs)

    def tracking_close(iterator: object) -> None:
        nonlocal iterator_close_calls
        iterator_close_calls += 1
        original_close(iterator)

    monkeypatch.setattr(worker, "_collect_encode_manifest_batch", counting_collect)
    monkeypatch.setattr(worker, "_close_encode_manifest_iterator", tracking_close)

    def inner(_root: Path):
        nonlocal index
        try:
            entered.set()
            if not release.wait(timeout=5.0):
                msg = "enumeration barrier timed out"
                raise TimeoutError(msg)
            while index < len(fake_paths):
                yield fake_paths[index]
                index += 1
        finally:
            release.set()

    _install_offloop_rglob(monkeypatch, loop_thread=loop_thread, inner=inner)

    async def completed_info(_job_id: UUID):
        return str(tmp_path / "Film.mkv"), "movie", uuid4(), tmp_path / "out.mp4"

    monkeypatch.setattr(worker, "_completed_publish_info", completed_info)
    monkeypatch.setattr(worker, "_logical_media_id", _async_value(uuid4()))
    monkeypatch.setattr(
        worker,
        "finalize_published_file",
        lambda **_kwargs: finalize_calls.append(uuid4()),
    )

    async def run() -> None:
        scan = asyncio.create_task(worker._finish_committed_publish_manifests())
        try:
            assert await asyncio.to_thread(entered.wait, timeout=5.0)
            assert not scan.done()
            scan.cancel()
            await asyncio.sleep(0)
            scan.cancel()
            assert not scan.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await scan
        finally:
            release.set()

    asyncio.run(run())
    assert finalize_calls == []
    assert batch_calls == 1
    assert iterator_close_calls >= 1


def test_enumeration_error_propagates(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    loop_thread = threading.get_ident()
    original_rglob = Path.rglob
    manifest = tmp_path / f".miramedia-encode-{uuid4().hex}.json"
    finalize_calls: list[UUID] = []

    def failing_rglob(self: Path, pattern: str):
        if pattern != _ENCODE_MANIFEST_GLOB:
            return original_rglob(self, pattern)

        def gen():
            assert threading.get_ident() != loop_thread
            yield manifest
            msg = "enumeration failed"
            raise OSError(msg)

        return gen()

    monkeypatch.setattr(Path, "rglob", failing_rglob)
    monkeypatch.setattr(
        worker,
        "finalize_published_file",
        lambda **_kwargs: finalize_calls.append(uuid4()),
    )

    async def completed_info(_job_id: UUID):
        return str(tmp_path / "Film.mkv"), "movie", uuid4(), tmp_path / "out.mp4"

    monkeypatch.setattr(worker, "_completed_publish_info", completed_info)
    with pytest.raises(OSError, match="enumeration failed"):
        asyncio.run(worker._finish_committed_publish_manifests())
    assert finalize_calls == []


def test_busy_title_does_not_stop_reconciliation_of_other_manifests(
    tmp_path: Path, monkeypatch
) -> None:
    source, dest = tmp_path / "Film.mkv", tmp_path / "Film.h264.mp4"
    busy, free = uuid4(), uuid4()
    for media_id in (busy, free):
        (tmp_path / f".miramedia-encode-{media_id.hex}.json").write_text("{}")
    finalized: list[UUID] = []
    lock_timeout = DBAPIError("SELECT pg_advisory_lock($1)", None, Exception())

    async def completed_info(job_id: UUID):
        # The test uses one id for the job, the file, and the title.
        return str(source), "movie", job_id, dest

    async def media_id_of(_kind, file_id):
        return file_id

    @asynccontextmanager
    async def title_lock(_kind, media_id, *, wait=False):
        assert wait
        if media_id == busy:
            raise lock_timeout
        yield True

    monkeypatch.setattr(worker, "MiraMediaConfig", lambda: _recovery_config(tmp_path))
    monkeypatch.setattr(worker, "_completed_publish_info", completed_info)
    monkeypatch.setattr(worker, "_logical_media_id", media_id_of)
    monkeypatch.setattr(worker, "media_mutation_lock", title_lock)
    monkeypatch.setattr(
        worker,
        "finalize_published_file",
        lambda *, job_id, **_kwargs: finalized.append(job_id),
    )

    asyncio.run(worker._finish_committed_publish_manifests())

    assert finalized == [free]
