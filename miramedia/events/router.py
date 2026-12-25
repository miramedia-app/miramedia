"""SSE endpoint.

Clients connect once; the server pushes JSON-encoded events as they
happen. Replaces dashboard 2-5s polling loops.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends
from sse_starlette.sse import EventSourceResponse, ServerSentEvent

from miramedia.auth.token_scopes import (
    TOKEN_SCOPE_SESSION,
    token_scope,
)
from miramedia.auth.users import CurrentUserDep, current_active_user
from miramedia.database import DbSessionDependency, release_session_before_external_io
from miramedia.events.bus import get_event_bus

log = logging.getLogger(__name__)

# Upper limit for one connection. The client connects again and passes the
# login check.
_MAX_STREAM_SECONDS = 5 * 60

# Downloads, imports, and encodes belong to superusers, and their events name
# releases. Other users get only the events that have no content.
_PUBLIC_EVENT_TYPES = frozenset({"notification.updated"})

# The stream holds a subscriber queue for each connection. Browser EventSource
# sends the session cookie same-origin, so current_active_user resolves.
router = APIRouter(
    prefix="/events",
    tags=["events"],
    dependencies=[Depends(current_active_user)],
)


@router.get("/stream")
@token_scope(TOKEN_SCOPE_SESSION)
async def event_stream(
    db: DbSessionDependency, user: CurrentUserDep
) -> EventSourceResponse:
    """Long-lived SSE channel for dashboard state updates.

    Each client gets its own subscriber queue from the bus. We immediately
    emit a ``ready`` event so the browser knows the channel is live (and
    we can wire up react-query invalidations on connection rather than
    waiting for the first state change). ``ping`` keeps reverse proxies
    from closing the connection as idle.

    The stream ends after ``_MAX_STREAM_SECONDS``. The client connects again
    and passes the normal login check with its current credentials.

    ``db`` is the request-scoped session shared (FastAPI dependency cache)
    with the ``current_active_user`` auth lookup. On an auth cache-miss that
    lookup leaves the connection ``idle in transaction``; held for the
    multi-minute SSE lifetime it gets reaped by Postgres
    ``idle_in_transaction_session_timeout`` and the ``get_session`` finalizer
    commit then dies on a closed connection. We don't touch the DB while
    streaming, so release the connection up front; the finalizer commit
    becomes a clean no-op.
    """
    bus = get_event_bus()
    sees_all_events = user.is_superuser
    await release_session_before_external_io(db)

    async def gen() -> AsyncGenerator[ServerSentEvent]:
        # Subscribe here, so that the generator that removes the subscription
        # also creates it.
        sub_id, q = await bus.subscribe()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _MAX_STREAM_SECONDS
        events = bus.stream(sub_id, q)
        try:
            yield ServerSentEvent(event="ready", data="{}")
            while (remaining := deadline - loop.time()) > 0:
                try:
                    ev = await asyncio.wait_for(anext(events), remaining)
                except TimeoutError:
                    break
                if not sees_all_events and ev.type not in _PUBLIC_EVENT_TYPES:
                    continue
                yield ServerSentEvent(
                    event=ev.type,
                    data=json.dumps(ev.data, default=str),
                )
        except Exception:
            log.exception("SSE stream error")
        finally:
            await bus.unsubscribe(sub_id)

    # 15s heartbeat keeps proxies (nginx default idle 60s) from severing
    # connections during long quiet periods on the bus.
    return EventSourceResponse(gen(), ping=15)
