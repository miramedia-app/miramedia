"""Bounded Prometheus counters for torrent screening."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from prometheus_client import Counter

log = logging.getLogger(__name__)
_COUNTERS: dict[str, Counter] | None = None
_COUNTERS_LOCK = threading.Lock()
GATES = frozenset(
    {
        "preflight_title",
        "preflight_denylist",
        "preflight_no_video",
        "post_add_verifier",
        "completion_gate",
    }
)


def _get_counters() -> dict[str, Counter]:
    global _COUNTERS
    if _COUNTERS is None:
        with _COUNTERS_LOCK:
            if _COUNTERS is None:
                try:
                    from prometheus_client import Counter

                    _COUNTERS = {
                        "torrent_screening_rejections": Counter(
                            "torrent_screening_rejections",
                            "Releases rejected by a screening gate",
                            ["gate"],
                        )
                    }
                except Exception:
                    log.debug("Could not initialize torrent metrics", exc_info=True)
                    _COUNTERS = {}
    return _COUNTERS


def inc_screening_rejection(gate: str) -> None:
    if gate not in GATES:
        return
    try:
        counter = _get_counters().get("torrent_screening_rejections")
        if counter is not None:
            counter.labels(gate=gate).inc()
    except Exception:
        log.debug("Could not increment torrent screening metric", exc_info=True)
