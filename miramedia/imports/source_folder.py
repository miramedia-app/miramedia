"""The source folder of a library import: its lock and its hidden name.

A database claim ends when its connection ends, but a file thread can still
run. The kernel holds this lock until the process closes the folder or stops,
so a free lock proves that no worker on this host uses the folder.

The lock is on the folder itself (``flock``), so it needs no lock file, and it
stays valid when the import renames the folder. Some network file systems do
not support it. The state is then ``unavailable`` and only the database claim
protects the folder.
"""

from __future__ import annotations

import asyncio
import errno
import fcntl
import logging
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from enum import StrEnum
from pathlib import Path

from miramedia.owned_tasks import wait_owned

log = logging.getLogger(__name__)

_POLL_SECONDS = 0.5
_BUSY_ERRORS = frozenset({errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES})


class FolderLockState(StrEnum):
    held = "held"
    busy = "busy"
    unavailable = "unavailable"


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
    try:
        descriptor = os.open(
            existing_source_folder(directory), os.O_RDONLY | os.O_DIRECTORY
        )
    except OSError:
        return FolderLockState.unavailable, None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(descriptor)
        if exc.errno in _BUSY_ERRORS:
            return FolderLockState.busy, None
        log.debug("Folder locks are not available for %s: %s", directory, exc)
        return FolderLockState.unavailable, None
    return FolderLockState.held, descriptor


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
