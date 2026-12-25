"""Two workers must not import one source folder, and only one scan runs."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import miramedia.imports.tasks as tasks
from miramedia import folder_lock
from miramedia.folder_lock import FolderLockState
from miramedia.imports.schemas import ScanCandidate, ScanResult
from miramedia.imports.source_folder import (
    folder_has_no_worker,
    hide_imported_folder,
    source_folder_lock,
)
from miramedia.torrents.schemas import MediaType

_HOLD_LOCK = """
import fcntl, os, sys
fcntl.flock(os.open(sys.argv[1], os.O_RDONLY), fcntl.LOCK_EX)
print("locked", flush=True)
sys.stdin.read()
"""


class _Runs:
    """In-memory scan_run row with the ownership rules of the repository."""

    def __init__(self) -> None:
        self.token: uuid.UUID | None = None
        self.finished: list[dict[str, object]] = []
        self.published = 0

    async def reserve_scan_run(self) -> uuid.UUID | None:
        if self.token is not None:
            return None
        self.token = uuid.uuid4()
        return self.token

    async def touch_scan_run(self, token: uuid.UUID) -> bool:
        return token == self.token

    async def finish_scan_run(self, token: uuid.UUID, **result: object) -> bool:
        if token != self.token:
            return False
        self.token = None
        self.finished.append(result)
        return True

    async def reconcile_scan_cache(self, *_args: object) -> None:
        self.published += 1

    async def list_ignored_paths(self) -> list[str]:
        return []

    async def list_scan_cache_snapshot(self) -> dict[str, dict]:
        return {}


@asynccontextmanager
async def _scan_env(runs: _Runs, scan):
    @asynccontextmanager
    async def session():
        yield MagicMock()

    @asynccontextmanager
    async def service():
        yield MagicMock(
            get_all_show_ids=AsyncMock(return_value=[]),
            get_all_movie_ids=AsyncMock(return_value=[]),
        )

    config = MagicMock()
    config.imports.auto_import_on_scan = False
    with (
        patch("miramedia.config.MiraMediaConfig", return_value=config),
        patch("miramedia.database.background_session", session),
        patch("miramedia.background_services.bg_show_service", service),
        patch("miramedia.background_services.bg_movie_service", service),
        patch("miramedia.imports.repository.ImportsRepository", return_value=runs),
        patch("miramedia.imports.scan.scan_libraries", scan),
    ):
        yield


def test_second_scan_does_not_run_while_one_runs() -> None:
    async def run() -> None:
        runs, walks, release = _Runs(), [], asyncio.Event()

        async def scan(_ignored: set[str]) -> MagicMock:
            walks.append(1)
            await release.wait()
            return MagicMock(items=[])

        async with _scan_env(runs, scan):
            first = asyncio.create_task(tasks._scan_and_cache())
            await asyncio.sleep(0.01)
            await tasks._scan_and_cache()
            assert len(walks) == 1
            release.set()
            await first
            await tasks._scan_and_cache()
        assert len(walks) == 2
        assert runs.finished == [{"items_found": 0}, {"items_found": 0}]

    asyncio.run(run())


def test_replaced_scan_does_not_publish() -> None:
    async def run() -> None:
        runs = _Runs()

        async def scan(_ignored: set[str]) -> MagicMock:
            runs.token = uuid.uuid4()
            return MagicMock(items=[])

        async with _scan_env(runs, scan):
            await tasks._scan_and_cache()
            await tasks._scan_and_cache(uuid.uuid4())
        assert runs.published == 0
        assert runs.finished == []

    asyncio.run(run())


def test_folder_lock_excludes_another_process(tmp_path: Path) -> None:
    folder = tmp_path / "Film (2020)"
    folder.mkdir()
    worker = subprocess.Popen(  # noqa: S603 - our own interpreter and script
        [
            sys.executable,
            "-c",
            _HOLD_LOCK,
            str(folder),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert worker.stdout is not None
    try:
        assert worker.stdout.readline() == b"locked\n"
        assert not folder_has_no_worker(folder)
        # The import renames the folder, and the lock stays with it.
        folder.rename(tmp_path / ".Film (2020)")
        assert not folder_has_no_worker(folder)
    finally:
        worker.kill()
        worker.communicate()
    assert folder_has_no_worker(folder)


def test_missing_folder_or_lock_support_gives_no_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not folder_has_no_worker(tmp_path / "gone")

    def no_locks(*_args: object) -> None:
        raise OSError(45, "Operation not supported")

    monkeypatch.setattr(folder_lock.fcntl, "flock", no_locks)
    assert not folder_has_no_worker(tmp_path)

    async def state() -> FolderLockState:
        async with source_folder_lock(tmp_path) as lock:
            return lock

    assert asyncio.run(state()) is FolderLockState.unavailable


def test_cancelled_auto_import_keeps_the_lock_until_the_file_work_ends(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "Show (2020)"
    folder.mkdir()
    entered, release = threading.Event(), threading.Event()

    def copy_files() -> None:
        entered.set()
        release.wait(5)

    async def import_show(**_kwargs: object) -> bool:
        await asyncio.to_thread(copy_files)
        return True

    @asynccontextmanager
    async def show_service():
        yield SimpleNamespace(
            get_show_by_id=AsyncMock(return_value=SimpleNamespace(id=1, name="Show")),
            import_show_from_directory=import_show,
        )

    item = ScanResult(
        directory=str(folder),
        detected_name="Show",
        library_name="TV",
        media_type_hint=MediaType.show,
        file_count=1,
        size_bytes=1,
        candidates=[
            ScanCandidate(
                media_type=MediaType.show,
                media_id=uuid.uuid4(),
                media_name="Show",
                confidence=1.0,
            )
        ],
    )

    async def run() -> None:
        with patch("miramedia.background_services.bg_show_service", show_service):
            work = asyncio.create_task(tasks._claim_and_auto_import(item, 0.9, {}))
            await asyncio.to_thread(entered.wait, 5)
            work.cancel()
            await asyncio.sleep(0.05)
            assert not work.done()
            assert await tasks._claim_and_auto_import(item, 0.9, {}) is None
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await work
        assert folder_has_no_worker(folder)

    asyncio.run(run())


def test_hide_keeps_the_library_folder_of_the_title(tmp_path: Path) -> None:
    library = tmp_path / "real"
    title = library / "Film (2020)"
    title.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(library)
    hide_imported_folder(title, link / "Film (2020)")
    hide_imported_folder(library, title)
    assert title.is_dir()

    source = library / "Film.2020.1080p"
    source.mkdir()
    hide_imported_folder(source, title)
    assert not source.exists()
    assert (library / ".Film.2020.1080p").is_dir()
