"""Tests for HLS in-flight dedupe: entry lifetime tracks the encode task, not waiters."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import miramedia.streams.transcode as transcode
from miramedia.streams.config import StreamsConfig
from miramedia.streams.transcode import (
    _publish_tmp_dir,
    cache_key_for,
    ensure_hls_playlist,
    segment_dir,
)


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _reset_inflight() -> Iterator[None]:
    transcode._inflight.clear()
    transcode._warm_tasks.clear()
    transcode._readiness_tasks.clear()
    transcode._hls_shutdown_active = False
    transcode._hls_shutdown_pass = None
    transcode._hls_cleanup_errors.clear()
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


async def _wait_for(condition: Callable[[], bool]) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    pytest.fail("the condition did not become true")


def _make_source(tmp_path: Path, name: str = "movie.mkv") -> Path:
    source = tmp_path / name
    source.write_bytes(b"fake-video")
    return source


def _write_ready_playlist(source: Path) -> None:
    out_dir = segment_dir(source)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
    (out_dir / "seg_000.ts").write_bytes(b"segment")
    (out_dir / ".complete").touch()


def _write_started_in_tmp(tmp_dir: Path) -> None:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    (tmp_dir / "index.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
    (tmp_dir / "seg_000.ts").write_bytes(b"segment")


@pytest.mark.usefixtures("hls_cache")
def test_waiter_cancel_keeps_inflight_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _make_source(tmp_path)
    key = cache_key_for(source)
    encode_started = asyncio.Event()
    encode_gate = asyncio.Event()
    encode_count = 0

    async def _stub_encode(src: Path, _key: str, _tmp_dir: Path) -> None:
        nonlocal encode_count
        encode_count += 1
        encode_started.set()
        await encode_gate.wait()
        _write_ready_playlist(src)

    monkeypatch.setattr(transcode, "_encode_hls", _stub_encode)

    async def _run_scenario() -> None:
        waiter = asyncio.create_task(ensure_hls_playlist(source))
        await encode_started.wait()
        shared_entry = transcode._inflight[key]
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter

        assert key in transcode._inflight
        assert transcode._inflight[key] is shared_entry

        second = asyncio.create_task(ensure_hls_playlist(source))
        await _wait_for(lambda: len(transcode._readiness_tasks) == 2)
        assert transcode._inflight[key] is shared_entry
        encode_gate.set()
        await second
        await shared_entry.task
        assert encode_count == 1

    _run(_run_scenario())


@pytest.mark.usefixtures("hls_cache")
def test_inflight_entry_removed_on_encode_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _make_source(tmp_path)
    key = cache_key_for(source)
    encode_gate = asyncio.Event()

    async def _stub_encode(src: Path, _key: str, _tmp_dir: Path) -> None:
        await encode_gate.wait()
        _write_ready_playlist(src)

    monkeypatch.setattr(transcode, "_encode_hls", _stub_encode)

    async def _run_scenario() -> None:
        task = asyncio.create_task(ensure_hls_playlist(source))
        await _wait_for(lambda: key in transcode._inflight)
        encode_gate.set()
        await task
        assert key not in transcode._inflight

    _run(_run_scenario())


@pytest.mark.usefixtures("hls_cache")
def test_inflight_held_until_encode_completes_after_first_segment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: waiters return at first segment but _inflight blocks re-encode/rmtree."""
    source = _make_source(tmp_path)
    key = cache_key_for(source)
    encode_count = 0
    playable = asyncio.Event()
    completion_gate = asyncio.Event()

    async def _stub_encode(src: Path, _key: str, tmp_dir: Path) -> None:
        nonlocal encode_count
        encode_count += 1
        _write_started_in_tmp(tmp_dir)
        playable.set()
        await completion_gate.wait()
        (tmp_dir / ".complete").touch()
        _publish_tmp_dir(tmp_dir, segment_dir(src))

    monkeypatch.setattr(transcode, "_encode_hls", _stub_encode)

    async def _run_scenario() -> None:
        first = asyncio.create_task(ensure_hls_playlist(source))
        await playable.wait()
        entry = transcode._inflight[key]
        first_result = await first
        assert first_result == entry.tmp_dir / "index.m3u8"

        shared_entry = transcode._inflight[key]
        assert encode_count == 1

        second = asyncio.create_task(ensure_hls_playlist(source))
        second_result = await second
        assert second_result == entry.tmp_dir / "index.m3u8"
        assert encode_count == 1
        assert transcode._inflight[key] is shared_entry

        completion_gate.set()
        await shared_entry.task
        assert key not in transcode._inflight
        assert (segment_dir(source) / ".complete").is_file()

    _run(_run_scenario())


@pytest.mark.usefixtures("hls_cache")
def test_inflight_entry_removed_on_encode_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _make_source(tmp_path)
    key = cache_key_for(source)

    async def _failing_encode(_src: Path, _key: str, _tmp_dir: Path) -> None:
        msg = "encode failed"
        raise RuntimeError(msg)

    monkeypatch.setattr(transcode, "_encode_hls", _failing_encode)

    async def _run_scenario() -> None:
        with pytest.raises(RuntimeError, match="encode failed"):
            await ensure_hls_playlist(source)
        assert key not in transcode._inflight

    _run(_run_scenario())


@pytest.mark.usefixtures("hls_cache")
@pytest.mark.parametrize(("limit", "refused"), [(1, True), (2, False), (0, False)])
def test_limit_refuses_only_a_new_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: int, refused: bool
) -> None:
    release = asyncio.Event()

    async def _fake_encode(_source: Path, _key: str, tmp_dir: Path) -> None:
        _write_started_in_tmp(tmp_dir)
        await release.wait()

    monkeypatch.setattr(transcode, "_encode_hls", _fake_encode)
    monkeypatch.setattr(
        transcode,
        "MiraMediaConfig",
        lambda: SimpleNamespace(streams=StreamsConfig(max_transcodes=limit)),
    )
    first = _make_source(tmp_path)
    second = _make_source(tmp_path, "second.mkv")

    async def _scenario() -> None:
        await ensure_hls_playlist(first)
        # The same file shares the running encode, so the limit does not apply.
        await ensure_hls_playlist(first)
        assert transcode.hls_transcode_busy(second) is refused
        if refused:
            with pytest.raises(transcode.TranscodeLimitError, match="Try again"):
                await ensure_hls_playlist(second)
        else:
            await ensure_hls_playlist(second)
        tasks = [entry.task for entry in transcode._inflight.values()]
        release.set()
        await asyncio.gather(*tasks)

    _run(_scenario())
