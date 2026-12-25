"""Lightweight pub-sub event bus + SSE router.

Used to push torrent / import state changes to connected clients so the
dashboard can drop the 2-5s polling loops. The router is not imported here: it
needs ``miramedia.auth``, and ``miramedia.auth`` uses the bus.
"""

from miramedia.events.bus import Event, EventBus, get_event_bus

__all__ = ["Event", "EventBus", "get_event_bus"]
