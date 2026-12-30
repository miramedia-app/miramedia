"""Read-only indexer diagnostics. No session replay, challenge solver or cloud fallback."""

from __future__ import annotations

import asyncio
import logging
import time
from http import HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from miramedia.indexers import health
from miramedia.indexers.contracts import InvalidResponseError, inspect_body
from miramedia.indexers.http_retry import bounded_request, same_origin
from miramedia.indexers.schemas import IndexerSiteTestResult
from miramedia.indexers.sites import get_preloaded_sites
from miramedia.indexers.sites.base import _log_safe_url

if TYPE_CHECKING:
    from collections.abc import Callable

    from miramedia.indexers.repository import IndexerRepository
    from miramedia.indexers.schemas import IndexerSiteId, IndexerSiteRead
    from miramedia.indexers.sites.base import BaseSite

log = logging.getLogger(__name__)
_log_safe_origin = _log_safe_url
_TEST_SECONDS = 30
_MESSAGES = {
    "challenge": "Access challenge. Use the provider's API, RSS feed or supported sign-in.",
    "authentication": "Sign in again or check the API key.",
    "api_error": "The provider returned an API error.",
    "rate_limit": "The provider asked us to wait. Try again when the rate limit expires.",
    "unsafe_redirect": "Redirected to a domain that is not a configured mirror",
    "timeout": "Connection timed out",
    "drift": "The expected results container is missing.",
    "review": "The provider returned rows, but none passed validation.",
    "transport": "Could not connect to the provider.",
    "too_large": "The response exceeded the size limit.",
    "saturated": "Another search or test is still running.",
    "superseded": "The site settings changed. Refresh and try again.",
}


def _failure(reason: str, status: int | None = None) -> IndexerSiteTestResult:
    message = _MESSAGES.get(reason, "The connection test failed.")
    if (
        reason in {"upstream", "denied", "http_error"}
        and status in HTTPStatus._value2member_map_
    ):
        message = f"HTTP {status}: {HTTPStatus(status).phrase}"
    return IndexerSiteTestResult(
        success=False,
        reason=reason,
        message=message,
        cloudflare_detected=reason == "challenge",
    )


def _probe(
    site: IndexerSiteRead, tracker: BaseSite | None, origin: str, deadline: float
) -> None:
    from miramedia.indexers.sites.base import _get_http_client

    slug = tracker.name if tracker else "torznab"
    url = origin.rstrip("/") + tracker.test_path if tracker else origin
    parsed = urlsplit(url)
    if (
        parsed.username is not None
        or parsed.scheme not in {"http", "https"}
        or not parsed.hostname
    ):
        raise InvalidResponseError(reason="unsafe_redirect")
    check = tracker._require_tracker_origin if tracker else same_origin
    params = None
    body = None
    if not tracker:
        same_origin(url, site.url)
        params = {"t": "caps"}
        if site.api_key:
            params["apikey"] = site.api_key
    elif slug == "knaben":
        body = {
            "search_type": "100%",
            "search_field": "title",
            "query": "Sintel",
            "categories": [3000000],
            "order_by": "seeders",
            "order_direction": "desc",
            "from": 0,
            "size": 1,
            "hide_unsafe": True,
            "hide_xxx": True,
        }
    response = bounded_request(
        _get_http_client(),
        url,
        timeout=min(15, deadline - time.monotonic()),
        deadline=deadline,
        validate_redirect=check,
        params=params,
        json=body,
        data=getattr(tracker, "test_data", None),
    )
    try:
        check(str(response.url or url), url)
    except (RuntimeError, ValueError) as exc:
        raise InvalidResponseError(reason="unsafe_redirect") from exc
    if reason := health.note_response(response):
        raise InvalidResponseError(reason)
    report = inspect_body(slug, response.text, caps=not tracker or slug == "animetosho")
    health.note_report(report)
    if report.status in ("drift", "review"):
        raise InvalidResponseError(report.status)


def _read(
    site: IndexerSiteRead, lease: health.Lease, deadline: float
) -> health.SiteOutcome:
    tracker = None
    origins = (site.url,)
    if site.site_type != "torznab":
        cls = get_preloaded_sites().get(site.name)
        if cls is None:
            return health.Attempt("search", "all", deadline).outcome(lease, 0, "drift")
        tracker = cls()
        tracker.url = site.url
        if urls := getattr(site, "available_urls", None):
            tracker.mirror_urls = urls
        origins = tracker._mirror_list()
    with health.collect(deadline=deadline) as attempt:
        for origin in origins:
            if time.monotonic() >= deadline:
                health.note_failure("timeout")
                break
            try:
                _probe(site, tracker, origin, deadline)
            except Exception as exc:  # noqa: BLE001
                health.note_exception(exc)
                log.debug(
                    "Indexer mirror connection error on %s (%s)",
                    _log_safe_origin(origin),
                    type(exc).__name__,
                )
                if health.stopped():
                    break
            else:
                report = attempt.report
                return attempt.outcome(
                    lease, report.accepted if report else 0, "tested"
                )
        return attempt.outcome(lease, 0, attempt.reason or "error")


async def run_site_test(
    site: IndexerSiteRead,
    site_id: IndexerSiteId,
    repo: IndexerRepository,
    progress: Callable[[str], None] | None = None,
) -> IndexerSiteTestResult:
    """The short, revision-checked health transaction also records the test time."""
    del repo
    lease = await health.reserve(
        site_id,
        "search",
        getattr(site, "config_revision", 1),
        _TEST_SECONDS,
        manual=True,
    )
    if lease.reason:
        return _failure(lease.reason)
    if progress:
        progress("Connecting to the provider…")
    worker = health.ReadWorker()
    deadline = time.monotonic() + _TEST_SECONDS
    try:
        async with asyncio.timeout(_TEST_SECONDS):
            outcome = await worker.run(_read, site, lease, deadline)
    except asyncio.CancelledError:
        await worker.complete(
            lease,
            health.Attempt("search", "all", deadline).outcome(lease, 0, "cancelled"),
        )
        raise
    except TimeoutError:
        outcome = health.Attempt("search", "all", deadline).outcome(lease, 0, "timeout")
    if not await worker.complete(lease, outcome):
        return _failure("superseded")
    if outcome.reason != "tested":
        failure = _failure(outcome.reason, outcome.status)
        failure.report = outcome.report
        return failure
    empty = outcome.report and outcome.report.status == "empty"
    return IndexerSiteTestResult(
        success=True,
        reason="empty" if empty else "tested",
        message="Valid response with no matches."
        if empty
        else "The provider returned a valid response.",
        result_count=outcome.result_count,
        report=outcome.report,
    )
