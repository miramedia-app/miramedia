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


async def settle_owned[T](task: asyncio.Future[T]) -> asyncio.CancelledError | None:
    """Wait until ``task`` is done. Return the first cancellation of the caller.

    ``asyncio.wait`` neither cancels ``task`` nor raises its outcome, so each
    ``CancelledError`` caught here is a cancellation of the caller.
    """
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as exc:
            if cancelled is None:
                cancelled = exc
    return cancelled


async def wait_owned[T](task: asyncio.Future[T]) -> T:
    """Return the outcome of ``task`` after it settles, even if the caller is cancelled.

    When the caller was cancelled, raise its first ``CancelledError`` after the
    work settles, with the work's error as ``__cause__``.
    """
    cancelled = await settle_owned(task)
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
