"""
Integrated Cloudflare challenge bypass using nodriver.

Uses a real (non-headless) Chrome browser with Xvfb to bypass Cloudflare
Turnstile challenges. The approach mirrors FlareSolverr: use keyboard
navigation (TAB + SPACE) to interact with the Turnstile checkbox inside
the cross-origin iframe, since the closed shadow DOM is inaccessible.

Cookies are cached per domain so subsequent requests avoid re-bypassing.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from miramedia.cloudflare import challenge, chromium, nodriver_patches
from miramedia.cloudflare.challenge import ProgressCb, bypass_log_url, emit

if TYPE_CHECKING:
    from miramedia.cloudflare.config import CloudflareConfig
    from miramedia.cloudflare.solvers import CloudflareSolver, SolveResult

log = logging.getLogger(__name__)


# Bypass operation timeouts live on ``CloudflareConfig``
# (browser_launch_timeout_seconds, page_load_timeout_seconds,
# solve_timeout_seconds) so they're settable from the settings UI. Read them
# via ``self.config.*`` at call time.

# Process-wide chromium concurrency cap (env-overridable).
#
# Distinct from the per-bypass-instance ``_get_fetch_semaphore`` (which is
# sized off ``indexers.native.max_concurrent_searches`` and bounds the number
# of concurrent tabs in the shared browser). This outer cap bounds chromium
# *operations* — every solve() acquires it. On a 2GB
# NAS the renderer + GPU + zygote processes for a single tab already cost
# ~150MB; allowing two concurrent challenges risks OOM. Default = 1.
_CHROMIUM_CONCURRENCY = max(1, int(os.getenv("MIRAMEDIA_CHROMIUM_CONCURRENCY", "1")))
_CHROMIUM_SEM: asyncio.Semaphore | None = None


def _get_chromium_sem() -> asyncio.Semaphore:
    """Lazy-init the process-wide chromium semaphore on the running loop.

    Module-level construction would bind it to whichever loop happened to be
    current at import (often none / the wrong one), producing "different
    loop" errors when the bypass worker loop tries to acquire it.
    """
    global _CHROMIUM_SEM
    if _CHROMIUM_SEM is None:
        _CHROMIUM_SEM = asyncio.Semaphore(_CHROMIUM_CONCURRENCY)
    return _CHROMIUM_SEM


class MissingChromiumError(RuntimeError):
    """No Chromium binary is available for the native solver.

    Raised before launch so the caller can log one actionable line (pull the
    ``-cf`` image variant or set ``[cloudflare] browser_path``) instead of a raw
    nodriver ``FileNotFoundError`` traceback on every solve attempt.
    """


@dataclass
class CachedSession:
    cookies: dict[str, str]
    user_agent: str
    expires_at: float


class CloudflareBypass:
    def __init__(
        self, config: CloudflareConfig | Callable[[], CloudflareConfig]
    ) -> None:
        """``config`` can be a function that returns the live settings section."""
        self._read_config: Callable[[], CloudflareConfig] = (
            config if callable(config) else lambda: config
        )
        # The settings that the running shared browser was started with.
        self._browser_key: tuple[str, str, str] | None = None
        self._cache: dict[str, CachedSession] = {}
        self._lock = threading.Lock()
        self._domain_locks: dict[str, threading.Lock] = {}
        # Dedicated asyncio worker (lazy) so all solves share one event loop;
        # see _ensure_worker_loop for why.
        self._worker_lock = threading.Lock()
        self._worker_loop: asyncio.AbstractEventLoop | None = None
        self._worker_thread: threading.Thread | None = None
        # Long-lived chromium instance reused across solves + fetches. Cold
        # starting chromium each fetch costs 5-8s; with this we pay that
        # once per process and every subsequent navigation is ~1s.
        self._shared_browser = None
        self._shared_browser_pid: int | None = None
        # Asyncio gate around ``_ensure_shared_browser`` so concurrent fetches
        # can't race the launch path (only one coroutine starts chromium even
        # if multiple find ``_shared_browser is None`` at once).
        self._launch_lock: asyncio.Lock | None = None
        self._own = chromium.OwnBrowsers()
        # Cross-thread "shared browser is live" gate. threading.Event so it
        # can be awaited from any event loop (lifespan startup gate, etc).
        # Set when ``_ensure_shared_browser_locked`` brings chromium up;
        # cleared on teardown / recycle.
        self._ready_event = threading.Event()
        # Cap concurrent chromium tabs to keep renderer-process count
        # bounded. Sized off the indexer's ``max_concurrent_searches`` —
        # rebuilt lazily so config reloads take effect on the next fetch.
        self._fetch_semaphore: asyncio.Semaphore | None = None
        self._fetch_semaphore_limit: int = 0
        # Recycle the shared chromium periodically. nodriver's ``tab.close()``
        # doesn't always reap the renderer process; over time the chromium
        # subprocess tree grows, exhausts file descriptors, and kills the
        # whole container (DNS resolves stop, asyncpg connections drop, app
        # spins on "connection is lost"). Restarting cleanly every N fetches
        # keeps the FD budget under control.
        self._fetch_count: int = 0
        self._fetch_count_lock = threading.Lock()
        self._max_fetches_per_browser: int = int(
            os.getenv("MIRAMEDIA_BYPASS_MAX_FETCHES", "25")
        )
        # Per-domain circuit breaker. A domain that fails to bypass keeps
        # eating the full ``solve`` timeout (up to 120s) on every retry,
        # and the auto-download sweeps hammer the same dead host repeatedly —
        # minutes of wall-clock burned per sweep, and the long idle gaps that
        # trip the idle-in-transaction reaper. After
        # ``_breaker_threshold`` consecutive failures we OPEN the breaker for
        # ``_breaker_cooldown`` seconds: ``solve`` returns None instantly
        # for that domain instead of launching chromium. A single success
        # (half-open probe after cooldown) resets it.
        self._domain_fail_count: dict[str, int] = {}
        self._domain_open_until: dict[str, float] = {}
        self._breaker_lock = threading.Lock()
        self._breaker_threshold: int = max(
            1, int(os.getenv("MIRAMEDIA_BYPASS_BREAKER_THRESHOLD", "3"))
        )
        self._breaker_cooldown: float = float(
            os.getenv("MIRAMEDIA_BYPASS_BREAKER_COOLDOWN", "600")
        )
        # One-shot: log the "no chromium in this image" hint once, not per solve.
        self._missing_chromium_warned = False

    @property
    def config(self) -> CloudflareConfig:
        return self._read_config()

    @staticmethod
    def _domain_of(url: str) -> str:

        return (urlparse(url).netloc or url).lower()

    def _breaker_is_open(self, domain: str) -> bool:
        """True if ``domain`` is in an open-breaker cooldown window."""
        with self._breaker_lock:
            until = self._domain_open_until.get(domain)
            if until is None:
                return False
            if time.monotonic() >= until:
                # Cooldown elapsed → half-open: allow one probe through.
                del self._domain_open_until[domain]
                return False
            return True

    def _breaker_record_success(self, domain: str) -> None:
        with self._breaker_lock:
            self._domain_fail_count.pop(domain, None)
            self._domain_open_until.pop(domain, None)

    def _breaker_record_failure(self, domain: str) -> None:
        with self._breaker_lock:
            count = self._domain_fail_count.get(domain, 0) + 1
            self._domain_fail_count[domain] = count
            if count >= self._breaker_threshold:
                self._domain_open_until[domain] = (
                    time.monotonic() + self._breaker_cooldown
                )
                log.warning(
                    "Cloudflare bypass circuit breaker OPEN for %s after %d "
                    "consecutive failures; skipping for %.0fs",
                    domain,
                    count,
                    self._breaker_cooldown,
                )

    def invalidate_cache(self, domain: str) -> None:
        """Drop any cached session for ``domain`` so the next solve() call
        actually launches chromium instead of returning a stale empty
        session that triggered the caller's CF challenge in the first
        place."""
        with self._lock:
            self._cache.pop(domain, None)

    def get_cached_session(self, domain: str) -> CachedSession | None:
        with self._lock:
            cached = self._cache.get(domain)
            if cached and cached.expires_at > time.monotonic() and cached.cookies:
                return cached
            if cached:
                del self._cache[domain]
            return None

    # CF cookies that let curl_cffi skip the Turnstile challenge next time.
    # cf_clearance is the durable challenge-pass token (browser-minted);
    # __cf_bm is CF's bot-management cookie, rotated on most responses.
    _CF_COOKIE_NAMES = ("cf_clearance", "__cf_bm")

    def refresh_cache_from_cookies(
        self,
        domain: str,
        cookies: dict[str, str],
        user_agent: str | None = None,
    ) -> None:
        """Fold CF cookies seen on a SUCCESSFUL curl_cffi response back into the
        per-domain cache and bump its TTL.

        When curl_cffi rides through without hitting a challenge, CF still hands
        back (and rotates) ``__cf_bm`` and can refresh ``cf_clearance``. Folding
        those back keeps the shared cache warm so later requests — and a cold
        ``CloudflareSession`` after a restart — keep skipping the browser solve
        instead of re-triggering the Turnstile. Merges onto any existing entry
        (so a browser-minted cf_clearance survives a response that only rotated
        __cf_bm) and only acts when a CF cookie is present, so plain site
        cookies never create a junk entry.
        """
        cf = {k: v for k, v in cookies.items() if k in self._CF_COOKIE_NAMES and v}
        if not cf:
            return
        domain = domain.lower()
        with self._lock:
            existing = self._cache.get(domain)
            merged = dict(existing.cookies) if existing else {}
            merged.update(cf)
            self._cache[domain] = CachedSession(
                cookies=merged,
                user_agent=user_agent or (existing.user_agent if existing else ""),
                expires_at=time.monotonic() + self.config.cookie_ttl_seconds,
            )

    def _get_domain_lock(self, domain: str) -> threading.Lock:
        with self._lock:
            if domain not in self._domain_locks:
                self._domain_locks[domain] = threading.Lock()
            return self._domain_locks[domain]

    def await_pending_solve(self, domain: str, timeout: float | None = None) -> None:
        if timeout is None:
            timeout = self.config.total_timeout_seconds + 10
        domain_lock = self._get_domain_lock(domain)
        if domain_lock.acquire(blocking=False):
            domain_lock.release()
            return
        log.debug("Waiting for in-progress Cloudflare solve for %s", domain)
        if domain_lock.acquire(timeout=timeout):
            domain_lock.release()

    # ------------------------------------------------------------------
    # Small reusable helpers — kept up top to avoid drift between
    # ``_async_solve_locked`` and the challenge flow it drives.
    # ------------------------------------------------------------------

    @staticmethod
    def _check_nodriver() -> bool:
        """Return True if nodriver is importable. Logs once on failure."""
        try:
            import nodriver  # noqa: F401
        except ImportError:
            log.exception("nodriver is not installed")
            return False
        else:
            return True

    @staticmethod
    async def _close_tab(page) -> None:  # noqa: ANN001
        """Close a nodriver Tab without raising. Browser stays alive.

        Bounded: ``page.close()`` is a CDP round-trip that hangs indefinitely
        against a wedged chromium. This runs in the ``finally`` of
        ``_async_solve_locked``; an unbounded hang here would stall the outer
        ``asyncio.wait_for`` (it can't force-cancel an unresponsive CDP await),
        so ``_async_solve`` never returns and never releases ``_CHROMIUM_SEM``
        (cap 1) → all future solves block forever. The 8s cap guarantees the
        finally completes and the semaphore is released even on a dead tab.
        """
        if page is None:
            return
        try:
            close = getattr(page, "close", None)
            if close is None:
                return
            result = close()
            if asyncio.iscoroutine(result):
                await asyncio.wait_for(result, timeout=8)
        except Exception:
            log.debug("Tab close failed", exc_info=True)

    async def _extract_and_cache_cookies(
        self,
        page,  # noqa: ANN001 — nodriver Tab, no static type available
        domain: str,
        deadline: float | None = None,
    ) -> CachedSession:
        """Harvest cookies + UA from a solved page and cache them per-domain.

        Called by the ``solve()`` path so the browser seeds the cf_clearance
        cache. That's what lets later fetches skip chromium and ride the cookie via
        curl_cffi until it expires (``cookie_ttl_seconds``). Caches only when
        a cookie was actually issued; returns the ``CachedSession`` either
        way so callers can report bypass success.
        """
        cookie_dict: dict[str, str] = {}
        # Storage.getCookies returns ALL cookies (no ``urls`` filter) — the
        # filter would drop cf_clearance when CF scoped it to the parent
        # domain or a different path than the solved URL.
        from nodriver import cdp as _cdp

        # Cookies carry no port; ``domain`` does when the URL has one.
        domain_suffix = domain.lstrip(".").lower().partition(":")[0]
        total = 0
        # cf_clearance lands a beat after the challenge interstitial clears,
        # so poll rather than read once and race the Set-Cookie. Break the
        # moment cf_clearance appears; otherwise keep polling until ``deadline``
        # (the leftover of the solve budget — see callers) and proceed with
        # whatever's there. JS-only-gated sites never issue cf_clearance and
        # wait the budget out, then fall through. ``deadline=None`` reads once
        # (no cookie wanted / no budget left). document.cookie can't
        # substitute — cf_clearance is HttpOnly.
        eloop = asyncio.get_event_loop()
        while True:
            try:
                cookies = await asyncio.wait_for(
                    page.send(_cdp.storage.get_cookies()),
                    timeout=10,
                )
            except (TimeoutError, Exception):
                log.debug("CDP cookie extraction failed", exc_info=True)
                cookies = []
            total = len(cookies)
            cookie_dict = {}
            for cookie in cookies:
                cookie_domain = (
                    (getattr(cookie, "domain", "") or "").lstrip(".").lower()
                )
                name = getattr(cookie, "name", None)
                value = getattr(cookie, "value", None)
                if name is None or value is None:
                    continue
                if not cookie_domain or (
                    cookie_domain == domain_suffix
                    or domain_suffix.endswith("." + cookie_domain)
                    or cookie_domain.endswith("." + domain_suffix)
                ):
                    cookie_dict[name] = value
            if (
                "cf_clearance" in cookie_dict
                or deadline is None
                or eloop.time() >= deadline
            ):
                break
            await asyncio.sleep(0.5)
        log.info(
            "Extracted %s cookies for %s via CDP (out of %s total in browser)",
            len(cookie_dict),
            domain,
            total,
        )

        if not cookie_dict:
            try:
                values = await asyncio.wait_for(
                    challenge.evaluate_strings(
                        page, "[location.hostname, document.cookie]"
                    ),
                    timeout=8,
                )
                # These cookies belong to the page on screen, which a redirect
                # can move to another host.
                if values and challenge.cookie_domain_matches(values[0], domain_suffix):
                    for part in values[1].split(";"):
                        part = part.strip()
                        if "=" in part:
                            k, v = part.split("=", 1)
                            cookie_dict[k.strip()] = v.strip()
            except (TimeoutError, Exception):
                log.debug("CF JS cookie fallback failed", exc_info=True)

        try:
            ua = await asyncio.wait_for(page.evaluate("navigator.userAgent"), timeout=8)
            user_agent = ua if isinstance(ua, str) else ""
        except (TimeoutError, Exception):  # noqa: BLE001
            user_agent = ""

        session = CachedSession(
            cookies=cookie_dict,
            user_agent=user_agent,
            expires_at=time.monotonic() + self.config.cookie_ttl_seconds,
        )

        if not cookie_dict:
            # Challenge cleared but no reusable cookie (JS-only gating, or CF
            # never issued cf_clearance). Nothing to cache — this solve's HTML
            # is still returned to the caller; the next request just re-solves
            # via the browser instead of riding a cookie.
            log.info(
                "No reusable cookie for %s after solve; not caching "
                "(next request re-solves via browser)",
                domain,
            )
            return session

        with self._lock:
            self._cache[domain] = session
        log.info(
            "Cached Cloudflare session for %s (%s cookies, TTL %ss)",
            domain,
            len(cookie_dict),
            self.config.cookie_ttl_seconds,
        )
        return session

    def solve_in_background(self, url: str) -> None:
        # Key by the same canonical (lowercased) host as solve()/the cookie
        # cache — a raw netloc with uppercase would key a different domain lock
        # and cache entry, silently defeating per-domain serialization and the
        # cookie reuse the curl_cffi side rides via await_pending_solve.
        domain = self._domain_of(url)

        if self.get_cached_session(domain):
            return
        domain_lock = self._get_domain_lock(domain)
        if not domain_lock.acquire(blocking=False):
            log.debug("Cloudflare bypass already in progress for %s", domain)
            return
        domain_lock.release()

        thread = threading.Thread(target=self.solve, args=(url,), daemon=True)
        thread.start()

    _nodriver_patched = False
    _http_api_patched = False
    _ws_timeout_patched = False

    def solve(
        self,
        url: str,
        timeout: float | None = None,
        progress: ProgressCb | None = None,
    ) -> SolveResult | None:
        """Solve any Cloudflare challenge on ``url`` with the long-lived bypass
        browser and return the resulting page (or None when it has no HTML).
        ``final_url`` of the result is the address of the page after redirects.

        ``progress`` is an optional sink for human-readable phase messages
        ("Navigating…", "Solving Turnstile…", "Challenge cleared"). It's called
        from the bypass worker loop, so it must be cheap + non-blocking.

        The browser owns the entire challenge flow: it keeps re-engaging the
        Turnstile until the interstitial clears AND polls for the cf_clearance
        cookie until it lands or the solve budget runs out. The cookie is cached
        so the NEXT request to the domain can ride it via curl_cffi and skip
        chromium entirely. Real chromium under nodriver already speaks the
        TLS/JA3 fingerprint Cloudflare expects, so the page HTML comes straight
        back from this navigation — no curl_cffi round-trip for the current
        request (cf_clearance is bound to the originating fingerprint, and sites
        like 1337x check more than the cookie).

        The browser is kept alive across calls; only the first solve per process
        pays the ~5-8s chromium cold-start. Per-domain serialized: a second
        caller for the same domain waits on the first (so does curl_cffi, via
        ``await_pending_solve``) and then rides the freshly-cached cookie instead
        of launching a duplicate solve.
        """
        safe_url = bypass_log_url(url)
        if not self.config.enabled:
            log.debug("Cloudflare bypass disabled; skipping solve of %s", safe_url)
            return None
        # ``timeout`` is the whole-operation budget. It defaults to the sum of
        # the per-phase timeouts (``total_timeout_seconds``): browser launch +
        # page load + challenge wait + solve. The navigate sub-cap is
        # ``page_load_timeout_seconds`` inside the locked body; the solve phase
        # is bounded by ``solve_timeout_seconds``.
        config = self.config
        if problem := config.solver_problem():
            log.error("Cloudflare bypass cannot start: %s", problem)
            emit(progress, problem)
            return None
        if timeout is None:
            timeout = config.total_timeout_seconds
        domain = self._domain_of(url)
        if self._breaker_is_open(domain):
            log.debug(
                "Cloudflare bypass breaker open for %s; skipping solve of %s",
                domain,
                safe_url,
            )
            emit(
                progress,
                "Cloudflare bypass temporarily disabled for this site "
                "(recent failures); skipping",
            )
            return None

        # Serialize browser solves per domain: concurrent searches don't each
        # launch chromium, and ``await_pending_solve`` (the curl_cffi side) has
        # a lock to wait on. The winner solves + caches the cookie; the rest
        # navigate with it already present (fast clear).
        domain_lock = self._get_domain_lock(domain)
        if not domain_lock.acquire(timeout=timeout + 5):
            log.warning("Timed out waiting for Cloudflare solve lock for %s", domain)
            emit(progress, "Another solve is already running for this site")
            return None
        try:
            if config.uses_external_solver:
                # byparr/flaresolverr/browser_run/firecrawl: hand the fetch to
                # the service over HTTP. No local chromium, no worker loop.
                result = self._solve_via_external(url, timeout, progress)
            else:
                # native / remote: full nodriver solve loop on the worker loop.
                loop = self._ensure_worker_loop()
                future = asyncio.run_coroutine_threadsafe(
                    self._async_solve(url, timeout, progress), loop
                )
                try:
                    result = future.result(timeout=timeout + 10)
                except concurrent.futures.TimeoutError:
                    future.cancel()
                    log.warning("Cloudflare solve timed out for %s", safe_url)
                    self._breaker_record_failure(domain)
                    return None
                except MissingChromiumError:
                    # Already warned once with an actionable hint; no traceback.
                    self._breaker_record_failure(domain)
                    return None
                except Exception as exc:  # noqa: BLE001
                    log.error(  # noqa: TRY400 — exception text can contain the target URL
                        "Cloudflare solve failed for %s (%s)",
                        safe_url,
                        type(exc).__name__,
                    )
                    self._breaker_record_failure(domain)
                    return None
        finally:
            domain_lock.release()

        # A solve that returns no HTML is a functional failure too — count it so
        # a consistently-blocked domain trips the breaker like a hard timeout.
        if result:
            self._breaker_record_success(domain)
        else:
            self._breaker_record_failure(domain)
        return result

    def _get_external_solver(self, timeout: float) -> CloudflareSolver:
        from miramedia.cloudflare.solvers import get_solver

        return get_solver(self.config, timeout)

    def _solve_via_external(
        self, url: str, timeout: float, progress: ProgressCb | None
    ) -> SolveResult | None:
        """Run an external HTTP solver and fold its cookies into the shared
        cache so curl_cffi can ride them next time (when the backend exposes
        them). Returns the page, or None on any failure."""
        safe_url = bypass_log_url(url)
        try:
            solver = self._get_external_solver(timeout)
        except Exception:
            log.exception("Failed to build external Cloudflare solver")
            return None
        try:
            res = solver.solve(url, progress)
        except Exception as exc:  # noqa: BLE001
            log.error(  # noqa: TRY400 — exception text can contain the target URL
                "External Cloudflare solver raised for %s (%s)",
                safe_url,
                type(exc).__name__,
            )
            return None
        if res is None:
            return None
        if res.cookies:
            try:
                self.refresh_cache_from_cookies(
                    self._domain_of(url), res.cookies, res.user_agent or None
                )
            except Exception:
                log.debug("External solver cache write failed", exc_info=True)
        return res if res.html else None

    def _get_fetch_semaphore(self) -> asyncio.Semaphore:
        """Concurrency cap for chromium tabs.

        Tracks ``indexers.native.max_concurrent_searches`` (default 5). One
        tab = one renderer process — without this cap, parallel SSE search
        chunks could fan out a dozen tabs and balloon the chromium process
        tree. Rebuilt when the configured limit changes so settings updates
        take effect on the next fetch.
        """
        from miramedia.config import MiraMediaConfig

        try:
            limit = max(
                1,
                int(MiraMediaConfig().indexers.native.max_concurrent_searches),
            )
        except Exception:  # noqa: BLE001
            limit = 5
        if self._fetch_semaphore is None or self._fetch_semaphore_limit != limit:
            self._fetch_semaphore = asyncio.Semaphore(limit)
            self._fetch_semaphore_limit = limit
        return self._fetch_semaphore

    def _get_launch_lock(self) -> asyncio.Lock:
        if self._launch_lock is None:
            self._launch_lock = asyncio.Lock()
        return self._launch_lock

    async def _ensure_shared_browser(self) -> object:
        """Lazily start + return the shared chromium instance. Restarts if
        the previous instance died unexpectedly OR if the per-browser fetch
        budget was exhausted (recycle to prevent renderer-process buildup).

        Wrapped in a per-instance asyncio.Lock so concurrent fetches can't
        race the launch path — only the first coroutine through actually
        spawns chromium; the rest wait and reuse it.
        """
        async with self._get_launch_lock():
            return await self._ensure_shared_browser_locked()

    async def _ensure_shared_browser_locked(self) -> object:
        existing = self._shared_browser
        config = self.config
        browser_key = (
            config.solver_name,
            config.remote.endpoint,
            config.browser_path,
        )
        if existing is not None and browser_key != self._browser_key:
            log.info("Cloudflare bypass: the browser settings changed; restarting it")
            await self._teardown_shared_browser()
            existing = None

        with self._fetch_count_lock:
            count = self._fetch_count
        if (
            existing is not None
            and self._max_fetches_per_browser > 0
            and count >= self._max_fetches_per_browser
        ):
            log.info(
                "Cloudflare bypass: recycling shared chromium after %d fetches",
                count,
            )
            await self._teardown_shared_browser()
            existing = None

        # A remote (connect-existing) browser has no local ``_process``, so the
        # process-liveness probe below would tear it down on every fetch. Skip
        # the probe for remote — we don't own that process; if the connection
        # dies a navigation will raise and recover lazily.
        if existing is not None and self._remote_endpoint() is None:
            try:
                proc = getattr(existing, "_process", None) or getattr(
                    existing, "process", None
                )
                if proc is None or (
                    hasattr(proc, "returncode") and proc.returncode is not None
                ):
                    existing = None
            except Exception:  # noqa: BLE001
                existing = None
            if existing is None:
                await self._teardown_shared_browser()
        if existing is None:
            with self._fetch_count_lock:
                self._fetch_count = 0
            browser = await self._start_browser()
            self._shared_browser = browser
            self._browser_key = browser_key
            try:
                proc = getattr(browser, "_process", None) or getattr(
                    browser, "process", None
                )
                self._shared_browser_pid = proc.pid if proc else None
            except Exception:  # noqa: BLE001
                self._shared_browser_pid = None
            # Flag the bypass as live so anything that explicitly waited on
            # ``await_ready`` (e.g. lifespan task kick-off) can proceed.
            self._ready_event.set()
        return self._shared_browser

    async def _teardown_shared_browser(self) -> None:
        """Stop the shared chromium and reap *only* its process tree + its
        profile dir. No blanket ``pgrep`` sweep, no ``/tmp/*.chromium*`` rm —
        those used to clobber siblings.
        """
        shared = self._shared_browser
        shared_pid = self._shared_browser_pid
        self._shared_browser = None
        self._shared_browser_pid = None
        # Drop the "ready" flag so callers awaiting ``await_ready`` after a
        # recycle won't immediately see stale True.
        self._ready_event.clear()
        if shared is not None:
            try:
                shared.stop()
            except Exception:
                log.debug("Shared browser stop() failed", exc_info=True)
        if shared_pid:
            try:
                chromium.kill_chrome_tree(shared_pid)
            except Exception:
                log.debug("Shared browser tree kill failed", exc_info=True)
            self._own.forget(pid=shared_pid, profile_dir=None)
        # Reap any leftover zombies + remove all tracked profile dirs (the
        # shared browser was the only one this instance owned).
        chromium.reap_zombies()
        self._own.remove_profiles()

    async def _async_solve(
        self,
        url: str,
        timeout: float,  # noqa: ASYNC109 — forwarded to asyncio.wait_for
        progress: ProgressCb | None = None,
    ) -> SolveResult | None:
        if not CloudflareBypass._check_nodriver():
            return None
        # Outer cap: process-wide chromium-op budget (NAS-tunable via env).
        # Inner cap: per-instance tab budget tracking the configured
        # max_concurrent_searches. The outer cap exists because spinning a
        # second chromium-driven action on a 2GB NAS readily OOMs.
        async with _get_chromium_sem():
            sem = self._get_fetch_semaphore()
            async with sem:
                # Outer whole-operation cap (navigate + challenge clear +
                # extract). Navigation has its own ``page_load`` sub-cap below.
                return await asyncio.wait_for(
                    self._async_solve_locked(url, progress), timeout=timeout
                )

    async def _navigate_with_recycle(
        self, url: str, progress: ProgressCb | None = None
    ) -> object | None:
        """Open ``url`` in a new tab, recycling a wedged chromium once.

        On a resource-starved NAS the shared chromium occasionally wedges —
        ``browser.get`` then hangs the full ``page_load`` budget and the solve
        fails. A wedged instance won't recover by reusing it, so on the first
        nav timeout/error we tear it down and relaunch a fresh browser, then
        retry navigation once. Returns the page Tab, or None if both fail.
        """
        safe_url = bypass_log_url(url)
        for attempt in (1, 2):
            browser = await self._ensure_shared_browser()
            with self._fetch_count_lock:
                self._fetch_count += 1
            log.info(
                "Navigating to %s for Cloudflare solve (pid %s, attempt %d)",
                safe_url,
                self._shared_browser_pid,
                attempt,
            )
            emit(
                progress,
                "Loading page in browser…"
                if attempt == 1
                else "Retrying page load in a fresh browser…",
            )
            try:
                return await asyncio.wait_for(
                    browser.get(url, new_tab=True),
                    timeout=self.config.page_load_timeout_seconds,
                )
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "Navigation to %s failed/timed out (attempt %d; %s)",
                    safe_url,
                    attempt,
                    type(exc).__name__,
                )
                if attempt == 1:
                    log.info("Recycling chromium after nav failure for %s", safe_url)
                    emit(progress, "Browser stalled; recycling…")
                    try:
                        await self._teardown_shared_browser()
                    except Exception:
                        log.debug("Recycle teardown failed", exc_info=True)
                    continue
                return None
        return None

    async def _async_solve_locked(
        self, url: str, progress: ProgressCb | None = None
    ) -> SolveResult | None:
        from miramedia.cloudflare.solvers import SolveResult

        safe_url = bypass_log_url(url)
        domain = self._domain_of(url)
        page = await self._navigate_with_recycle(url, progress)
        if page is None:
            log.warning(
                "CF navigation failed for %s (chromium unresponsive); no HTML",
                safe_url,
            )
            return None
        try:
            # Whole solve budget; the clearance loop + the cookie poll share it.
            loop = asyncio.get_event_loop()
            solve_deadline = loop.time() + self.config.solve_timeout_seconds
            # domain → keep re-engaging the Turnstile until cf_clearance lands,
            # not merely until the interstitial title flips. Success still means
            # "challenge cleared" (so JS-only-gated sites that issue no cookie
            # still return their HTML); the cookie chase is best-effort on top.
            cleared = await challenge.solve_challenge_on_page(
                page,
                url,
                settle_seconds=self.config.challenge_wait_seconds,
                solve_timeout=self.config.solve_timeout_seconds,
                domain=domain,
                progress=progress,
            )
            if not cleared:
                # Still on the interstitial — returning its outerHTML would
                # masquerade as a successful fetch (non-empty string) and feed
                # the "Just a moment" page to the parser. Signal failure so the
                # caller can fall back to the cached-cookie curl_cffi path.
                log.warning(
                    "CF challenge did not clear for %s; returning no HTML", safe_url
                )
                return None
            # Cache whatever cf_clearance landed so the NEXT request can skip
            # chromium and ride the cookie via curl_cffi until it expires.
            # Best-effort — failure here only costs a future chromium launch.
            try:
                await self._extract_and_cache_cookies(
                    page, domain, deadline=solve_deadline
                )
            except Exception:
                log.debug("Cookie harvest after solve failed", exc_info=True)
            try:
                values = await asyncio.wait_for(
                    challenge.evaluate_strings(
                        page, "[location.href, document.documentElement.outerHTML]"
                    ),
                    timeout=30,
                )
            except Exception as exc:  # noqa: BLE001
                log.error(  # noqa: TRY400 — exception text can contain the target URL
                    "Failed to extract HTML from %s (%s)",
                    safe_url,
                    type(exc).__name__,
                )
                return None
            if values is None:
                return None
            final_url, html = values
            if challenge.is_blank_body(html):
                # Challenge cleared but the page rendered an empty <body> — the
                # site served nothing (blocked/parked for this IP or region;
                # seen on 1337x from some hosts). A non-empty-but-useless string
                # would read as a solve SUCCESS to the caller's breaker and make
                # every future request re-launch a browser tab forever. Treat as
                # failure so the breaker trips and stops the re-solve churn.
                log.warning(
                    "CF solve for %s cleared but body is empty "
                    "(site blocked/parked for this host?); returning no HTML",
                    safe_url,
                )
                return None
            return SolveResult(html=html, final_url=final_url)
        finally:
            await self._close_tab(page)

    async def await_ready(self, timeout: float = 60.0) -> bool:  # noqa: ASYNC109 — timeout forwarded to threading.Event.wait, part of public contract
        """Wait for the shared chromium to be live, up to ``timeout`` seconds.

        Returns True if the bypass is ready, False on timeout. Safe to call
        from any event loop — uses a threading.Event under the hood, so the
        caller's loop is never blocked (the wait runs in a thread pool).

        Intended use: gate lifespan startup tasks that touch CF-protected
        indexers so they don't kick off mid-warmup and all queue on the
        launch lock at once. Tasks remain correct without this — but the
        log gets cleaner.
        """
        if not self.config.enabled:
            return True
        if self._ready_event.is_set():
            return True
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._ready_event.wait, timeout)

    def warm(self, timeout: float | None = None) -> concurrent.futures.Future:
        """Pre-spawn the shared chromium so the first user-triggered search
        skips the 5-8s cold-start tax.

        Returns the concurrent.futures.Future from the worker loop so the
        caller can fire-and-forget or wait with their own timeout. Safe to
        call multiple times — re-entrant ``_ensure_shared_browser`` is a
        no-op once chromium is already up.

        Runs on the dedicated cf-bypass worker loop, NOT the caller's loop —
        nodriver registers its child-process watcher with the loop that
        first launches chromium and we want that to be the worker loop.

        No-op when the bypass is disabled — chromium is never spawned.
        """
        problem = self.config.solver_problem()
        if not self.config.enabled or problem:
            if problem:
                log.error("Cloudflare bypass cannot start: %s", problem)
            else:
                log.debug("Cloudflare bypass disabled; skipping warmup")
            fut: concurrent.futures.Future = concurrent.futures.Future()
            fut.set_result(None)
            return fut
        if self.config.uses_external_solver:
            # External HTTP solver: no local chromium to pre-spawn. Mark ready so
            # anything gated on ``await_ready`` proceeds immediately.
            log.debug(
                "Cloudflare external solver %r; skipping chromium warmup",
                self.config.solver_name,
            )
            self._ready_event.set()
            fut2: concurrent.futures.Future = concurrent.futures.Future()
            fut2.set_result(None)
            return fut2
        loop = self._ensure_worker_loop()

        async def _warm() -> None:
            # Wrap wait_for INSIDE the function so TimeoutError lands in our
            # try/except (otherwise the future just silently swallows it,
            # which is what masked our cancel-leak bug last round).
            try:
                chromium.ensure_display()
                if timeout is not None:
                    await asyncio.wait_for(
                        self._ensure_shared_browser(), timeout=timeout
                    )
                else:
                    await self._ensure_shared_browser()
                log.info(
                    "Cloudflare bypass warmup OK (shared chromium pid=%s)",
                    self._shared_browser_pid,
                )
            except TimeoutError:
                log.warning(
                    "Cloudflare bypass warmup timed out after %.0fs — will retry lazily on first solve/fetch",
                    timeout or 0.0,
                )
            except MissingChromiumError:
                # _start_browser already logged the actionable hint once. The
                # bypass stays enabled-but-inert; no traceback at boot.
                pass
            except Exception:
                log.exception(
                    "Cloudflare bypass warmup failed; will retry lazily on first solve/fetch"
                )

        return asyncio.run_coroutine_threadsafe(_warm(), loop)

    def shutdown(self) -> None:
        """Stop the worker loop + close shared chromium + reap stragglers.

        Wired into FastAPI's lifespan in ``miramedia.main`` so the dedicated
        thread + browser exit cleanly on app shutdown instead of being left
        dangling until the container is killed."""
        shared_browser = self._shared_browser
        shared_pid = self._shared_browser_pid
        self._shared_browser = None
        self._shared_browser_pid = None
        if shared_browser is not None:
            try:
                shared_browser.stop()
            except Exception:
                log.debug("Shared browser stop() failed", exc_info=True)
            if shared_pid:
                try:
                    chromium.kill_chrome_tree(shared_pid)
                except Exception:
                    log.debug("Shared browser tree kill failed", exc_info=True)
        with self._worker_lock:
            loop = self._worker_loop
            thread = self._worker_thread
            self._worker_loop = None
            self._worker_thread = None
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                log.debug("Loop stop scheduling failed", exc_info=True)
        if thread is not None:
            thread.join(timeout=5)
        # Kill any other tracked PIDs we still own + drop tracked profile dirs.
        # Optional emergency blanket sweep gated by MIRAMEDIA_CHROMIUM_NUKE=1.
        try:
            self._own.kill_all()
            self._own.remove_profiles()
            chromium.nuke_all_chrome_if_enabled()
        except Exception:
            log.debug("Final chromium reap failed", exc_info=True)

    def _ensure_worker_loop(self) -> asyncio.AbstractEventLoop:
        """Lazy-start a dedicated asyncio worker thread + persistent loop.

        nodriver registers its child-process watcher with whichever loop
        first launched chromium. Closing that loop strands the watcher, and
        the next solve's brand-new loop has nothing to reap chromium with —
        which manifests as "Failed to connect to browser". Keeping a single
        loop alive for the process lifetime avoids the stale-watcher
        cascade.
        """
        with self._worker_lock:
            if self._worker_loop is not None and not self._worker_loop.is_closed():
                return self._worker_loop

            ready = threading.Event()

            def _run() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._worker_loop = loop
                ready.set()
                try:
                    loop.run_forever()
                finally:
                    loop.close()

            self._worker_thread = threading.Thread(
                target=_run, name="cf-bypass-loop", daemon=True
            )
            self._worker_thread.start()
            ready.wait(timeout=5)
            if self._worker_loop is None:
                msg = "cf-bypass worker event loop failed to start within 5s"
                raise RuntimeError(msg)
            return self._worker_loop

    def _remote_endpoint(self) -> tuple[str, int] | None:
        """``(host, port)`` to connect to when ``solver = "remote"``, else None.

        Parses ``[cloudflare.remote].endpoint`` (``http://host:9222``). When
        set, the native solve loop attaches to that already-running Chrome
        instead of launching one locally — the browser lives on a real-GPU box
        so WebGL fingerprints as a real device.
        """
        if self.config.solver_name != "remote":
            return None
        return self.config.remote.address()

    async def _start_browser(self) -> object:
        import tempfile

        import nodriver as uc

        # ``remote`` solver: connect to a Chrome already running on another
        # machine (real GPU → real WebGL fingerprint). nodriver skips the local
        # launch entirely when host+port are both supplied. No profile dir, no
        # flags, no Xvfb, and crucially no PID to track — teardown/recycle must
        # never kill a browser we didn't spawn.
        remote = self._remote_endpoint()
        if remote is not None:
            host, port = remote
            log.info(
                "Cloudflare bypass: connecting to remote browser %s:%d", host, port
            )
            # connect-existing: nodriver never launches a local browser, but
            # Config still resolves an executable at construction and RAISES if
            # none is found. Hand it the configured path (or a harmless
            # placeholder that's never executed in connect mode) so the app host
            # needs no local Chrome — the whole point of remote mode.
            return await uc.start(
                host=host,
                port=port,
                browser_executable_path=self.config.browser_path or "chrome",
            )

        # Local native launch. The slim default image ships no chromium binary
        # (it lives only in the ``-cf`` variant), so check before launch and
        # fail with one actionable WARNING instead of nodriver's raw
        # FileNotFoundError on every attempt. Only relevant when relying on
        # autodetect — an explicit ``browser_path`` is trusted as-is.
        if not self.config.browser_path:
            from nodriver.core.config import find_chrome_executable

            try:
                find_chrome_executable()
            except FileNotFoundError:
                if not self._missing_chromium_warned:
                    self._missing_chromium_warned = True
                    log.warning(
                        "Cloudflare bypass enabled but no Chromium found in this "
                        "image. Use the 'miramedia-cf:<version>' image, set "
                        "[cloudflare] browser_path, or switch to an external "
                        "solver (byparr/flaresolverr/remote/browser_run/firecrawl)."
                    )
                raise MissingChromiumError from None

        # Upstream nodriver waits only 2.5s (range(5) * 0.5s) for chromium's
        # DevTools port to come up. Warm-cache restarts in containerized
        # cloudflare-bypass loops can take 4-8s+, after which nodriver raises
        # the misleading "Failed to connect to browser ... running as root"
        # error. Runtime monkey-patch the constant so we don't depend on a
        # source-edit in the Dockerfile (which is brittle across upgrades).
        nodriver_patches.patch_nodriver_connect_retries(
            self.config.browser_launch_timeout_seconds
        )

        # Optional emergency cleanup gated by env var. Off by default — the
        # broad sweep used to clobber siblings (sibling chromiums spawned by
        # solve while fetch was launching, etc.).
        chromium.nuke_all_chrome_if_enabled()

        # Fresh per-call profile dir. Tracked so teardown removes only our own.
        profile_dir = tempfile.mkdtemp(prefix="nodriver-", dir="/tmp")
        self._own.track(pid=None, profile_dir=profile_dir)

        args = {
            "headless": False,
            "sandbox": False,
            "user_data_dir": profile_dir,
            "browser_executable_path": self.config.browser_path or None,
            "browser_args": [
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-gpu",
                "--disable-dev-shm-usage",
                # Resource-pressure stability flags for Synology / low-RAM
                # NAS hosts. Without ``--in-process-network-service`` the
                # NetworkService subprocess crashes under memory pressure
                # and the DevTools HTTP responder wedges (TCP accept, no
                # response) — 120s probe burns waiting on dead handler.
                "--in-process-network-service",
                # NB: do NOT add ``--disable-software-rasterizer`` — combined
                # with ``--disable-gpu`` it leaves chromium with NO GL backend,
                # so ``getContext('webgl')`` returns null and WebGL fingerprints
                # as absent. A browser with zero WebGL renderer is a glaring bot
                # signal to Cloudflare (orchestrator silently parks us on the
                # "verifying you are not a bot" page and never issues Turnstile).
                # Force the SwiftShader software GL backend so WebGL reports a
                # real renderer string, as a GPU-less VM/desktop would.
                "--use-gl=angle",
                "--use-angle=swiftshader",
                "--disable-background-networking",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows",
                "--disable-ipc-flooding-protection",
                "--disable-features=Translate,OptimizationHints,MediaRouter,DialMediaRouteProvider,CalculateNativeWinOcclusion,InterestFeedContentSuggestions",
                "--no-default-browser-check",
                "--mute-audio",
                # Memory: stop chromium pre-allocating render-process pools.
                "--renderer-process-limit=2",
            ],
        }

        async def _launch_once() -> tuple[object, int | None]:
            browser = await uc.start(**args)
            proc = getattr(browser, "_process", None) or getattr(
                browser, "process", None
            )
            pid = proc.pid if proc else None
            self._own.track(pid=pid, profile_dir=None)
            return browser, pid

        def _cleanup_partial(profile: str) -> None:
            """Kill any chromium process tree spawned with our profile dir
            and remove the dir. Called on launch failure OR cancellation —
            chromium may have been forked before the error/cancel hit, and
            without this we leak entire browser instances.
            """
            try:
                chromium.kill_chromium_by_profile(profile)
            except Exception:
                log.debug("Profile-targeted kill failed", exc_info=True)
            self._own.forget(pid=None, profile_dir=profile)
            shutil.rmtree(profile, ignore_errors=True)

        # Two attempts max: original + one retry on plain Exception.
        # CancelledError aborts immediately (no orphans left behind).
        for attempt in range(2):
            try:
                browser, _pid = await _launch_once()
                return browser  # noqa: TRY300 — must stay in try; preceding _launch_once() is guarded by the except below
            except asyncio.CancelledError:
                log.warning(
                    "Browser launch cancelled on attempt %d; cleaning up profile %s",
                    attempt + 1,
                    profile_dir,
                )
                _cleanup_partial(profile_dir)
                raise
            except Exception as err:
                _cleanup_partial(profile_dir)
                if attempt == 0:
                    log.warning("Browser launch failed (%r), retrying once...", err)
                    profile_dir = tempfile.mkdtemp(prefix="nodriver-", dir="/tmp")
                    self._own.track(pid=None, profile_dir=profile_dir)
                    args["user_data_dir"] = profile_dir
                    await asyncio.sleep(2)
                    continue
                raise
        # Unreachable — both attempts either return or raise.
        msg = "unreachable: _start_browser loop exited without result"
        raise RuntimeError(msg)
