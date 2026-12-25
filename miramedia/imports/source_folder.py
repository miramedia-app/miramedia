"""The source folder of a library import: its lock and its hidden name.

A database claim ends when its connection ends, but a file thread can still
run. The operating system lock of the folder shows that. It stays valid when
the import renames the folder. When the lock is ``unavailable``, only the
database claim protects the folder.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from miramedia.folder_lock import FolderLockState, try_folder_lock
from miramedia.owned_tasks import wait_owned

log = logging.getLogger(__name__)

_POLL_SECONDS = 0.5


def hidden_name(directory: Path) -> Path:
    """The name that a folder gets after its import."""
    return directory.with_name(f".{directory.name}")


def existing_source_folder(directory: Path) -> Path:
    """Return the folder, or its hidden name when an earlier import renamed it."""
    hidden = hidden_name(directory)
    return hidden if not directory.exists() and hidden.is_dir() else directory


def hide_imported_folder(source: Path, library_folder: Path) -> None:
    """Give an imported folder its hidden name, so that scans skip it.

    A folder that is, or contains, the library folder of the title keeps its
    name. A failed rename is only logged, because the import is complete.
    """
    if source.name.startswith("."):
        return
    try:
        if library_folder.resolve().is_relative_to(source.resolve()):
            return
        source.rename(hidden_name(source))
    except OSError:
        log.warning("Could not hide the imported folder %s", source, exc_info=True)


def _try_lock(directory: Path) -> tuple[FolderLockState, int | None]:
    return try_folder_lock(existing_source_folder(directory))


async def _try_lock_in_thread(
    directory: Path,
) -> tuple[FolderLockState, int | None]:
    attempt = asyncio.create_task(asyncio.to_thread(_try_lock, directory))
    try:
        return await wait_owned(attempt)
    except asyncio.CancelledError:
        _, descriptor = attempt.result()
        if descriptor is not None:
            os.close(descriptor)
        raise


@asynccontextmanager
async def source_folder_lock(
    directory: Path, *, wait_seconds: float = 0
) -> AsyncGenerator[FolderLockState]:
    """Lock ``directory`` for its file work. Yield the state of the lock.

    The caller must wait for its file threads before it leaves the block.
    """
    deadline = asyncio.get_running_loop().time() + wait_seconds
    state, descriptor = await _try_lock_in_thread(directory)
    while (
        state is FolderLockState.busy and asyncio.get_running_loop().time() < deadline
    ):
        await asyncio.sleep(_POLL_SECONDS)
        state, descriptor = await _try_lock_in_thread(directory)
    try:
        yield state
    finally:
        if descriptor is not None:
            os.close(descriptor)


def folder_has_no_worker(directory: Path) -> bool:
    """Return true only when the lock proves that no worker uses the folder."""
    state, descriptor = _try_lock(directory)
    if descriptor is not None:
        os.close(descriptor)
    return state is FolderLockState.held
