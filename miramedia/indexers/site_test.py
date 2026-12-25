"""Connectivity test for one indexer site (used by the SSE test endpoint)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

import httpx2

from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.schemas import (
    IndexerSiteId,
    IndexerSiteRead,
    IndexerSiteTestResult,
    IndexerSiteUpdate,
)

log = logging.getLogger(__name__)


def _log_safe_origin(url: str) -> str:
    from urllib.parse import urlparse

    try:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.hostname:
            return "<redacted-url>"
        host = parsed.hostname
        if ":" in host:
            host = f"[{host}]"
        if parsed.port is not None:
            host = f"{host}:{parsed.port}"
    except ValueError:
        return "<redacted-url>"
    else:
        return f"{parsed.scheme}://{host}"


# Whole-op cap for the CF solve a connectivity test drives. We let the test
# run a GENUINE solve (so the result reflects what real searches will get) but
# bound it to the solve budget rather than the full ``total_timeout_seconds``
# (≈580s, which front-loads a 240s cold-browser-launch worst case). The browser
# is normally pre-warmed, so this covers page-load + the full solve loop. Must
# stay under the dev proxy's ``proxyTimeout`` (web/next.config.ts) so the proxy
# waits for the backend instead of resetting the socket into a 500.
_TEST_CF_SOLVE_TIMEOUT_SECONDS = 180.0

_FOREIGN_REDIRECT_MESSAGE = "Redirected to a domain that is not a configured mirror"


async def run_site_test(  # noqa: C901
    site: IndexerSiteRead,
    site_id: IndexerSiteId,
    repo: IndexerRepository,
    progress: Callable[[str], None] | None = None,
) -> IndexerSiteTestResult:
    log_url = _log_safe_origin(site.url) if site.site_type == "torznab" else None

    def _emit(msg: str) -> None:
        if progress is not None:
            progress(msg)

    _emit(f"Connecting to {site.url}…")

    # For preloaded native sites the class is the source of truth for both the
    # Cloudflare flag and what URL is representative to probe. Probing the bare
    # root misreads sites whose root is Cloudflare-gated while their data
    # endpoint serves fine (e.g. apibay.org/ 403s, apibay.org/q.php?q= is 200).
    from miramedia.indexers.sites import get_preloaded_sites
    from miramedia.indexers.sites.base import _get_http_client

    site_cls = (
        get_preloaded_sites().get(site.name) if site.site_type != "torznab" else None
    )

    # Native sites carry mirror lists (e.g. 1337x has .to/.st/.ws fallbacks).
    # The primary may be Cloudflare-walled while a mirror serves plain HTTP, so
    # probe every mirror before concluding the site is unreachable — matches the
    # real search's mirror failover. Use the DB list the UI manages (falling
    # back to the class default for any pre-seed row), so a connectivity test
    # reflects exactly the mirrors the live search will try.
    probe_urls: list[str] = [site.url]
    tracker = site_cls() if site_cls is not None else None
    if tracker is not None:
        tracker.url = site.url
        if available_urls := getattr(site, "available_urls", None):
            tracker.mirror_urls = available_urls
        seen = {site.url.rstrip("/")}
        for mirror in tracker.mirror_urls:
            normalized = mirror.rstrip("/")
            if normalized and normalized not in seen:
                seen.add(normalized)
                probe_urls.append(mirror)

    # The same client as a search, so the test gets the same answer.
    client = _get_http_client()

    def _probe(base_url: str) -> httpx2.Response:
        if site.site_type == "torznab":
            params = {"t": "caps"}
            if site.api_key:
                params["apikey"] = site.api_key
            return client.get(base_url, params=params, timeout=15)
        test_path = getattr(site_cls, "test_path", "") or ""
        probe_url = base_url.rstrip("/") + test_path if test_path else base_url
        return client.get(probe_url, timeout=15)

    try:
        from miramedia.cloudflare import get_cloudflare_bypass, is_cloudflare_challenge

        # Probe every mirror with plain HTTP. First non-challenged 2xx wins; a
        # Cloudflare-walled or errored mirror doesn't abort the sweep — we fall
        # through to the next one, and only reach for the bypass if every
        # reachable mirror is CF-gated.
        # None until the active URL answers. Silence says nothing about Cloudflare.
        first_cf_detected: bool | None = None
        challenged_urls: list[str] = []
        working_url: str | None = None
        working_response: httpx2.Response | None = None
        last_bad_response: httpx2.Response | None = None
        last_error_message: str | None = None

        for idx, base_url in enumerate(probe_urls):
            try:
                response = await asyncio.to_thread(_probe, base_url)
            except httpx2.TimeoutException:
                log.warning(
                    "Indexer test %s (%s): mirror timed out (15s)",
                    site.name,
                    log_url or base_url,
                )
                last_error_message = "Connection timed out"
                continue
            except httpx2.TransportError as exc:
                # Never log the exception itself: for torznab probes the error
                # text can contain the full URL including the
                # ``apikey`` query parameter, and logs are persisted to the DB.
                log.warning(
                    "Indexer test %s (%s): mirror connection error (%s)",
                    site.name,
                    log_url or base_url,
                    type(exc).__name__,
                )
                last_error_message = "Connection failed — check the URL"
                continue

            if tracker is not None:
                try:
                    tracker._require_tracker_origin(str(response.url), base_url)
                except RuntimeError:
                    log.warning(
                        "Indexer test %s (%s): mirror redirects to another domain",
                        site.name,
                        base_url,
                    )
                    last_error_message = _FOREIGN_REDIRECT_MESSAGE
                    continue

            cf = is_cloudflare_challenge(response)
            if idx == 0:
                first_cf_detected = cf
            if not cf and response.is_success:
                working_url = base_url
                working_response = response
                break
            if cf:
                _emit(f"Cloudflare challenge detected at {base_url}")
                challenged_urls.append(base_url)
            else:
                last_bad_response = response
                last_error_message = (
                    f"HTTP {response.status_code}: {response.reason_phrase}"
                )

        # Persist the Cloudflare flag. For preloaded native sites trust the
        # class declaration — a single probe can't decide it (a 200 now doesn't
        # mean never-challenged; a gated landing page doesn't mean the data
        # endpoint is walled). Fall back to primary-probe detection otherwise.
        flag_value = (
            site_cls.cloudflare_protected if site_cls is not None else first_cf_detected
        )
        if flag_value is not None and site.cloudflare_protected != flag_value:
            await repo.update_site(
                site_id, IndexerSiteUpdate(cloudflare_protected=flag_value)
            )

        if working_response is not None:
            if working_url and working_url.rstrip("/") != site.url.rstrip("/"):
                log.info(
                    "Indexer test %s: OK via mirror %s (HTTP %s)",
                    site.name,
                    working_url,
                    working_response.status_code,
                )
                return IndexerSiteTestResult(
                    success=True,
                    message=f"Successfully connected to {site.name} via mirror {working_url}",
                    cloudflare_detected=bool(challenged_urls),
                )
            log.info(
                "Indexer test %s (%s): OK (HTTP %s)",
                site.name,
                log_url or site.url,
                working_response.status_code,
            )
            return IndexerSiteTestResult(
                success=True,
                message=f"Successfully connected to {site.name}",
                cloudflare_detected=False,
            )

        if challenged_urls:
            bypass = get_cloudflare_bypass()
            if not bypass.config.enabled:
                log.warning(
                    "Indexer test %s: Cloudflare detected on every reachable mirror "
                    "(%s) but bypass is disabled",
                    site.name,
                    [log_url or url for url in challenged_urls],
                )
                return IndexerSiteTestResult(
                    success=False,
                    message=(
                        f"{site.name} is behind Cloudflare on every reachable mirror "
                        "and the Cloudflare bypass is disabled. Enable it in System "
                        "Settings."
                    ),
                    cloudflare_detected=True,
                    cloudflare_solved=False,
                )
            from urllib.parse import urlparse

            for cf_url in challenged_urls:
                domain = urlparse(cf_url).netloc
                if bypass.get_cached_session(domain):
                    log.info(
                        "Indexer test %s (%s): OK via cached CF bypass",
                        site.name,
                        log_url or cf_url,
                    )
                    _emit("Using cached Cloudflare session")
                    return IndexerSiteTestResult(
                        success=True,
                        message=f"Successfully connected to {site.name} (using cached Cloudflare bypass)",
                        cloudflare_detected=True,
                        cloudflare_solved=True,
                    )

            # Drive a genuine solve on the first challenged mirror, bounded so
            # the request finishes before the dev proxy's timeout (see
            # _TEST_CF_SOLVE_TIMEOUT_SECONDS). The frontend streams progress
            # over SSE and shows the live phase, then the real pass/fail. Only a
            # page from another domain moves on to the next mirror.
            deadline = time.monotonic() + _TEST_CF_SOLVE_TIMEOUT_SECONDS
            failure = (
                f"Connection failed — couldn't clear {site.name}'s Cloudflare challenge"
            )
            for target in challenged_urls:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                page = await asyncio.to_thread(
                    bypass.solve, target, remaining, progress
                )
                if page is None:
                    break
                if tracker is not None and page.final_url:
                    try:
                        tracker._require_tracker_origin(page.final_url, target)
                    except RuntimeError:
                        failure = _FOREIGN_REDIRECT_MESSAGE
                        continue
                log.info(
                    "Indexer test %s (%s): OK via fresh CF bypass",
                    site.name,
                    log_url or target,
                )
                return IndexerSiteTestResult(
                    success=True,
                    message=f"Successfully connected to {site.name}",
                    cloudflare_detected=True,
                    cloudflare_solved=True,
                )
            log.warning(
                "Indexer test %s (%s): FAILED — Cloudflare bypass returned no "
                "usable page within %.0fs",
                site.name,
                log_url or challenged_urls[0],
                _TEST_CF_SOLVE_TIMEOUT_SECONDS,
            )
            return IndexerSiteTestResult(
                success=False,
                message=failure,
                cloudflare_detected=True,
                cloudflare_solved=False,
            )

        if last_bad_response is not None:
            log.warning(
                "Indexer test %s: FAILED — HTTP %s %s",
                site.name,
                last_bad_response.status_code,
                last_bad_response.reason_phrase,
            )
            return IndexerSiteTestResult(
                success=False,
                message=last_error_message
                or f"HTTP {last_bad_response.status_code}: {last_bad_response.reason_phrase}",
            )

        log.warning(
            "Indexer test %s: FAILED — no reachable mirror (%s)",
            site.name,
            last_error_message or "connection error",
        )
        return IndexerSiteTestResult(
            success=False,
            message=last_error_message or "Connection failed — check the URL",
        )

    except httpx2.HTTPError as exc:
        log.warning(
            "Indexer test %s (%s): FAILED — request error (%s)",
            site.name,
            log_url or site.url,
            type(exc).__name__,
        )
        return IndexerSiteTestResult(
            success=False,
            message="Unexpected error — see server logs",
        )
    except Exception as exc:  # noqa: BLE001
        log.error(  # noqa: TRY400 — the traceback can contain URL credentials
            "Indexer test %s (%s): FAILED — unexpected error (%s)",
            site.name,
            log_url or site.url,
            type(exc).__name__,
        )
        return IndexerSiteTestResult(
            success=False,
            message="Unexpected error — see server logs",
        )
