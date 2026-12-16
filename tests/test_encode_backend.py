from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from miramedia.encode.backends.abstract_encode_backend import EncodeWork
from miramedia.encode.backends.native import NativeEncodeBackend


def test_native_start_reaps_process_when_followup_task_setup_fails(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"src")
    working = tmp_path / "out.mkv"
    working.write_bytes(b"")

    class FakeProcess:
        returncode = None
        stderr = None

        def terminate(self) -> None:
            self.returncode = -15

        async def wait(self) -> int:
            self.returncode = 0
            return 0

    process = FakeProcess()
    monkeypatch.setattr(
        asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=process),
    )
    real_create_task = asyncio.create_task
    task_calls = 0

    def failing_create_task(coro):
        nonlocal task_calls
        task_calls += 1
        if task_calls >= 2:
            msg = "follow-up task setup failed"
            raise RuntimeError(msg)
        return real_create_task(coro)

    monkeypatch.setattr(asyncio, "create_task", failing_create_task)

    backend = NativeEncodeBackend(executable="/bin/echo")
    work = EncodeWork(
        uuid4(),
        source,
        working,
        {
            "target_video_codec": "h264",
            "preset": "medium",
            "crf": 20,
            "target_container": "mp4",
        },
        1080,
        1000,
    )
    with pytest.raises(RuntimeError, match="follow-up task setup failed"):
        asyncio.run(backend.start(work))
    assert process.returncode is not None


def test_native_start_raises_before_process_without_reap_error(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"src")
    working = tmp_path / "out.mkv"
    working.write_bytes(b"")

    monkeypatch.setattr(
        asyncio,
        "create_subprocess_exec",
        AsyncMock(side_effect=OSError("spawn failed")),
    )
    backend = NativeEncodeBackend(executable="/bin/echo")
    work = EncodeWork(
        uuid4(),
        source,
        working,
        {
            "target_video_codec": "h264",
            "preset": "medium",
            "crf": 20,
            "target_container": "mp4",
        },
        1080,
        1000,
    )
    with pytest.raises(OSError, match="spawn failed"):
        asyncio.run(backend.start(work))


def test_native_start_reaps_process_when_cancelled_after_launch(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"src")
    working = tmp_path / "out.mkv"
    working.write_bytes(b"")

    class FakeProcess:
        returncode = None
        stderr = None

        def terminate(self) -> None:
            self.returncode = -15

        async def wait(self) -> int:
            self.returncode = 0
            return 0

    process = FakeProcess()
    monkeypatch.setattr(
        asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=process),
    )
    real_create_task = asyncio.create_task
    task_calls = 0

    def cancel_on_reader_task(coro):
        nonlocal task_calls
        task_calls += 1
        if task_calls == 1:
            raise asyncio.CancelledError
        return real_create_task(coro)

    monkeypatch.setattr(asyncio, "create_task", cancel_on_reader_task)

    backend = NativeEncodeBackend(executable="/bin/echo")
    work = EncodeWork(
        uuid4(),
        source,
        working,
        {
            "target_video_codec": "h264",
            "preset": "medium",
            "crf": 20,
            "target_container": "mp4",
        },
        1080,
        1000,
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(backend.start(work))
    assert process.returncode is not None
