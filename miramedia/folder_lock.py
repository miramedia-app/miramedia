"""Exclusive operating system lock on a folder (``flock``).

The kernel holds the lock until the process closes the descriptor or stops, so
a free lock proves that no process on this host uses the folder. Some network
file systems do not support it; the state is then ``unavailable``.
"""

from __future__ import annotations

import errno
import fcntl
import logging
import os
from enum import StrEnum
from pathlib import Path

log = logging.getLogger(__name__)

_BUSY_ERRORS = frozenset({errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES})


class FolderLockState(StrEnum):
    held = "held"
    busy = "busy"
    unavailable = "unavailable"


def try_folder_lock(directory: Path) -> tuple[FolderLockState, int | None]:
    """Try to lock the folder. Close the descriptor to release a held lock."""
    try:
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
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
