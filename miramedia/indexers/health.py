"""One terminal outcome for a site, across all mirrors and query variants."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from xml.etree.ElementTree import ParseError

import httpx2
from sqlalchemy import String, Uuid, column, func, select, values
from sqlalchemy.dialects.postgresql import insert

from miramedia import database
from miramedia.cloudflare.challenge import is_cloudflare_challenge
from miramedia.indexers.contracts import (
    Category,
    InvalidResponseError,
    Operation,
    ReadReport,
    inspect_body,
)
from miramedia.indexers.metrics import inc_site_search
from miramedia.indexers.models import IndexerOriginLimit, IndexerSite, IndexerSiteHealth

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from miramedia.indexers.schemas import IndexerSiteRead


log = logging.getLogger(__name__)
_ACCESS = {"challenge", "denied", "authentication", "rate_limit"}
_stopping: ContextVar[threading.Event | None] = ContextVar(
    "indexer_stopping", default=None
)
_cleanup: set[asyncio.Task[None]] = set()
_GOOD = {"results", "empty", "tested"}
_MAX_RETRY = 31 * 86400
_PAUSED = datetime(9999, 12, 31, tzinfo=UTC)
_DETAIL_SITES = {"1337x", "ext", "torrentdownloads", "internetarchive"}


def next_hold(failures: int, retry_after: int | None) -> int:
    delay = 0 if failures < 3 else min(1800, 60 * 2 ** min(failures - 3, 5))
    return max(delay, retry_after or 0)


def origin_key(url: str) -> str:
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    origin = f"{parts.scheme}://{parts.hostname}:{port}"
    return hashlib.sha256(origin.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Lease:
    site_id: UUID
    operation: Operation
    revision: int
    attempt_id: UUID = field(default_factory=uuid4)
    sequence: int = 0
    manual: bool = False
    refresh: bool = False
    reason: str | None = None
    until: datetime | None = None


@dataclass(frozen=True, slots=True)
class SiteOutcome:
    site_id: UUID
    attempt_id: UUID
    operation: Operation
    reason: str
    elapsed_ms: int
    result_count: int
    status: int | None = None
    retry_after: int | None = None
    report: ReadReport | None = None
    limited_origin: str | None = None


@dataclass(slots=True)
class Attempt:
    operation: Operation
    category: Category
    deadline: float | None
    refresh: bool = False
    cached: bool = False
    started: float = field(default_factory=time.monotonic)
    reason: str | None = None
    status: int | None = None
    retry_after: int | None = None
    report: ReadReport | None = None
    limited_origin: str | None = None

    def outcome(
        self, lease: Lease, count: int, reason: str | None = None
    ) -> SiteOutcome:
        if self.reason in _ACCESS:
            result = self.reason
        elif self.cached and self.report is None and self.reason is None:
            result = "cached"
        else:
            result = "results" if count else self.reason or "empty"
        return SiteOutcome(
            lease.site_id,
            lease.attempt_id,
            lease.operation,
            reason or result,
            int(1000 * (time.monotonic() - self.started)),
            count,
            self.status,
            self.retry_after,
            self.report,
            self.limited_origin,
        )


_current: ContextVar[Attempt | None] = ContextVar("indexer_attempt", default=None)


def current() -> Attempt | None:
    return _current.get()


def _allow_client_log(_record: logging.LogRecord) -> bool:
    # Client log lines may include provider keys in the path as well as
    # search terms, even before the application formatter is installed.
    return current() is None


for _name in (
    "httpx2",
    "urllib3.connectionpool",
    "httpcore2.http11",
    "httpcore2.http2",
    "httpcore2.connection",
):
    logging.getLogger(_name).addFilter(_allow_client_log)


@contextmanager
def collect(
    operation: Operation = "search",
    category: Category = "all",
    deadline: float | None = None,
    *,
    refresh: bool = False,
) -> Generator[Attempt]:
    attempt = Attempt(operation, category, deadline, refresh=refresh)
    token = _current.set(attempt)
    try:
        yield attempt
    finally:
        _current.reset(token)


def stopped() -> bool:
    attempt = current()
    stop = _stopping.get()
    if stop and stop.is_set():
        return True
    if attempt and attempt.reason in _ACCESS:
        return True
    if (
        attempt
        and attempt.deadline is not None
        and time.monotonic() >= attempt.deadline
    ):
        attempt.reason = "timeout"
        return True
    return False


class ReadWorker:
    """Keep the database slot until a cancelled synchronous reader stops."""

    def __init__(self) -> None:
        self.stop = threading.Event()
        self.task: asyncio.Task[Any] | None = None

    async def run[T, **P](
        self, fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs
    ) -> T:
        token = _stopping.set(self.stop)
        try:
            task = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
            self.task = task
        finally:
            _stopping.reset(token)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            self.stop.set()
            raise

    async def _release(self, lease: Lease, event: SiteOutcome) -> None:
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        try:
            async with asyncio.timeout(3):
                await complete(lease, event)
        except Exception as exc:  # noqa: BLE001 - lease expiry recovers scheduler crashes
            log.warning("Cancelled slot will expire (%s)", type(exc).__name__)

    async def complete(self, lease: Lease, event: SiteOutcome) -> bool:
        if self.task and not self.task.done():
            if event.reason == "cancelled":
                cleanup = asyncio.create_task(self._release(lease, event))
                _cleanup.add(cleanup)
                cleanup.add_done_callback(_cleanup.discard)
                return False
            # At the deadline account for a timeout once, keeping the slot
            # through its short expiry grace period. Discard all late data.
            self.task.add_done_callback(
                lambda done: None if done.cancelled() else done.exception()
            )
            async with asyncio.timeout(3):
                return await complete(lease, event, retain_slot=True)
        async with asyncio.timeout(3):
            return await complete(lease, event)


def note_failure(reason: str) -> None:
    attempt = current()
    if attempt and not stopped():
        attempt.reason = reason


def note_response(response: Any) -> str | None:  # noqa: ANN401 - HTTP clients have no shared response type
    """Check access before reading any payload as a successful search."""
    from miramedia.indexers.http_retry import parse_retry_after

    code = response.status_code
    headers = getattr(response, "headers", {})
    reason = None
    if code == 429:
        reason = "rate_limit"
    elif headers.get("cf-mitigated", "").lower() == "challenge" or (
        code in (403, 503)
        and hasattr(response, "headers")
        and is_cloudflare_challenge(response)
    ):
        reason = "challenge"
    elif code == 401:
        reason = "authentication"
    elif code in (403, 451):
        reason = "denied"
    elif code in (408, 504):
        reason = "timeout"
    elif code >= 500:
        reason = "upstream"
    elif code >= 400:
        reason = "http_error"
    elif 300 <= code < 400:
        reason = "unsafe_redirect"
    if (attempt := current()) is not None and not stopped():
        attempt.status = code
        if reason:
            attempt.reason = reason
            retry = parse_retry_after(headers.get("retry-after"))
            if retry is not None and code in (429, 503):
                attempt.retry_after = math.ceil(min(_MAX_RETRY + 1, retry))
            if code == 429:
                try:
                    attempt.limited_origin = origin_key(str(response.url))
                except (RuntimeError, ValueError, AttributeError):
                    pass
    return reason


def note_exception(exc: BaseException) -> None:
    from miramedia.indexers.http_retry import IndexerDeadlineError

    if isinstance(exc, InvalidResponseError):
        note_failure(exc.reason)
    elif isinstance(exc, (TimeoutError, httpx2.TimeoutException, IndexerDeadlineError)):
        note_failure("timeout")
    elif isinstance(exc, httpx2.HTTPStatusError):
        note_response(exc.response)
    elif isinstance(exc, (ParseError, ValueError, KeyError)):
        note_failure("drift")
    elif isinstance(exc, (OSError, httpx2.TransportError)):
        note_failure("transport")
    elif (attempt := current()) and not attempt.reason:
        note_failure("error")


def note_report(report: ReadReport) -> None:
    attempt = current()
    if attempt is None or stopped():
        return
    attempt.report = report.model_copy(
        update={"operation": attempt.operation, "category": attempt.category}
    )
    if report.status in ("review", "drift"):
        attempt.reason = report.status
    else:
        attempt.reason = None
        attempt.retry_after = None


def validate(site: str, body: object) -> None:
    """Reject a broken mirror before it can displace a known working one."""
    if current() is None:
        return
    report = inspect_body(site, body)
    note_report(report)
    if report.status in ("review", "drift"):
        raise InvalidResponseError(report.status)


def emit(name: str, outcome: SiteOutcome) -> None:
    if outcome.operation == "search":
        inc_site_search(name, outcome.reason)


def claim(
    row: IndexerSiteHealth,
    siblings: Sequence[IndexerSiteHealth],
    *,
    now: datetime,
    timeout: float,
    limit: int,
    manual: bool = False,
    origin_until: datetime | None = None,
) -> Lease:
    """Call under the site's row lock. Leases are small JSON maps of UUID to expiry."""
    operation: Operation = "latest" if row.operation == "latest" else "search"
    count = 0
    for sibling in siblings:
        sibling.leases = {
            k: v for k, v in (sibling.leases or {}).items() if v > now.timestamp()
        }
        count += len(sibling.leases)
        if str(sibling.probe_owner) not in sibling.leases:
            sibling.probe_owner = None
        if sibling.rate_limited_until and sibling.rate_limited_until > (
            origin_until or now
        ):
            origin_until = sibling.rate_limited_until
    until = row.next_allowed_at
    reason = None
    if origin_until and origin_until > now:
        reason, until = "rate_limit", origin_until
    elif until and until > now and not manual:
        reason = "cooldown"
    elif count >= limit or row.probe_owner or ((until or manual) and row.leases):
        reason = "saturated"
    lease = Lease(
        row.site_id,
        operation,
        row.revision,
        sequence=(row.issued or 0) + 1,
        reason=reason,
        manual=manual,
        refresh=bool(manual or row.consecutive_failures or until),
        until=until,
    )
    if reason:
        return lease
    row.issued = lease.sequence
    row.leases = {
        **(row.leases or {}),
        str(lease.attempt_id): now.timestamp() + timeout + 5,
    }
    if until or manual:
        row.probe_owner = lease.attempt_id
    return lease


def _evidence(row: IndexerSiteHealth, report: ReadReport | None) -> None:
    if not report:
        return
    summary = report.model_dump(mode="json")
    if row.report and row.report.get("parser_revision") != report.parser_revision:
        row.mismatch_count = 0
    row.report = summary
    if report.status in {"drift", "review"}:
        row.mismatch_count = min(2, (row.mismatch_count or 0) + 1)
    elif report.container != "capabilities":
        row.mismatch_count = 0
        changed = (
            row.baseline
            and row.baseline.get("parser_revision") != report.parser_revision
        )
        if not row.baseline or (report.status == "valid" and not changed):
            row.baseline = summary


def baseline_review_id(row: IndexerSiteHealth) -> str | None:
    """Identify the exact completed read. A new read invalidates an open review."""
    if (
        not row.baseline
        or not row.report
        or row.consecutive_failures
        or row.report.get("status") != "valid"
        or row.last_reason not in _GOOD
        or row.baseline.get("parser_revision") == row.report.get("parser_revision")
    ):
        return None
    key = f"{row.site_id}:{row.operation}:{row.revision}:{row.completed}"
    return hashlib.sha256(key.encode()).hexdigest()


def review_baseline(row: IndexerSiteHealth, review_id: str) -> bool:
    if not review_id or baseline_review_id(row) != review_id:
        return False
    row.baseline = row.report
    return True


async def accept_baseline(
    db: AsyncSession, site_id: UUID, operation: Operation, review_id: str
) -> bool:
    site = await _lock_site(db, site_id)
    if site is None:
        return False
    row = await db.get(IndexerSiteHealth, (site_id, operation))
    return bool(
        row and site.config_revision == row.revision and review_baseline(row, review_id)
    )


def finish(
    row: IndexerSiteHealth,
    lease: Lease,
    reason: str,
    *,
    now: datetime,
    retry_after: int | None = None,
    report: ReadReport | None = None,
    retain_slot: bool = False,
) -> bool:
    """Accept active reads once. An older read cannot reset a newer failure."""
    if (
        row.revision != lease.revision
        or row.site_id != lease.site_id
        or row.operation != lease.operation
    ):
        return False
    key = str(lease.attempt_id)
    active = row.leases or {}
    expires = active.get(key, 0)
    if not retain_slot:
        row.leases = {k: v for k, v in active.items() if k != key}
        if row.probe_owner == lease.attempt_id:
            row.probe_owner = None
    if expires <= now.timestamp() or reason == "cancelled":
        return False
    completed = row.completed or 0
    if lease.sequence == completed:
        return False
    older = lease.sequence < completed
    if older and reason not in _ACCESS:
        # Independent searches can finish in reverse order. Return their
        # matches to their owners without reversing the latest health state.
        if reason in {"results", "cached"}:
            return True
        if reason in _GOOD or row.last_reason in _GOOD:
            return False
    if reason == "cached":
        return True
    row.completed = max(lease.sequence, row.completed or 0)
    # A failed search may not have reached the RSS parser. Capabilities
    # alone cannot establish recovery or replace the last RSS report.
    if (
        report
        and report.container == "capabilities"
        and reason == "tested"
        and (
            row.consecutive_failures
            or (row.report and row.report.get("container") == "rss")
        )
    ):
        row.last_test_success_at = now
        return True
    if not older and (reason in _GOOD or reason in {"drift", "review"}):
        _evidence(row, report)
    if reason in _GOOD:
        if lease.manual:
            row.last_test_success_at = now
        elif reason == "empty":
            row.last_empty_at = now
        if row.first_failure_at:
            row.previous_reason = row.last_reason
            row.recovered_at = now
        row.first_failure_at = None
        row.last_valid_at = now
        row.consecutive_failures = 0
        row.next_allowed_at = None
    else:
        row.first_failure_at = row.first_failure_at or now
        row.consecutive_failures = min((row.consecutive_failures or 0) + 1, 1_000_000)
        delay = next_hold(row.consecutive_failures, retry_after)
        if reason in {"denied", "authentication", "challenge"}:
            delay = max(900, delay)
        if reason == "rate_limit":
            delay = max(delay, retry_after or 60)
        until = _PAUSED if delay > _MAX_RETRY else now + timedelta(seconds=delay)
        if delay:
            row.next_allowed_at = max(row.next_allowed_at or now, until)
        if reason == "rate_limit":
            row.rate_limited_until = max(row.rate_limited_until or now, until)
    if not older or reason in _ACCESS:
        row.last_reason = reason
    return True


async def _lock_site(db: AsyncSession, site_id: UUID) -> IndexerSite | None:
    # All health writes, including changes of configuration, acquire this lock first.
    return await db.scalar(
        select(IndexerSite).where(IndexerSite.id == site_id).with_for_update()
    )


async def _limit(db: AsyncSession, key: str, until: datetime) -> None:
    statement = insert(IndexerOriginLimit).values(origin_key=key, until=until)
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[IndexerOriginLimit.origin_key],
            set_={
                "until": func.greatest(
                    IndexerOriginLimit.until, statement.excluded.until
                )
            },
        )
    )


async def reserve(
    site_id: UUID,
    operation: Operation,
    revision: int,
    budget_seconds: float,
    *,
    manual: bool = False,
) -> Lease:
    """Use database time and release the row lock before doing any HTTP work."""
    if database.SessionLocalBackground is None:
        # Offline, database-free adapters.
        return Lease(site_id, operation, revision, manual=manual)
    async with database.background_session() as db:
        site = await _lock_site(db, site_id)
        if not site or site.config_revision != revision or not (site.enabled or manual):
            return Lease(site_id, operation, revision, reason="superseded")
        now = await db.scalar(select(func.clock_timestamp()))
        assert now is not None  # noqa: S101
        existing = list(
            (
                await db.scalars(
                    select(IndexerSiteHealth).where(
                        IndexerSiteHealth.site_id == site_id
                    )
                )
            ).all()
        )
        for item in existing:
            if item.revision != revision:
                await db.delete(item)
        siblings = [s for s in existing if s.revision == revision]
        if len(siblings) != len(existing):
            await db.flush()
        row = next((s for s in siblings if s.operation == operation), None)
        if row is None:
            row = IndexerSiteHealth(
                site_id=site_id, operation=operation, revision=revision
            )
            db.add(row)
            siblings.append(row)
        origins = {origin_key(url) for url in [site.url, *site.available_urls]}
        until = await db.scalar(
            select(func.max(IndexerOriginLimit.until)).where(
                IndexerOriginLimit.origin_key.in_(origins),
                IndexerOriginLimit.until > now,
            )
        )
        lease = claim(
            row,
            siblings,
            now=now,
            timeout=budget_seconds,
            limit=1 if site.name in _DETAIL_SITES else 2,
            manual=manual,
            origin_until=until,
        )
        if site.site_type == "native" and site.name == "bangumi" and not lease.reason:
            await _limit(db, origin_key(site.url), now + timedelta(seconds=4))
        return lease


async def complete(
    lease: Lease, outcome: SiteOutcome, *, retain_slot: bool = False
) -> bool:
    """Commit only the exact attempt and settings revision that did the read."""
    if (
        lease.reason
        or lease.attempt_id != outcome.attempt_id
        or lease.site_id != outcome.site_id
        or lease.operation != outcome.operation
    ):
        return False
    if database.SessionLocalBackground is None:
        return True
    async with database.background_session() as db:
        site = await _lock_site(db, lease.site_id)
        if not site or site.config_revision != lease.revision:
            return False
        row = await db.get(IndexerSiteHealth, (lease.site_id, lease.operation))
        if row is None:
            return False
        now = await db.scalar(select(func.clock_timestamp()))
        assert now is not None  # noqa: S101
        if not finish(
            row,
            lease,
            outcome.reason,
            now=now,
            retry_after=outcome.retry_after,
            report=outcome.report,
            retain_slot=retain_slot,
        ):
            return False
        if outcome.reason == "rate_limit" and row.rate_limited_until:
            await _limit(
                db,
                outcome.limited_origin or origin_key(site.url),
                row.rate_limited_until,
            )
        if lease.manual:
            site.last_test_at = now
            site.last_test_status = "ok" if outcome.reason in _GOOD else "error"
        elif (
            outcome.result_count
            and lease.operation == "search"
            and outcome.reason != "cached"
        ):
            site.last_success_at = now
        return True


async def attach_health(db: AsyncSession, sites: list[IndexerSiteRead]) -> None:
    """One bounded batch for the admin list. Never run a test when rendering."""
    from miramedia.indexers.schemas import SiteHealthRead

    by_id: dict[UUID, IndexerSiteRead] = {site.id: site for site in sites}
    if not by_id:
        return
    # Include sites with no health history. A peer on the same origin can
    # have received a 429 even before this site's first request.
    pairs = [
        (site.id, key)
        for site in sites
        for key in {origin_key(url) for url in (site.url, *site.available_urls)}
    ]
    origins = values(
        column("site_id", Uuid()), column("key", String(64)), name="origins"
    ).data(pairs)
    effective = (
        select(
            origins.c.site_id, func.max(IndexerOriginLimit.until).label("held_until")
        )
        .select_from(origins)
        .outerjoin(
            IndexerOriginLimit,
            (IndexerOriginLimit.origin_key == origins.c.key)
            & (IndexerOriginLimit.until > func.now()),
        )
        .group_by(origins.c.site_id)
        .subquery()
    )
    rows = await db.execute(
        select(effective.c.site_id, effective.c.held_until, IndexerSiteHealth)
        .select_from(effective)
        .outerjoin(IndexerSiteHealth, IndexerSiteHealth.site_id == effective.c.site_id)
        .order_by(IndexerSiteHealth.operation.desc())
    )
    for site_id, until, row in rows:
        site = by_id[site_id]
        if row and site.config_revision == row.revision:
            summary = SiteHealthRead.model_validate(row)
            summary.review_id = baseline_review_id(row)
            if until:
                summary.rate_limited_until = max(
                    summary.rate_limited_until or until, until
                )
                summary.next_allowed_at = max(summary.next_allowed_at or until, until)
            site.health.append(summary)
        elif until and not site.health:
            site.health.append(
                SiteHealthRead(
                    operation="search",
                    consecutive_failures=0,
                    last_reason="rate_limit",
                    rate_limited_until=until,
                    next_allowed_at=until,
                )
            )


async def cleanup_health(db: AsyncSession) -> None:
    from sqlalchemy import delete, update

    await db.execute(
        delete(IndexerOriginLimit).where(IndexerOriginLimit.until <= func.now())
    )
    await db.execute(
        update(IndexerSiteHealth)
        .where(IndexerSiteHealth.recovered_at < func.now() - timedelta(days=30))
        .values(previous_reason=None, recovered_at=None)
    )
