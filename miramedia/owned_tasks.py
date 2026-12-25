"""Wait for owned work to settle while the caller can be cancelled.

The caller never calls ``Task.uncancel()``: the cancellation count belongs to
the party that called ``cancel()`` (``asyncio.timeout``, ``TaskGroup``, AnyIO
cancel scopes), and each of them reads it on exit. The caller re-raises the
original ``CancelledError`` object because AnyIO recognizes its own
cancellation by the message on that object.
https://docs.python.org/3.13/library/asyncio-task.html#asyncio.Task.uncancel
"""

from __future__ import annotations

import asyncio
import logging

log = logging.getLogger(__name__)

REPORT_SECONDS = 300.0


async def settle_owned[T](
    task: asyncio.Future[T], *, label: str | None = None
) -> asyncio.CancelledError | None:
    """Wait until ``task`` is done. Return the first cancellation of the caller.

    ``asyncio.wait`` neither cancels ``task`` nor raises its outcome, so each
    ``CancelledError`` caught here is a cancellation of the caller.

    With ``label``, write a warning every five minutes while the work runs. Disk
    work that changes files cannot stop halfway, so the operator must see it.
    """
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.wait({task}, timeout=REPORT_SECONDS if label else None)
        except asyncio.CancelledError as exc:
            if cancelled is None:
                cancelled = exc
        else:
            if label and not task.done():
                log.warning(
                    "%s still runs. If this message comes again, examine the disk.",
                    label,
                )
    return cancelled


async def wait_owned[T](task: asyncio.Future[T], *, label: str | None = None) -> T:
    """Return the outcome of ``task`` after it settles, even if the caller is cancelled.

    When the caller was cancelled, raise its first ``CancelledError`` after the
    work settles, with the work's error as ``__cause__``.
    """
    cancelled = await settle_owned(task, label=label)
    if cancelled is None:
        return task.result()
    error = None if task.cancelled() else task.exception()
    try:
        if error is not None:
            raise cancelled from error
        raise cancelled
    finally:
        cancelled = None
        error = None
