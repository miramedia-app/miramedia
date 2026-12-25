"""Find a disk that does not answer before work on it starts.

A call on a dead network mount can block for hours, and nothing can stop its
thread. A step that changes files thus never has a deadline: its title lock must
stay until the step ends. The check here comes before such a step, reads only,
and has a deadline.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from miramedia.exceptions import DiskNotAnsweringError

DISK_ANSWER_SECONDS = 30.0

# One check for each folder, so a dead mount blocks one thread and not one per try.
_checks: dict[Path, asyncio.Task[None]] = {}


def _touch_mount(folder: Path) -> None:
    try:
        folder.stat()
    except OSError:
        # A missing folder is an answer. The step itself reports it.
        return


async def require_disk_answer(folder: Path) -> None:
    """Raise when the disk of ``folder`` does not answer in time."""
    check = _checks.get(folder)
    if check is None:
        check = asyncio.create_task(asyncio.to_thread(_touch_mount, folder))
        _checks[folder] = check
        check.add_done_callback(lambda _done: _checks.pop(folder, None))
    await asyncio.wait({check}, timeout=DISK_ANSWER_SECONDS)
    if not check.done():
        msg = (
            f"The disk of {folder} does not answer. "
            "Examine the mount, then start the work again."
        )
        raise DiskNotAnsweringError(msg)
