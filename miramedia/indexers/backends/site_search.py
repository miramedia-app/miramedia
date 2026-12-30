"""The event loop owns site reservations, completions and callbacks."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from uuid import uuid4

from miramedia.indexers import health
from miramedia.indexers.release_identity import dedupe_variants
from miramedia.indexers.sites.torznab_site import TorznabSite

if TYPE_CHECKING:
    from collections.abc import Callable

    from miramedia.indexers.contracts import Category
    from miramedia.indexers.schemas import IndexerQueryResult
    from miramedia.indexers.sites.base import BaseSite

log = logging.getLogger(__name__)


def stamp(site: BaseSite, rows: list[IndexerQueryResult]) -> None:
    for result in rows:
        result.source_site_id = site.site_id
        result.source_config_revision = site.config_revision
        result.source_priority = site.priority
        result.source_backend = "native"


def _read(
    site: BaseSite,
    method: str,
    queries: list[str],
    kwargs: dict,
    lease: health.Lease,
    deadline: float,
) -> tuple[list[IndexerQueryResult], health.SiteOutcome]:
    category: Category = "tv" if "show" in kwargs or kwargs.get("is_tv") else "movies"
    fn = getattr(site, "search_show" if method == "search_season" else method)
    results: list[IndexerQueryResult] = []
    best: health.SiteOutcome | None = None
    started = time.monotonic()
    for query in queries:
        with health.collect(
            category=category, deadline=deadline, refresh=lease.refresh
        ) as attempt:
            if health.stopped():
                if not best:
                    best = attempt.outcome(lease, 0, "timeout")
                break
            before = len(results)
            try:
                found = (
                    fn(query, category) if method == "search" else fn(query, **kwargs)
                )
                if found:
                    stamp(site, found)
                    results.extend(found)
            except Exception as exc:  # noqa: BLE001
                health.note_exception(exc)
            event = attempt.outcome(lease, len(results) - before)
            # A valid alias wins over ordinary failures. Access decisions
            # always stop new reads, including after earlier useful hits.
            ranks = {"results": 3, "empty": 2, "cached": 1}
            if not best or ranks.get(event.reason, 0) >= ranks.get(best.reason, 0):
                best = event
            if health.stopped():
                best = event
                break
            if site.name == "bangumi":
                break
    if best is None:
        best = health.Attempt("search", category, deadline).outcome(
            lease, 0, "cancelled"
        )
    results = dedupe_variants(results)
    return results, replace(
        best,
        result_count=len(results),
        elapsed_ms=int(1000 * (time.monotonic() - started)),
    )


@dataclass
class Flight:
    task: asyncio.Task[list[IndexerQueryResult]]
    subscribers: int = 0


type Flights = dict[tuple, Flight]


class SiteSearch:
    """Process queue per backend. Database leases provide the cross-process limit."""

    def __init__(self, workers: int) -> None:
        self.slots = asyncio.Semaphore(max(1, workers))
        self.pending = 0
        self.limit = max(64, workers * 4)

    async def _one(
        self,
        site: BaseSite,
        method: str,
        queries: list[str],
        kwargs: dict,
        deadline: float,
    ) -> list[IndexerQueryResult]:
        lease = health.Lease(site.site_id, "search", site.config_revision)
        event = health.Attempt("search", "all", deadline)
        rows: list[IndexerQueryResult] = []
        acquired = False
        worker = health.ReadWorker()
        outcome = event.outcome(lease, 0, "saturated")
        self.pending += 1
        try:
            if self.pending > self.limit:
                return []
            async with asyncio.timeout_at(deadline):
                async with self.slots:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return []
                    lease = await health.reserve(
                        site.site_id, "search", site.config_revision, remaining
                    )
                    if lease.reason:
                        outcome = event.outcome(lease, 0, lease.reason)
                        return []
                    acquired = True
                    rows, outcome = await worker.run(
                        _read, site, method, queries, kwargs, lease, deadline
                    )
        except TimeoutError:
            outcome = event.outcome(lease, 0, "timeout" if acquired else "saturated")
        except asyncio.CancelledError:
            outcome = event.outcome(lease, 0, "cancelled")
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Site dispatch stopped (%s)", type(exc).__name__)
            outcome = event.outcome(lease, 0, "error" if acquired else "saturated")
        finally:
            self.pending -= 1
            if acquired:
                try:
                    if not await worker.complete(lease, outcome):
                        rows = []
                        if outcome.reason not in {"cancelled", "timeout"}:
                            outcome = event.outcome(lease, 0, "superseded")
                except Exception as exc:  # noqa: BLE001
                    rows = []
                    outcome = event.outcome(lease, 0, "error")
                    log.warning("Site completion unavailable (%s)", type(exc).__name__)
            health.emit(site.name, outcome)
        return rows

    async def _shared(
        self,
        site: BaseSite,
        method: str,
        queries: list[str],
        kwargs: dict,
        deadline: float,
        flights: Flights | None,
    ) -> list[IndexerQueryResult]:
        if flights is None or isinstance(site, TorznabSite):
            return await self._one(site, method, queries, kwargs, deadline)
        # The map belongs to one request's IndexerService, never the global backend.
        media = kwargs.get("movie") or kwargs.get("show")
        key = (
            site.site_id,
            site.config_revision,
            method,
            tuple(queries),
            kwargs.get("is_tv"),
            getattr(media, "id", id(media)),
            kwargs.get("season_number"),
        )
        flight = flights.get(key)
        if flight is None:
            flight = flights[key] = Flight(
                asyncio.create_task(self._one(site, method, queries, kwargs, deadline))
            )
        flight.subscribers += 1
        try:
            rows = await asyncio.shield(flight.task)
            return [row.model_copy(update={"id": uuid4()}) for row in rows]
        finally:
            flight.subscribers -= 1
            if not flight.subscribers:
                flights.pop(key, None)
                if not flight.task.done():
                    flight.task.cancel()
                    await asyncio.gather(flight.task, return_exceptions=True)

    async def run(
        self,
        sites: list[BaseSite],
        method: str,
        queries: list[str],
        kwargs: dict,
        callback: Callable[[str, list[IndexerQueryResult]], None] | None,
        budget_seconds: float,
        flights: Flights | None,
    ) -> list[IndexerQueryResult]:
        if not queries:
            return []
        tv = "show" in kwargs or kwargs.get("is_tv")
        eligible = [s for s in sites if (s.supports_tv if tv else s.supports_movies)]
        deadline = time.monotonic() + budget_seconds

        async def search(site: BaseSite) -> list[IndexerQueryResult]:
            rows = await self._shared(site, method, queries, kwargs, deadline, flights)
            if callback:
                try:
                    callback(site.name, rows)
                except Exception as exc:  # noqa: BLE001
                    log.warning("Site result callback failed (%s)", type(exc).__name__)
            return rows

        # Do not enqueue one task per unbounded custom endpoint.
        for site in eligible[self.limit :]:
            lease = health.Lease(site.site_id, "search", site.config_revision)
            health.emit(
                site.name,
                health.Attempt("search", "all", deadline).outcome(
                    lease, 0, "saturated"
                ),
            )
            if callback:
                callback(site.name, [])
        groups = await asyncio.gather(
            *(search(site) for site in eligible[: self.limit])
        )
        return [item for group in groups for item in group]
