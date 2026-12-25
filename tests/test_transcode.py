"""Unit tests for HLS transcode command construction, cache paths, and playlist wait."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import pytest

import miramedia.streams.transcode as transcode
from miramedia.streams.transcode import (
    _COMPLETE_MARKER,
    HlsTranscodeError,
    _encode_hls,
    _ffmpeg_cmd,
    _wait_for_playlist_start,
    cache_key_for,
    ensure_hls_playlist,
    hls_cache_root,
    hls_playlist_ready,
    hls_playlist_started,
    playlist_path,
    schedule_hls_warm,
    segment_dir,
)


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _reset_transcode_state() -> Iterator[None]:
    transcode._inflight.clear()
    transcode._warm_tasks.clear()
    transcode._readiness_tasks.clear()
    transcode._hls_shutdown_active = False
    transcode._hls_shutdown_pass = None
    transcode._hls_cleanup_errors.clear()
    transcode._failed_until.clear()
    yield
    transcode._inflight.clear()
    transcode._warm_tasks.clear()
    transcode._readiness_tasks.clear()
    transcode._hls_shutdown_active = False
    transcode._hls_shutdown_pass = None
    transcode._hls_cleanup_errors.clear()


@pytest.fixture
def hls_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cache = tmp_path / "hls-cache"
    monkeypatch.setenv("MIRAMEDIA_HLS_CACHE", str(cache))
    return cache


def _make_source(tmp_path: Path, name: str = "movie.mkv") -> Path:
    source = tmp_path / name
    source.write_bytes(b"fake-video")
    return source


def _write_playlist_segment(playlist: Path, out_dir: Path) -> None:
    playlist.parent.mkdir(parents=True, exist_ok=True)
    playlist.write_text("#EXTM3U\n", encoding="utf-8")
    (out_dir / "seg_000.ts").write_bytes(b"segment")


def _write_started_playlist(source: Path) -> Path:
    out_dir = segment_dir(source)
    playlist = out_dir / "index.m3u8"
    _write_playlist_segment(playlist, out_dir)
    return playlist


def _write_ready_playlist(source: Path) -> Path:
    playlist = _write_started_playlist(source)
    (segment_dir(source) / _COMPLETE_MARKER).touch()
    return playlist


async def _await_inflight_encode(source: Path) -> None:
    entry = transcode._inflight.get(cache_key_for(source))
    if entry is not None:
        await entry.task


def _encode_args(source: Path, suffix: str = "test") -> tuple[str, Path]:
    key = cache_key_for(source)
    tmp_dir = hls_cache_root() / f".tmp-{key}-{suffix}"
    return key, tmp_dir


class FakePopen:
    recorded_cmds: ClassVar[list[list[str]]] = []
    live: ClassVar[list[FakePopen]] = []

    def __init__(self, cmd: list[str], **_kwargs: Any) -> None:
        self.args = cmd
        self._returncode: int | None = None
        self.stderr = io.BytesIO(b"")
        self.terminate_called = False
        self.kill_called = False
        self.wait_calls = 0
        self._wait_done = threading.Event()
        FakePopen.recorded_cmds.append(cmd)
        FakePopen.live.append(self)

    def poll(self) -> int | None:
        return self._returncode

    def _finish(self, code: int) -> None:
        if self._returncode is None:
            self._returncode = code
            self._wait_done.set()

    def wait(self) -> int:
        self.wait_calls += 1
        if self._returncode is None:
            self._wait_done.wait(timeout=30.0)
        return self._returncode if self._returncode is not None else 0

    def terminate(self) -> None:
        self.terminate_called = True
        self._finish(-15)

    def kill(self) -> None:
        self.kill_called = True
        self._finish(-9)


def _install_fake_popen(monkeypatch: pytest.MonkeyPatch) -> None:
    FakePopen.recorded_cmds.clear()
    FakePopen.live.clear()
    monkeypatch.setattr(transcode.subprocess, "Popen", FakePopen)


def _finish_live_fake_process(exit_code: int = 0) -> None:
    if FakePopen.live:
        proc = FakePopen.live[-1]
        if proc._returncode is None:
            proc._finish(exit_code)


def _fast_wait_constants(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transcode, "_HLS_START_TIMEOUT_S", 0.2)
    monkeypatch.setattr(transcode, "_HLS_POLL_INTERVAL_S", 0.05)


def test_ffmpeg_cmd_is_trusted_argv_list(tmp_path: Path) -> None:
    source = _make_source(tmp_path)
    out_dir = tmp_path / "out"
    playlist = out_dir / "index.m3u8"
    ffmpeg = "/usr/bin/ffmpeg"

    cmd = _ffmpeg_cmd(ffmpeg, source, out_dir, playlist)

    assert isinstance(cmd, list)
    assert cmd[cmd.index("-i") + 1] == f"file:{source}"
    assert cmd[-1] == str(playlist)
    assert "-f" in cmd
    assert "hls" in cmd
    assert "-hls_time" in cmd
    assert str(transcode._HLS_SEGMENT_SECONDS) in cmd
    assert "-hls_playlist_type" in cmd
    assert "event" in cmd
    assert "vod" not in cmd
    assert "-hls_flags" in cmd
    assert "independent_segments" in cmd
    assert "-hls_segment_filename" in cmd
    seg_idx = cmd.index("-hls_segment_filename") + 1
    assert cmd[seg_idx] == str(out_dir / "seg_%03d.ts")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_ffmpeg_cmd_reads_a_name_with_a_colon_as_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A name is only open to protocol parsing when the library path is relative.
    monkeypatch.chdir(tmp_path)
    source = Path("concat:movie.mkv")
    subprocess.run(  # noqa: S603 - argv list, no shell
        [
            *("ffmpeg", "-v", "error", "-f", "lavfi"),
            *("-i", "testsrc=d=1:s=64x64:r=5", "-c:v", "libx264", f"file:{source}"),
        ],
        check=True,
    )
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    result = subprocess.run(  # noqa: S603 - argv list, no shell
        _ffmpeg_cmd("ffmpeg", source, out_dir, out_dir / "index.m3u8"),
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr.decode(errors="replace")[-500:]
    assert (out_dir / "seg_000.ts").is_file()


def test_cache_key_is_deterministic_for_same_file(tmp_path: Path) -> None:
    source = _make_source(tmp_path)
    assert cache_key_for(source) == cache_key_for(source)


def test_cache_key_changes_with_hls_format_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _make_source(tmp_path)
    first = cache_key_for(source)
    monkeypatch.setattr(transcode, "_HLS_CACHE_VERSION", "test-next")
    assert cache_key_for(source) != first


def test_cache_key_changes_when_file_changes(tmp_path: Path) -> None:
    source = _make_source(tmp_path)
    first = cache_key_for(source)
    source.write_bytes(b"longer-fake-video")
    second = cache_key_for(source)
    assert first != second


def test_playlist_and_segment_paths_stay_under_cache(
    tmp_path: Path, hls_cache: Path
) -> None:
    source = _make_source(tmp_path, "weird .. name.mkv")
    key = cache_key_for(source)
    playlist = playlist_path(source)
    seg_dir = segment_dir(source)

    assert playlist == hls_cache / key / "index.m3u8"
    assert seg_dir == hls_cache / key
    assert ".." not in playlist.parts
    assert playlist.is_relative_to(hls_cache.resolve())
    assert seg_dir.is_relative_to(hls_cache.resolve())


@pytest.mark.usefixtures("hls_cache")
def test_hls_playlist_started_requires_playlist_and_segment(tmp_path: Path) -> None:
    source = _make_source(tmp_path)
    out_dir = segment_dir(source)
    out_dir.mkdir(parents=True)
    (out_dir / "index.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
    assert hls_playlist_started(source) is False
    assert hls_playlist_ready(source) is False

    (out_dir / "seg_000.ts").write_bytes(b"segment")
    assert hls_playlist_started(source) is True
    assert hls_playlist_ready(source) is False


@pytest.mark.usefixtures("hls_cache")
def test_hls_playlist_ready_requires_completion_marker(tmp_path: Path) -> None:
    source = _make_source(tmp_path)
    _write_started_playlist(source)
    assert hls_playlist_started(source) is True
    assert hls_playlist_ready(source) is False

    (segment_dir(source) / _COMPLETE_MARKER).touch()
    assert hls_playlist_ready(source) is True


async def _create_segment_after_delay(
    playlist: Path, out_dir: Path, delay: float, *, finish_proc: bool = True
) -> None:
    await asyncio.sleep(delay)
    await asyncio.to_thread(_write_playlist_segment, playlist, out_dir)
    if finish_proc:
        await asyncio.to_thread(_finish_live_fake_process, 0)


def test_wait_for_playlist_start_succeeds_when_segment_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fast_wait_constants(monkeypatch)
    out_dir = tmp_path / "out"
    playlist = out_dir / "index.m3u8"
    proc = FakePopen([])

    async def _run_wait() -> None:
        process_wait = transcode._ProcessWait()
        task = asyncio.create_task(_create_segment_after_delay(playlist, out_dir, 0.1))
        await _wait_for_playlist_start(proc, out_dir=out_dir, process_wait=process_wait)
        await task

    _run(_run_wait())


def test_wait_for_playlist_start_times_out_when_segment_never_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fast_wait_constants(monkeypatch)
    out_dir = tmp_path / "out"
    proc = FakePopen([])

    with pytest.raises(HlsTranscodeError, match="timed out waiting for first segment"):
        _run(
            _wait_for_playlist_start(
                proc,
                out_dir=out_dir,
                process_wait=transcode._ProcessWait(),
            )
        )

    assert proc.poll() is not None


def test_wait_for_playlist_start_fails_fast_when_process_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fast_wait_constants(monkeypatch)
    out_dir = tmp_path / "out"
    proc = FakePopen([])
    proc._returncode = 1
    proc.stderr = io.BytesIO(b"encode failed")

    with pytest.raises(HlsTranscodeError, match="timed out waiting for first segment"):
        _run(
            _wait_for_playlist_start(
                proc,
                out_dir=out_dir,
                process_wait=transcode._ProcessWait(),
            )
        )


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_happy_path_records_ffmpeg_argv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    async def _run_encode() -> None:
        key, tmp_dir = _encode_args(source, "happy")
        playlist = tmp_dir / "index.m3u8"
        task = asyncio.create_task(_create_segment_after_delay(playlist, tmp_dir, 0.1))
        await _encode_hls(source, key, tmp_dir)
        await task

    _run(_run_encode())

    assert len(FakePopen.recorded_cmds) == 1
    _, tmp_dir = _encode_args(source, "happy")
    expected = _ffmpeg_cmd(
        "/usr/bin/ffmpeg",
        source,
        tmp_dir,
        tmp_dir / "index.m3u8",
    )
    assert FakePopen.recorded_cmds[0] == expected
    assert hls_playlist_ready(source)


@pytest.mark.usefixtures("hls_cache")
def test_ensure_hls_playlist_cache_hit_skips_popen(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    playlist = _write_ready_playlist(source)
    _install_fake_popen(monkeypatch)

    result = _run(ensure_hls_playlist(source))

    assert result == playlist
    assert FakePopen.recorded_cmds == []


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_surfaces_failure_when_process_exits_early(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = _make_source(tmp_path)
    _fast_wait_constants(monkeypatch)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    original_init = FakePopen.__init__

    def _failing_init(self: FakePopen, cmd: list[str], **kwargs: Any) -> None:
        original_init(self, cmd, **kwargs)
        self._returncode = 1
        self.stderr = io.BytesIO(b"ffmpeg: invalid data found\n")

    monkeypatch.setattr(FakePopen, "__init__", _failing_init)

    key, tmp_dir = _encode_args(source, "early-fail")
    with (
        caplog.at_level(logging.ERROR, logger=transcode.log.name),
        pytest.raises(HlsTranscodeError, match="timed out waiting for first segment"),
    ):
        _run(_encode_hls(source, key, tmp_dir))

    assert "ffmpeg: invalid data found" in caplog.text
    assert not tmp_dir.exists()

    # The next request does not start ffmpeg again for the same file.
    assert transcode.hls_state(source) == "unavailable"
    started = len(FakePopen.live)
    with pytest.raises(HlsTranscodeError, match="Try again in a few minutes"):
        _run(ensure_hls_playlist(source))
    assert len(FakePopen.live) == started


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_stops_ffmpeg_that_writes_nothing_more(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    monkeypatch.setattr(transcode, "_HLS_STALL_TIMEOUT_S", 0.05)
    monkeypatch.setattr(transcode, "_HLS_STALL_CHECK_S", 0.02)
    key, tmp_dir = _encode_args(source, "stall")

    async def _run_encode() -> None:
        encode = asyncio.create_task(_encode_hls(source, key, tmp_dir))
        while not FakePopen.live:  # noqa: ASYNC110 — the fake has no event
            await asyncio.sleep(0.01)
        _write_playlist_segment(tmp_dir / "index.m3u8", tmp_dir)
        await asyncio.wait_for(encode, timeout=5)

    _run(_run_encode())

    assert FakePopen.live[-1].terminate_called
    assert not segment_dir(source).exists()
    assert not tmp_dir.exists()
    assert transcode.hls_state(source) == "unavailable"


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_leaves_no_directory_when_ffmpeg_cannot_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)

    def _no_start(_cmd: list[str], **_kwargs: Any) -> None:
        msg = "cannot start"
        raise OSError(msg)

    monkeypatch.setattr(transcode.subprocess, "Popen", _no_start)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    key, tmp_dir = _encode_args(source, "no-start")

    with pytest.raises(OSError, match="cannot start"):
        _run(_encode_hls(source, key, tmp_dir))

    assert not tmp_dir.exists()


@pytest.mark.usefixtures("hls_cache")
def test_ensure_hls_playlist_returns_playlist_after_encode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    async def _run_ensure() -> Path:
        inflight_ready = asyncio.Event()

        async def _delayed_segment() -> None:
            await inflight_ready.wait()
            entry = transcode._inflight[cache_key_for(source)]
            tmp_dir = entry.tmp_dir
            playlist = tmp_dir / "index.m3u8"
            await _create_segment_after_delay(playlist, tmp_dir, 0.1)

        delay_task = asyncio.create_task(_delayed_segment())
        ensure_task = asyncio.create_task(ensure_hls_playlist(source))
        for _ in range(1000):
            if cache_key_for(source) in transcode._inflight:
                break
            await asyncio.sleep(0.01)
        inflight_ready.set()
        result = await ensure_task
        await delay_task
        await _await_inflight_encode(source)
        return result

    playlist = _run(_run_ensure())
    # Waiter returns at first segment — may still point at the temp encode dir.
    assert playlist.name == "index.m3u8"
    assert hls_playlist_ready(source)


@pytest.mark.usefixtures("hls_cache")
def test_cancelled_waiter_does_not_kill_shared_encode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    encode_started = asyncio.Event()
    encode_complete = asyncio.Event()
    encode_count = 0
    encode_ran_to_completion = False

    async def _slow_fake_encode(src: Path, _key: str, tmp_dir: Path) -> None:
        nonlocal encode_count, encode_ran_to_completion
        encode_count += 1
        encode_started.set()
        await asyncio.sleep(0.5)
        playlist = tmp_dir / "index.m3u8"
        _write_playlist_segment(playlist, tmp_dir)
        encode_ran_to_completion = True
        encode_complete.set()
        (tmp_dir / ".complete").touch()
        transcode._publish_tmp_dir(tmp_dir, segment_dir(src))

    monkeypatch.setattr(transcode, "_encode_hls", _slow_fake_encode)

    async def _run_concurrent() -> None:
        first = asyncio.create_task(ensure_hls_playlist(source))
        await encode_started.wait()
        second = asyncio.create_task(ensure_hls_playlist(source))
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        result = await second
        await encode_complete.wait()
        assert result == segment_dir(source) / "index.m3u8"
        assert encode_count == 1
        assert encode_ran_to_completion

    _run(_run_concurrent())


def test_hls_cache_root_uses_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom = tmp_path / "custom-hls"
    monkeypatch.setenv("MIRAMEDIA_HLS_CACHE", str(custom))
    assert hls_cache_root() == custom
    assert custom.is_dir()


@pytest.mark.usefixtures("hls_cache")
def test_schedule_hls_warm_logs_unexpected_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = _make_source(tmp_path, "crash-test.mkv")
    monkeypatch.setattr(transcode, "hls_transcode_available", lambda: True)

    async def _boom(_src: Path) -> Path:
        msg = "boom"
        raise ValueError(msg)

    monkeypatch.setattr(transcode, "ensure_hls_playlist", _boom)

    async def _run_warm() -> None:
        schedule_hls_warm(source)
        task = next(iter(transcode._warm_tasks))
        with pytest.raises(ValueError, match="boom"):
            await task

    with caplog.at_level(logging.ERROR, logger="miramedia.streams.transcode"):
        _run(_run_warm())

    crashed = [
        r
        for r in caplog.records
        if r.levelno == logging.ERROR
        and "crashed" in r.message
        and source.name in r.message
    ]
    assert len(crashed) == 1
    assert crashed[0].exc_info is not None
    assert crashed[0].exc_info[0] is ValueError


@pytest.mark.usefixtures("hls_cache")
def test_schedule_hls_warm_logs_hls_transcode_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = _make_source(tmp_path, "failed.mkv")
    monkeypatch.setattr(transcode, "hls_transcode_available", lambda: True)

    async def _fail(_src: Path) -> Path:
        msg = "encode blew up"
        raise HlsTranscodeError(msg)

    monkeypatch.setattr(transcode, "ensure_hls_playlist", _fail)

    async def _run_warm() -> None:
        schedule_hls_warm(source)
        task = next(iter(transcode._warm_tasks))
        with pytest.raises(HlsTranscodeError, match="encode blew up"):
            await task

    with caplog.at_level(logging.ERROR, logger="miramedia.streams.transcode"):
        _run(_run_warm())

    failed = [
        r
        for r in caplog.records
        if r.levelno == logging.ERROR
        and "failed" in r.message
        and source.name in r.message
        and "encode blew up" in r.message
    ]
    assert len(failed) == 1
    assert not failed[0].exc_info


@pytest.mark.usefixtures("hls_cache")
def test_successful_encode_writes_completion_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    async def _run_encode() -> None:
        key, tmp_dir = _encode_args(source, "marker")
        playlist = tmp_dir / "index.m3u8"
        task = asyncio.create_task(_create_segment_after_delay(playlist, tmp_dir, 0.1))
        await _encode_hls(source, key, tmp_dir)
        await task

    _run(_run_encode())
    assert (segment_dir(source) / _COMPLETE_MARKER).is_file()


@pytest.mark.usefixtures("hls_cache")
def test_failed_encode_does_not_write_completion_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _fast_wait_constants(monkeypatch)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    original_init = FakePopen.__init__

    def _failing_init(self: FakePopen, cmd: list[str], **kwargs: Any) -> None:
        original_init(self, cmd, **kwargs)
        self._returncode = 1
        self.stderr = io.BytesIO(b"ffmpeg: invalid data found\n")

    monkeypatch.setattr(FakePopen, "__init__", _failing_init)

    key, tmp_dir = _encode_args(source, "early-fail")
    with pytest.raises(HlsTranscodeError, match="timed out waiting for first segment"):
        _run(_encode_hls(source, key, tmp_dir))

    assert not (segment_dir(source) / _COMPLETE_MARKER).exists()


@pytest.mark.usefixtures("hls_cache")
def test_stale_partial_cache_is_replaced_on_publish(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    out_dir = segment_dir(source)
    out_dir.mkdir(parents=True)
    (out_dir / "index.m3u8").write_text("stale\n", encoding="utf-8")
    (out_dir / "seg_000.ts").write_bytes(b"stale-segment")

    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    async def _run_encode() -> None:
        key, tmp_dir = _encode_args(source, "stale")
        playlist = tmp_dir / "index.m3u8"
        task = asyncio.create_task(_create_segment_after_delay(playlist, tmp_dir, 0.1))
        await _encode_hls(source, key, tmp_dir)
        await task

    _run(_run_encode())

    assert (out_dir / "index.m3u8").read_text(encoding="utf-8") == "#EXTM3U\n"
    assert hls_playlist_ready(source)


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_nonzero_exit_empty_stderr_removes_tmp_and_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = _make_source(tmp_path)
    _fast_wait_constants(monkeypatch)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    key, tmp_dir = _encode_args(source, "empty-stderr")

    async def _segment_then_fail(playlist: Path, out_dir: Path) -> None:
        await _create_segment_after_delay(playlist, out_dir, 0.1, finish_proc=False)
        await asyncio.to_thread(_finish_live_fake_process, 1)

    async def _run_encode() -> None:
        playlist = tmp_dir / "index.m3u8"
        task = asyncio.create_task(_segment_then_fail(playlist, tmp_dir))
        await _encode_hls(source, key, tmp_dir)
        await task

    with caplog.at_level(logging.ERROR, logger="miramedia.streams.transcode"):
        _run(_run_encode())

    assert not tmp_dir.exists()
    failed = [
        r
        for r in caplog.records
        if r.levelno == logging.ERROR
        and "exit code" in r.message
        and source.name in r.message
    ]
    assert len(failed) == 1


@pytest.mark.usefixtures("hls_cache")
def test_publish_failure_removes_the_temp_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    key, tmp_dir = _encode_args(source, "publish-fail")
    out_dir = segment_dir(source)

    def _raise_oserror(_tmp: Path, _out: Path) -> None:
        msg = "publish failed"
        raise OSError(msg)

    monkeypatch.setattr(transcode, "_publish_tmp_dir", _raise_oserror)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    async def _run_encode() -> None:
        playlist = tmp_dir / "index.m3u8"
        task = asyncio.create_task(_create_segment_after_delay(playlist, tmp_dir, 0.05))
        await _encode_hls(source, key, tmp_dir)
        await task

    _run(_run_encode())

    assert not tmp_dir.exists()
    assert not out_dir.exists()


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_owner_cancel_reaps_process_and_tmp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _fast_wait_constants(monkeypatch)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    key, tmp_dir = _encode_args(source, "owner-cancel")
    proc_holder: list[FakePopen] = []
    original_init = FakePopen.__init__

    def _tracking_init(self: FakePopen, cmd: list[str], **kwargs: Any) -> None:
        original_init(self, cmd, **kwargs)
        proc_holder.append(self)

    monkeypatch.setattr(FakePopen, "__init__", _tracking_init)

    async def _run_cancel() -> None:
        encode_task = asyncio.create_task(_encode_hls(source, key, tmp_dir))
        for _ in range(1000):
            if proc_holder:
                break
            await asyncio.sleep(0.01)
        assert proc_holder, "encode never spawned a process"
        encode_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await encode_task
        assert proc_holder[0].terminate_called or proc_holder[0].kill_called
        assert proc_holder[0].wait_calls >= 1
        assert not tmp_dir.exists()

    _run(_run_cancel())


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_cancel_before_spawn_returns_reaps_child(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _fast_wait_constants(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    spawn_release = threading.Event()
    proc_holder: list[FakePopen] = []

    class SlowSpawnPopen(FakePopen):
        def __init__(self, cmd: list[str], **kwargs: Any) -> None:
            spawn_release.wait(timeout=5.0)
            super().__init__(cmd, **kwargs)
            proc_holder.append(self)

    monkeypatch.setattr(transcode.subprocess, "Popen", SlowSpawnPopen)

    key, tmp_dir = _encode_args(source, "spawn-race")

    async def _run_cancel() -> None:
        encode_task = asyncio.create_task(_encode_hls(source, key, tmp_dir))
        await asyncio.sleep(0.05)
        encode_task.cancel()
        spawn_release.set()
        with pytest.raises(asyncio.CancelledError):
            await encode_task
        for _ in range(1000):
            if proc_holder:
                break
            await asyncio.sleep(0.01)
        assert proc_holder, "spawn thread never returned a process"
        proc = proc_holder[0]
        assert proc.terminate_called or proc.kill_called
        assert proc.wait_calls >= 1
        assert not tmp_dir.exists()

    _run(_run_cancel())


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_cancel_does_not_publish_after_zero_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _fast_wait_constants(monkeypatch)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    key, tmp_dir = _encode_args(source, "no-publish")
    out_dir = segment_dir(source)

    async def _run_cancel() -> None:
        encode_task = asyncio.create_task(_encode_hls(source, key, tmp_dir))
        for _ in range(1000):
            if FakePopen.live:
                break
            await asyncio.sleep(0.01)
        encode_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await encode_task

    _run(_run_cancel())
    assert not (out_dir / _COMPLETE_MARKER).exists()
    assert not hls_playlist_ready(source)


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_cancel_waits_for_spawn_then_terminates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    entered = threading.Event()
    release = threading.Event()
    proc_holder: list[FakePopen] = []

    class LatePopen(FakePopen):
        def __init__(self, cmd: list[str], **kwargs: Any) -> None:
            entered.set()
            if not release.wait(timeout=5):
                msg = "spawn release timed out"
                raise RuntimeError(msg)
            super().__init__(cmd, **kwargs)
            proc_holder.append(self)

    monkeypatch.setattr(transcode.subprocess, "Popen", LatePopen)
    key, tmp_dir = _encode_args(source, "late-spawn")

    async def _run_cancel() -> None:
        encode_task = asyncio.create_task(_encode_hls(source, key, tmp_dir))
        for _ in range(1000):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()
        encode_task.cancel()
        await asyncio.sleep(0)
        assert not encode_task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await encode_task
        assert proc_holder
        assert proc_holder[0].terminate_called or proc_holder[0].kill_called
        assert not tmp_dir.exists()

    _run(_run_cancel())


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_cancel_during_spawn_failure_logs_and_cancels(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = _make_source(tmp_path)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    entered = threading.Event()
    release = threading.Event()

    class BoomPopen(FakePopen):
        def __init__(self, _cmd: list[str], **_kwargs: Any) -> None:
            entered.set()
            if not release.wait(timeout=5):
                msg = "spawn release timed out"
                raise RuntimeError(msg)
            msg = "spawn failed"
            raise OSError(msg)

    monkeypatch.setattr(transcode.subprocess, "Popen", BoomPopen)
    key, tmp_dir = _encode_args(source, "spawn-fail")

    async def _run_cancel() -> None:
        encode_task = asyncio.create_task(_encode_hls(source, key, tmp_dir))
        for _ in range(1000):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        encode_task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await encode_task

    with caplog.at_level(logging.ERROR, logger="miramedia.streams.transcode"):
        _run(_run_cancel())
    assert any("spawn failed" in record.message for record in caplog.records)


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_cancel_awaits_stderr_before_close(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _fast_wait_constants(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    proc_holder: list[FakePopen] = []

    class HoldingStderr:
        def __init__(self) -> None:
            self.release = threading.Event()
            self.in_read = False
            self.closed_during_read = False
            self.closed = False

        def read(self, _size: int = -1) -> bytes:
            self.in_read = True
            self.release.wait(timeout=5)
            self.in_read = False
            return b"encode-error"

        def close(self) -> None:
            if self.in_read:
                self.closed_during_read = True
            self.closed = True

    class HoldingPopen(FakePopen):
        def __init__(self, cmd: list[str], **kwargs: Any) -> None:
            super().__init__(cmd, **kwargs)
            self.stderr = HoldingStderr()
            proc_holder.append(self)

    monkeypatch.setattr(transcode.subprocess, "Popen", HoldingPopen)
    key, tmp_dir = _encode_args(source, "stderr-hold")

    async def _run_cancel() -> None:
        encode_task = asyncio.create_task(_encode_hls(source, key, tmp_dir))
        stderr: HoldingStderr | None = None
        for _ in range(1000):
            if proc_holder and proc_holder[0].stderr.in_read:  # type: ignore[union-attr]
                stderr = proc_holder[0].stderr  # type: ignore[assignment]
                break
            await asyncio.sleep(0.01)
        assert stderr is not None
        encode_task.cancel()
        for _ in range(1000):
            if proc_holder[0].terminate_called or proc_holder[0].kill_called:
                break
            await asyncio.sleep(0.01)
        assert proc_holder[0].terminate_called or proc_holder[0].kill_called
        assert stderr.closed_during_read is False
        assert stderr.closed is False
        stderr.release.set()
        with pytest.raises(asyncio.CancelledError):
            await encode_task
        assert stderr.closed_during_read is False
        assert stderr.closed is True

    _run(_run_cancel())


@pytest.mark.usefixtures("hls_cache")
def test_encode_hls_repeated_cancel_kills_after_one_grace_period(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    grace = transcode._TERMINATE_GRACE_S
    step = grace / 4

    class ManualClock:
        now = 0.0

        def monotonic(self) -> float:
            return self.now

        def time(self) -> float:
            return time.time()

    clock = ManualClock()
    monkeypatch.setattr(transcode, "time", clock)
    spawned = threading.Event()

    class StubbornPopen(FakePopen):
        def __init__(self, cmd: list[str], **kwargs: Any) -> None:
            super().__init__(cmd, **kwargs)
            self.terminated_at: list[float] = []
            self.killed_at: list[float] = []
            proc_holder.append(self)
            spawned.set()

        def terminate(self) -> None:
            self.terminated_at.append(clock.now)

        def kill(self) -> None:
            self.killed_at.append(clock.now)
            self._finish(-9)

    proc_holder: list[StubbornPopen] = []
    monkeypatch.setattr(transcode.subprocess, "Popen", StubbornPopen)
    key, tmp_dir = _encode_args(source, "stubborn")
    grace_waits: list[float] = []

    async def _run_cancel() -> None:
        waiting = asyncio.Event()

        async def _record_grace_wait(
            wait_task: asyncio.Task[int], remaining: float
        ) -> None:
            grace_waits.append(remaining)
            waiting.set()
            await asyncio.shield(wait_task)

        monkeypatch.setattr(transcode, "_wait_for_exit", _record_grace_wait)
        encode_task = asyncio.create_task(_encode_hls(source, key, tmp_dir))

        async def _next_grace_wait() -> None:
            waiter = asyncio.create_task(waiting.wait())
            await asyncio.wait(
                {waiter, encode_task}, return_when=asyncio.FIRST_COMPLETED
            )
            waiter.cancel()
            waiting.clear()

        try:
            assert await asyncio.to_thread(spawned.wait, 30)
            encode_task.cancel()
            for _ in range(4):
                await _next_grace_wait()
                clock.now += step
                encode_task.cancel()
            await _next_grace_wait()
            assert grace_waits == [grace, grace - step, grace - 2 * step, step]
            assert encode_task.done()
            with pytest.raises(asyncio.CancelledError):
                await encode_task
        finally:
            # A stop that never kills would otherwise keep the encode task alive.
            for proc in proc_holder:
                proc._finish(-9)
            await asyncio.wait({encode_task})

    _run(_run_cancel())
    proc = proc_holder[0]
    assert proc.terminated_at == [0.0]
    assert proc.killed_at == [grace]
    assert proc.wait_calls == 1


@pytest.mark.usefixtures("hls_cache")
def test_shutdown_cancelled_before_pass_still_settles_encode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    original_create_task = transcode.asyncio.create_task

    def _capture(coro: Any, **kwargs: Any) -> asyncio.Task[Any]:
        task = original_create_task(coro, **kwargs)
        code = getattr(coro, "cr_code", None)
        if code is not None and code.co_name == "_shutdown_hls_impl":
            current = asyncio.current_task()
            assert current is not None
            assert not task.done()
            current.cancel()
        return task

    monkeypatch.setattr(transcode.asyncio, "create_task", _capture)

    async def _run_shutdown() -> None:
        waiter = asyncio.create_task(ensure_hls_playlist(source))
        encode_task = None
        for _ in range(1000):
            entry = transcode._inflight.get(cache_key_for(source))
            if entry is not None:
                encode_task = entry.task
                break
            await asyncio.sleep(0.01)
        assert encode_task is not None
        try:
            await transcode.shutdown_hls_transcode()
        except asyncio.CancelledError:
            pass
        assert encode_task.done()
        assert transcode._inflight == {}
        assert transcode._hls_shutdown_active is False
        with pytest.raises(asyncio.CancelledError):
            await waiter

    _run(_run_shutdown())


@pytest.mark.usefixtures("hls_cache")
def test_cancelled_drain_does_not_publish_completion_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    monkeypatch.setattr(transcode, "_HLS_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(transcode, "_HLS_START_TIMEOUT_S", 5)
    _install_fake_popen(monkeypatch)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    drain_tasks: list[asyncio.Task[object]] = []
    original_create_task = transcode.asyncio.create_task

    def _capture(coro: Any, **kwargs: Any) -> asyncio.Task[Any]:
        task = original_create_task(coro, **kwargs)
        code = getattr(coro, "cr_code", None)
        if code is not None and code.co_name == "_finish_hls_drain":
            drain_tasks.append(task)
        return task

    monkeypatch.setattr(transcode.asyncio, "create_task", _capture)
    key, tmp_dir = _encode_args(source, "drain-cancel")

    async def _run_drain() -> None:
        encode_task = asyncio.create_task(_encode_hls(source, key, tmp_dir))
        for _ in range(1000):
            if FakePopen.live:
                break
            await asyncio.sleep(0.01)
        assert FakePopen.live
        await asyncio.to_thread(
            _write_playlist_segment, tmp_dir / "index.m3u8", tmp_dir
        )
        for _ in range(100):
            if drain_tasks:
                break
            await asyncio.sleep(0.01)
        assert drain_tasks
        await asyncio.sleep(0)
        assert not drain_tasks[0].done()
        drain_tasks[0].cancel()
        await asyncio.to_thread(_finish_live_fake_process, 0)
        with pytest.raises(asyncio.CancelledError):
            await encode_task
        assert not (tmp_dir / _COMPLETE_MARKER).exists()
        assert not (segment_dir(source) / _COMPLETE_MARKER).exists()

    _run(_run_drain())


@pytest.mark.usefixtures("hls_cache")
def test_cancelled_drain_stops_child_that_does_not_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source(tmp_path)
    monkeypatch.setattr(transcode, "_HLS_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(transcode, "_HLS_START_TIMEOUT_S", 5)
    monkeypatch.setattr(transcode, "_TERMINATE_GRACE_S", 0.2)
    monkeypatch.setattr(transcode.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    proc_holder: list[FakePopen] = []

    class StubbornPopen(FakePopen):
        def __init__(self, cmd: list[str], **kwargs: Any) -> None:
            super().__init__(cmd, **kwargs)
            proc_holder.append(self)

        def terminate(self) -> None:
            self.terminate_called = True

        def kill(self) -> None:
            self.kill_called = True
            self._finish(-9)

    monkeypatch.setattr(transcode.subprocess, "Popen", StubbornPopen)
    drain_tasks: list[asyncio.Task[object]] = []
    original_create_task = transcode.asyncio.create_task

    def _capture(coro: Any, **kwargs: Any) -> asyncio.Task[Any]:
        task = original_create_task(coro, **kwargs)
        code = getattr(coro, "cr_code", None)
        if code is not None and code.co_name == "_finish_hls_drain":
            drain_tasks.append(task)
        return task

    monkeypatch.setattr(transcode.asyncio, "create_task", _capture)
    key, tmp_dir = _encode_args(source, "drain-stubborn")

    async def _run_drain() -> None:
        encode_task = asyncio.create_task(_encode_hls(source, key, tmp_dir))
        for _ in range(1000):
            if proc_holder:
                break
            await asyncio.sleep(0.01)
        assert proc_holder
        await asyncio.to_thread(
            _write_playlist_segment, tmp_dir / "index.m3u8", tmp_dir
        )
        for _ in range(100):
            if drain_tasks:
                break
            await asyncio.sleep(0.01)
        assert drain_tasks
        await asyncio.sleep(0)
        assert not drain_tasks[0].done()
        drain_tasks[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await encode_task
        assert proc_holder[0].kill_called
        assert proc_holder[0].wait_calls == 1
        assert not (tmp_dir / _COMPLETE_MARKER).exists()
        assert not (segment_dir(source) / _COMPLETE_MARKER).exists()

    _run(_run_drain())


def test_cancel_callback_error_is_recorded_and_owner_stays_cancelled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def _run_callback() -> None:
        release = asyncio.Event()

        async def _retained() -> None:
            await release.wait()

        retained = asyncio.create_task(_retained())

        async def _boom() -> None:
            msg = "callback failed"
            raise OSError(msg)

        owner = asyncio.create_task(
            transcode._shield_until_done(retained, on_cancel=_boom)
        )
        await asyncio.sleep(0)
        owner.cancel()
        await asyncio.sleep(0)
        assert not owner.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await owner
        assert retained.done()
        assert retained.exception() is None

    with caplog.at_level(logging.ERROR, logger="miramedia.streams.transcode"):
        _run(_run_callback())
    assert "callback failed" in caplog.text


@pytest.mark.usefixtures("hls_cache")
def test_reap_stale_tmp_dirs_removes_empty_tmp_dir(
    tmp_path: Path,
) -> None:
    source = _make_source(tmp_path)
    key = cache_key_for(source)
    stale_tmp = hls_cache_root() / f".tmp-{key}-empty"
    stale_tmp.mkdir(parents=True)

    old_mtime = time.time() - transcode._TMP_REAP_AGE_S - 10
    os.utime(stale_tmp, (old_mtime, old_mtime))

    transcode._reap_stale_tmp_dirs()
    assert not stale_tmp.exists()
