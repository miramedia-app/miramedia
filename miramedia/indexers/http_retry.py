"""Deadline-aware GET retries for native indexer HTTP clients.

Small, idempotent policy: at most one retry per origin/path by default, bounded
backoff, and a shared monotonic deadline across mirrors/paths/detail fetches.
"""

from __future__ import annotations

import logging
import os
import random
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urljoin, urlsplit

import httpx2

from miramedia.indexers import health
from miramedia.indexers.contracts import InvalidResponseError

if TYPE_CHECKING:
    from collections.abc import Mapping

log = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = frozenset({408, 425, 429, 502, 503, 504})

DEFAULT_MAX_RETRIES = 1
DEFAULT_BASE_DELAY = 0.5
DEFAULT_CAP_DELAY = 2.0

# Absolute ceiling on server-directed Retry-After waits. A hostile/broken host
# must not be able to pin a fan-out worker thread in time.sleep for hours.
MAX_RETRY_AFTER = 30.0

_RETRY_AFTER_SECONDS_RE = re.compile(r"^\d+$")


class IndexerDeadlineError(Exception):
    """Raised when the shared indexer fan-out deadline is exhausted."""


def indexer_fanout_deadline_seconds() -> float:
    return float(os.getenv("MIRAMEDIA_INDEXER_FANOUT_TIMEOUT", "300"))


def indexer_fanout_deadline(
    *,
    monotonic: Callable[[], float] = time.monotonic,
) -> float:
    desired = monotonic() + indexer_fanout_deadline_seconds()
    attempt = health.current()
    return min(desired, attempt.deadline) if attempt and attempt.deadline else desired


def parse_retry_after(
    value: str | None,
    *,
    now: datetime | None = None,
) -> float | None:
    """Parse ``Retry-After`` as delta-seconds or HTTP-date; return seconds or None."""
    if not value:
        return None
    trimmed = value.strip()
    if _RETRY_AFTER_SECONDS_RE.fullmatch(trimmed):
        return float(trimmed)
    try:
        retry_at = parsedate_to_datetime(trimmed)
    except (TypeError, ValueError, OverflowError):
        return None
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=UTC)
    reference = now or datetime.now(UTC)
    return max(0.0, (retry_at - reference).total_seconds())


def backoff_delay(
    attempt: int,
    base_delay: float,
    cap_delay: float,
    *,
    retry_after: float | None = None,
    rand: Callable[[], float] = random.random,
) -> float:
    """Bounded full jitter; honor server ``Retry-After`` as a floor, capped at ``MAX_RETRY_AFTER``."""
    exp = min(cap_delay, base_delay * (2**attempt))
    jittered = rand() * exp
    if retry_after is not None:
        return min(max(jittered, retry_after), MAX_RETRY_AFTER)
    return jittered


def should_fast_fail_response(response: httpx2.Response) -> bool:
    """Cloudflare/DDOS challenge pages must not be retried on the plain path."""
    from miramedia.cloudflare.challenge import is_cloudflare_challenge

    if is_cloudflare_challenge(cast(Any, response)):
        return True

    if response.status_code == 503:
        server = response.headers.get("server", "").lower()
        if "ddos-guard" in server or "cloudflare" in server:
            return True
    return False


def _remaining_budget(
    deadline: float | None,
    monotonic: Callable[[], float],
) -> float | None:
    if deadline is None:
        return None
    return deadline - monotonic()


def _clamp_timeout(
    timeout: float | httpx2.Timeout | None,
    remaining: float | None,
) -> float | httpx2.Timeout | None:
    if remaining is None:
        return timeout
    if remaining <= 0:
        return 0.0
    if timeout is None:
        return remaining
    if isinstance(timeout, httpx2.Timeout):
        return timeout
    return min(float(timeout), remaining)


def _wait(
    delay: float,
    *,
    deadline: float | None,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> bool:
    remaining = _remaining_budget(deadline, monotonic)
    if remaining is not None:
        if remaining <= 0:
            return False
        delay = min(delay, remaining)
    if delay > 0:
        sleep(delay)
    return not (deadline is not None and monotonic() >= deadline)


MAX_RESPONSE_BYTES = 4 * 1024 * 1024


def same_origin(target: str, original: str) -> None:
    parts = urlsplit(target)
    if (
        parts.username is not None
        or not parts.hostname
        or "\\" in parts.netloc
        or parts.scheme not in {"http", "https"}
        or health.origin_key(target) != health.origin_key(original)
    ):
        raise InvalidResponseError(reason="unsafe_redirect")


def bounded_request(
    client: httpx2.Client,
    url: str,
    *,
    timeout: float | httpx2.Timeout | None,
    deadline: float | None = None,
    validate_redirect: Callable[[str, str], None] = same_origin,
    params: Mapping[str, object] | None = None,
    data: dict | None = None,
    json: dict | None = None,
    headers: Mapping[str, str] | None = None,
) -> httpx2.Response:
    """Check each redirect before sending it. Never redirect a POST or forward params."""
    if health.stopped():
        raise IndexerDeadlineError
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or "\\" in parsed.netloc
    ):
        raise InvalidResponseError(reason="unsafe_redirect")
    method = "POST" if data is not None or json is not None else "GET"
    if not isinstance(client, httpx2.Client):
        # Transport adapters without streaming must implement the same byte cap.
        if method == "GET":
            return client.get(url, params=cast(Any, params), timeout=timeout)
        if data is not None:
            return client.post(url, data=data, timeout=timeout, follow_redirects=False)
        return client.post(
            url, json=json, headers={"Accept": "application/json"}, timeout=timeout
        )
    target = url
    attempt = health.current()
    if attempt and attempt.deadline is not None:
        deadline = min(deadline or attempt.deadline, attempt.deadline)
    for _ in range(5):
        if health.stopped():
            raise IndexerDeadlineError
        remaining = _remaining_budget(deadline, time.monotonic)
        if remaining is not None and remaining <= 0:
            raise IndexerDeadlineError
        with client.stream(
            method,
            target,
            params=cast(Any, params),
            data=data,
            json=json,
            headers={**(headers or {}), "Accept-Encoding": "identity"},
            timeout=_clamp_timeout(timeout, remaining),
            follow_redirects=False,
        ) as response:
            if attempt and (
                response.status_code in (401, 429, 451)
                or response.headers.get("cf-mitigated", "").lower() == "challenge"
                or (
                    response.status_code == 403
                    and "cloudflare" not in response.headers.get("server", "").lower()
                )
            ):
                # Respect a denial or server delay without reading the error page.
                raise InvalidResponseError(health.note_response(response) or "denied")
            if response.is_redirect:
                if method != "GET" or not response.headers.get("location"):
                    raise InvalidResponseError(reason="unsafe_redirect")
                target = urljoin(str(response.url), response.headers["location"])
                if urlsplit(target).username is not None:
                    raise InvalidResponseError(reason="unsafe_redirect")
                try:
                    validate_redirect(str(httpx2.URL(target)), url)
                except (RuntimeError, ValueError) as exc:
                    raise InvalidResponseError(reason="unsafe_redirect") from exc
                params = None
                continue
            body = bytearray()
            for chunk in response.iter_bytes(chunk_size=65536):
                if health.stopped() or (
                    deadline is not None and time.monotonic() >= deadline
                ):
                    raise IndexerDeadlineError
                if response.status_code >= 400:
                    # Challenge detection needs only the first 2 KiB.
                    body.extend(chunk[:8192])
                    break
                if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise InvalidResponseError(reason="too_large")
                body.extend(chunk)
            reply_headers = dict(response.headers)
            for key in (
                "content-encoding",
                "content-length",
                "transfer-encoding",
                "set-cookie",
            ):
                reply_headers.pop(key, None)
            return httpx2.Response(
                response.status_code,
                content=bytes(body),
                headers=reply_headers,
                request=response.request,
            )
    raise InvalidResponseError(reason="unsafe_redirect")


def indexer_get(
    client: httpx2.Client,
    url: str,
    *,
    params: Mapping[str, object] | None = None,
    timeout: float | httpx2.Timeout | None = None,
    deadline: float | None = None,
    validate_redirect: Callable[[str, str], None] = same_origin,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_delay: float = DEFAULT_BASE_DELAY,
    cap_delay: float = DEFAULT_CAP_DELAY,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    rand: Callable[[], float] = random.random,
    now: datetime | None = None,
) -> httpx2.Response:
    """GET with bounded transient retries, respecting a shared monotonic deadline."""
    last_exc: Exception | None = None

    for attempt in range(max_retries + 1):
        remaining = _remaining_budget(deadline, monotonic)
        if remaining is not None and remaining <= 0:
            msg = "shared indexer deadline exhausted before request"
            raise IndexerDeadlineError(msg)

        req_timeout = _clamp_timeout(timeout, remaining)
        try:
            response = bounded_request(
                client,
                url,
                params=params,
                timeout=req_timeout,
                validate_redirect=validate_redirect,
                deadline=deadline,
            )
        except (InvalidResponseError, IndexerDeadlineError) as exc:
            health.note_exception(exc)
            raise
        except Exception as exc:
            health.note_exception(exc)
            last_exc = exc
            if attempt >= max_retries:
                raise
            delay = backoff_delay(
                attempt,
                base_delay,
                cap_delay,
                rand=rand,
            )
            if not _wait(
                delay,
                deadline=deadline,
                monotonic=monotonic,
                sleep=sleep,
            ):
                msg = "shared indexer deadline exhausted during transport retry wait"
                raise IndexerDeadlineError(msg) from exc
            continue

        reason = health.note_response(response)
        if health.current() is not None and reason in {
            "denied",
            "challenge",
            "authentication",
            "rate_limit",
        }:
            raise InvalidResponseError(reason)
        if should_fast_fail_response(response):
            return response

        if response.status_code not in RETRYABLE_STATUS_CODES:
            return response

        if attempt >= max_retries:
            return response

        retry_after_header = response.headers.get("retry-after")
        retry_after = parse_retry_after(retry_after_header, now=now)
        if retry_after is not None and retry_after > MAX_RETRY_AFTER:
            # The host asks for a longer wait than one search can spend (an
            # outage, not a blip): a retry now cannot work, so fail at once
            # instead of pinning the worker for the capped sleep.
            return response
        delay = backoff_delay(
            attempt,
            base_delay,
            cap_delay,
            retry_after=retry_after,
            rand=rand,
        )
        if not _wait(
            delay,
            deadline=deadline,
            monotonic=monotonic,
            sleep=sleep,
        ):
            msg = "shared indexer deadline exhausted during HTTP retry wait"
            raise IndexerDeadlineError(msg)

    if last_exc is not None:
        raise last_exc
    msg = "indexer_get exhausted retries without a response"
    raise RuntimeError(msg)
