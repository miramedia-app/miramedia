"""Bounded Prometheus counters for indexer acquisition."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from prometheus_client import Counter

log = logging.getLogger(__name__)
_COUNTERS: dict[str, Counter] | None = None
_COUNTERS_LOCK = threading.Lock()
OUTCOMES = frozenset(
    {
        "results",
        "empty",
        "cached",
        "error",
        "timeout",
        "rate_limit",
        "authentication",
        "api_error",
        "denied",
        "challenge",
        "unsafe_redirect",
        "upstream",
        "http_error",
        "too_large",
        "transport",
        "drift",
        "review",
        "cooldown",
        "saturated",
        "superseded",
        "cancelled",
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
                        "indexer_site_searches": Counter(
                            "indexer_site_searches",
                            "Native indexer site searches",
                            ["site", "outcome"],
                        ),
                        "indexer_mirror_failures": Counter(
                            "indexer_mirror_failures",
                            "Native indexer mirror fetch failures",
                            ["site"],
                        ),
                    }
                except Exception:
                    log.debug("Could not initialize indexer metrics", exc_info=True)
                    _COUNTERS = {}
    return _COUNTERS


def site_label(name: str) -> str:
    """Return a preloaded site name or the bounded ``custom`` label."""
    from miramedia.indexers.sites import get_preloaded_sites

    return name if name in get_preloaded_sites() else "custom"


def inc_site_search(site_name: str, outcome: str) -> None:
    try:
        if outcome not in OUTCOMES:
            return
        counter = _get_counters().get("indexer_site_searches")
        if counter is not None:
            counter.labels(site=site_label(site_name), outcome=outcome).inc()
    except Exception:
        log.debug("Could not increment indexer search metric", exc_info=True)


def inc_mirror_failure(site_name: str) -> None:
    try:
        counter = _get_counters().get("indexer_mirror_failures")
        if counter is not None:
            counter.labels(site=site_label(site_name)).inc()
    except Exception:
        log.debug("Could not increment indexer mirror metric", exc_info=True)
