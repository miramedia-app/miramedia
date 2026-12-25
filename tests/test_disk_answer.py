"""A disk that does not answer stops the work before a step changes files."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest

from miramedia import disk_answer
from miramedia.disk_answer import require_disk_answer
from miramedia.exceptions import DiskNotAnsweringError


def test_a_present_and_a_missing_folder_answer(tmp_path: Path) -> None:
    async def run() -> None:
        await require_disk_answer(tmp_path)
        await require_disk_answer(tmp_path / "missing")

    asyncio.run(run())


def test_a_dead_mount_blocks_one_thread_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    calls: list[Path] = []

    def blocked(folder: Path) -> None:
        calls.append(folder)
        release.wait(10)

    monkeypatch.setattr(disk_answer, "DISK_ANSWER_SECONDS", 0.05)
    monkeypatch.setattr(disk_answer, "_touch_mount", blocked)

    async def run() -> None:
        try:
            for _ in range(3):
                with pytest.raises(DiskNotAnsweringError, match="does not answer"):
                    await require_disk_answer(tmp_path)
        finally:
            release.set()
        await asyncio.gather(*disk_answer._checks.values())
        await asyncio.sleep(0)
        await require_disk_answer(tmp_path)

    asyncio.run(run())
    assert calls == [tmp_path, tmp_path]
