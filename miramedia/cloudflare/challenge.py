"""The Cloudflare challenge page: read its state, and wait until it is gone."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from enum import IntEnum
from typing import TYPE_CHECKING
from urllib.parse import urlparse

if TYPE_CHECKING:
    import httpx2
    import requests as req

log = logging.getLogger(__name__)


def bypass_log_url(url: str) -> str:
    """Return only the URL origin for log messages."""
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


# Optional human-readable progress sink for a solve. Invoked from the bypass
# worker loop, so implementations MUST be cheap + non-blocking (e.g. hand the
# message to an asyncio.Queue via ``loop.call_soon_threadsafe``). See the
# indexer-site test SSE endpoint for the consumer.
ProgressCb = Callable[[str], None]


class CFPageState(IntEnum):
    """Where a page sits in the Cloudflare challenge lifecycle.

    The solve loop drives off this instead of a blind timer: each state has a
    well-defined expectation for what happens next, so we react to the page
    rather than poke it on a metronome.

      UNKNOWN      — CDP eval failed/raced; treat as still-challenged, keep polling.
      CONTENT      — off the challenge, real page is up → success.
      INTERSTITIAL — "Just a moment…" orchestrator running, no widget yet →
                     expect it to either auto-pass (→CONTENT) or render a
                     checkbox (→WIDGET). Wait; do NOT reload (a reload restarts
                     the orchestrator's fingerprint/PoW run).
      WIDGET       — interactive Turnstile checkbox rendered + clickable → solve it.
      ERROR        — challenge JS errored (visible CF error element) → reload once.
      BLOCKED      — hard firewall block (1020 / "you have been blocked" /
                     "Access denied"); not a solvable challenge → fail fast so
                     the breaker trips instead of burning the whole budget.
    """

    UNKNOWN = 0
    CONTENT = 1
    INTERSTITIAL = 2
    WIDGET = 3
    ERROR = 4
    BLOCKED = 5


class CFChallengeType(IntEnum):
    """``window._cf_chl_opt.cType`` bucket — sets the expectation for an
    INTERSTITIAL: an INTERACTIVE challenge intends to render a checkbox (so a
    persistent no-widget interstitial means CF is withholding it = soft block),
    whereas a MANAGED/non-interactive one clears itself and never needs input.
    """

    UNKNOWN = 0
    INTERACTIVE = 1
    MANAGED = 2


def emit(progress: ProgressCb | None, message: str) -> None:
    """Fire a progress callback, swallowing any error so progress reporting
    can never break the solve itself."""
    if progress is None:
        return
    try:
        progress(message)
    except Exception:
        log.debug("Progress callback failed", exc_info=True)


def is_cloudflare_challenge(response: req.Response | httpx2.Response) -> bool:
    """Detect whether a response is a Cloudflare challenge page."""
    if response.status_code not in (403, 503):
        return False

    if response.headers.get("cf-mitigated", "").lower() == "challenge":
        return True

    server = response.headers.get("server", "").lower()
    if "cloudflare" in server:
        body = response.text[:2000] if response.text else ""
        markers = (
            "Just a moment...",
            "cf-browser-verification",
            "challenge-platform",
            "cf_clearance",
            "_cf_chl",
        )
        if any(m in body for m in markers):
            return True

    return False


async def evaluate_strings(page, expression: str) -> list[str] | None:  # noqa: ANN001
    """Evaluate a JS array of strings in one call, so all values come from
    one page. Read as an array on purpose: the page can replace
    ``JSON.stringify`` and forge its output.
    """
    items = await page.evaluate(expression)
    if not isinstance(items, list):
        return None
    values = [item.get("value") for item in items if isinstance(item, dict)]
    if len(values) != len(items) or not all(isinstance(v, str) for v in values):
        return None
    return values


def is_blank_body(html: str) -> bool:
    """True when the rendered HTML has a ``<body>`` with no real content.

    A real scraper-target page always renders text in its body; an empty
    ``<body></body>`` means the navigation produced nothing usable. Kept
    conservative — only fires when a body tag is present and its inner
    content is whitespace after tags are stripped, so legitimate pages are
    never misclassified.
    """
    m = re.search(r"<body[^>]*>(.*?)</body>", html, re.IGNORECASE | re.DOTALL)
    if m is None:
        return False
    inner = re.sub(r"<[^>]+>", "", m.group(1))
    return not inner.strip()


def cookie_domain_matches(cookie_domain: str, domain_suffix: str) -> bool:
    """True if a CDP cookie's ``domain`` belongs to ``domain_suffix``
    (already lowercased, no leading dot). Host-only cookies (empty domain)
    belong to the page we navigated to, so they match.
    """
    cd = (cookie_domain or "").lstrip(".").lower()
    if not cd:
        return True
    return (
        cd == domain_suffix
        or domain_suffix.endswith("." + cd)
        or cd.endswith("." + domain_suffix)
    )


async def browser_has_cookie(page, domain: str, name: str) -> bool:  # noqa: ANN001
    """True if the browser currently holds cookie ``name`` scoped to
    ``domain``. Used as the authoritative "challenge actually passed"
    signal — the interstitial title can flip away before Turnstile issues
    cf_clearance, so title-gone alone is not enough.
    """
    domain_suffix = domain.lstrip(".").lower()
    try:
        from nodriver import cdp as _cdp

        cookies = await asyncio.wait_for(
            page.send(_cdp.storage.get_cookies()), timeout=8
        )
    except (TimeoutError, Exception):  # noqa: BLE001
        return False
    for c in cookies:
        if getattr(c, "name", None) != name:
            continue
        if getattr(c, "value", None) is None:
            continue
        if cookie_domain_matches(getattr(c, "domain", "") or "", domain_suffix):
            return True
    return False


async def is_on_challenge_page(page) -> bool:  # noqa: ANN001
    """True iff page title looks like a Cloudflare interstitial.

    Used by both fetch and solve paths to decide whether to retry the
    keyboard solve or move on to the success path.
    """
    try:
        title = await asyncio.wait_for(page.evaluate("document.title"), timeout=8)
    except Exception:  # noqa: BLE001
        # Slow / busy chromium (NAS cold start, NetworkService restart) can
        # blow the title read past its timeout. Returning False here means
        # "cleared", which races a half-loaded page → solve declared done
        # before the challenge ran → 0 cookies harvested. Treat an
        # unreadable title as STILL challenged so the solve loop keeps
        # polling within its budget instead of bailing early.
        return True
    if not isinstance(title, str):
        return True
    return "Just a moment" in title or "Attention Required" in title


async def classify_page_state(
    page,  # noqa: ANN001
) -> tuple[CFPageState, CFChallengeType]:
    """Classify the page's Cloudflare lifecycle state in ONE CDP eval.

    Replaces the old binary ``(on_challenge, widget_present)`` probe with a
    proper state read so the solve loop can react to what the page is
    actually doing (see :class:`CFPageState`). Single round-trip — each eval
    costs up to ~6-8s on a starved NAS, so the per-second loop must not pay
    more than one.

    Returns ``(state, ctype)``. On eval failure returns
    ``(UNKNOWN, UNKNOWN)``: an unreadable page is treated as still-challenged
    (keep polling within budget) but we fire no keypresses at nothing.
    """
    try:
        res = await asyncio.wait_for(
            page.evaluate(
                """
                (() => {
                    const title = document.title || "";
                    const body = (document.body ? document.body.innerText : "") || "";
                    const opt = window._cf_chl_opt || null;
                    let ctype = 0;
                    if (opt && typeof opt.cType === 'string') {
                        ctype = opt.cType.toLowerCase() === 'interactive' ? 1 : 2;
                    }
                    // Hard firewall block (1020 / "you have been blocked" /
                    // managed "Access denied"). "Attention Required! |
                    // Cloudflare" with NO challenge orchestrator is the 1020
                    // block page, not a solvable challenge.
                    const blocked =
                        /you have been blocked/i.test(body) ||
                        /Error\\s*10\\d\\d/i.test(body) ||
                        title.includes("Access denied") ||
                        (title.includes("Attention Required") && !opt);
                    if (blocked) return [5, ctype];
                    // Interactive Turnstile checkbox rendered + clickable?
                    const ifr = document.querySelector(
                        'iframe[src*="challenges.cloudflare.com"]'
                    );
                    if (ifr) {
                        const r = ifr.getBoundingClientRect();
                        if (r.width >= 10 && r.height >= 10) return [3, ctype];
                    }
                    // Still on the interstitial (title or live orchestrator)?
                    const onChallenge = title.includes("Just a moment") || !!opt;
                    if (onChallenge) {
                        const err = document.querySelector(
                            '#challenge-error-text, #challenge-error-title'
                        );
                        // offsetParent !== null → actually visible (the
                        // <noscript> "Enable JavaScript" copy is hidden when
                        // JS runs, so it won't false-trip this).
                        if (err && err.offsetParent !== null) return [4, ctype];
                        return [2, ctype];
                    }
                    return [1, ctype];
                })()
                """,
                return_by_value=True,
            ),
            timeout=8,
        )
    except Exception:  # noqa: BLE001
        return CFPageState.UNKNOWN, CFChallengeType.UNKNOWN
    vals = list(res) if isinstance(res, (list, tuple)) else []
    try:
        state = CFPageState(int(vals[0])) if len(vals) > 0 else CFPageState.UNKNOWN
        ctype = (
            CFChallengeType(int(vals[1])) if len(vals) > 1 else CFChallengeType.UNKNOWN
        )
    except (ValueError, TypeError):
        return CFPageState.UNKNOWN, CFChallengeType.UNKNOWN
    return state, ctype


async def debug_dump_challenge(page, url: str) -> None:  # noqa: ANN001
    """Log a small, safe challenge summary at DEBUG level only."""
    safe_url = bypass_log_url(url)
    if not log.isEnabledFor(logging.DEBUG):
        return
    js = r"""
    (() => {
        const rect = (el) => {
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return [Math.round(r.width), Math.round(r.height)];
        };
        const body = (document.body ? document.body.innerText : "") || "";
        return JSON.stringify({
            webdriver: navigator.webdriver,
            iframeCount: document.querySelectorAll("iframe").length,
            cfIframe: rect(document.querySelector(
                'iframe[src*="challenges.cloudflare.com"]')),
            bodyLength: body.length,
        });
    })()
    """
    try:
        res = await asyncio.wait_for(
            page.evaluate(js, return_by_value=True), timeout=10
        )
        try:
            details = json.loads(res) if isinstance(res, str) else res
        except (TypeError, ValueError):
            details = None
        safe_details: dict[str, object] = {}
        if isinstance(details, dict):
            if isinstance(details.get("webdriver"), bool):
                safe_details["webdriver"] = details["webdriver"]
            for key in ("iframeCount", "bodyLength"):
                value = details.get(key)
                if isinstance(value, int) and not isinstance(value, bool):
                    safe_details[key] = value
            geometry = details.get("cfIframe")
            if (
                isinstance(geometry, list)
                and len(geometry) == 2
                and all(isinstance(value, int) for value in geometry)
            ):
                safe_details["cfIframe"] = geometry
        log.debug("CF DEBUG DUMP %s -> %s", safe_url, safe_details)
    except Exception as exc:  # noqa: BLE001
        log.debug("CF DEBUG DUMP failed for %s (%s)", safe_url, type(exc).__name__)


async def human_mouse_click(page, x: int, y: int) -> None:  # noqa: ANN001
    """Move the pointer to (x, y) along a jittered, multi-step path, dwell,
    then press+release. Cloudflare Turnstile scores pointer entropy — an
    instant teleport-click (dispatch a single press at the target) reads as
    a bot and the challenge never issues cf_clearance, even though the
    checkbox is technically 'clicked'. Stepping the move with small random
    offsets + delays is the minimum humanization that makes the interactive
    widget yield (the in-stack equivalent of a 'humanize' flag).
    """
    import random

    import nodriver.cdp.input_ as cdp_input

    # Start a bit up-and-left of the target, like a real cursor approaching.
    start_x = x - random.randint(60, 140)  # noqa: S311 — non-cryptographic humanization jitter
    start_y = y - random.randint(40, 100)  # noqa: S311 — non-cryptographic humanization jitter
    # Keep step count modest: each step is a CDP round-trip, and on a
    # CPU/IO-starved NAS those add up fast. ~10-14 still gives Turnstile
    # enough pointer entropy without risking the per-attempt timeout.
    steps = random.randint(10, 14)  # noqa: S311 — non-cryptographic humanization jitter
    for i in range(1, steps + 1):
        t = i / steps
        # Ease-out so motion decelerates into the target, plus per-step
        # jitter that fades as we close in.
        ease = 1 - (1 - t) ** 2
        jitter = (1 - t) * 6
        px = start_x + (x - start_x) * ease + random.uniform(-jitter, jitter)  # noqa: S311 — non-cryptographic humanization jitter
        py = start_y + (y - start_y) * ease + random.uniform(-jitter, jitter)  # noqa: S311 — non-cryptographic humanization jitter
        await asyncio.wait_for(
            page.send(
                cdp_input.dispatch_mouse_event(
                    type_="mouseMoved",
                    x=float(px),
                    y=float(py),
                )
            ),
            timeout=8,
        )
        await asyncio.sleep(random.uniform(0.008, 0.03))  # noqa: S311 — non-cryptographic humanization jitter

    # Dwell before pressing, then a short press duration.
    await asyncio.sleep(random.uniform(0.05, 0.18))  # noqa: S311 — non-cryptographic humanization jitter
    await asyncio.wait_for(
        page.send(
            cdp_input.dispatch_mouse_event(
                type_="mousePressed",
                x=float(x),
                y=float(y),
                button=cdp_input.MouseButton.LEFT,
                click_count=1,
            )
        ),
        timeout=8,
    )
    await asyncio.sleep(random.uniform(0.04, 0.12))  # noqa: S311 — non-cryptographic humanization jitter
    await asyncio.wait_for(
        page.send(
            cdp_input.dispatch_mouse_event(
                type_="mouseReleased",
                x=float(x),
                y=float(y),
                button=cdp_input.MouseButton.LEFT,
                click_count=1,
            )
        ),
        timeout=8,
    )


async def solve_via_keyboard(page) -> None:  # noqa: ANN001 — nodriver Tab imported lazily, no static type available
    import nodriver.cdp.input_ as cdp_input

    async def press_key(key: str, code: str, vk: int) -> None:
        await asyncio.wait_for(
            page.send(
                cdp_input.dispatch_key_event(
                    type_="keyDown",
                    key=key,
                    code=code,
                    windows_virtual_key_code=vk,
                    native_virtual_key_code=vk,
                )
            ),
            timeout=8,
        )
        await asyncio.sleep(0.05)
        await asyncio.wait_for(
            page.send(
                cdp_input.dispatch_key_event(
                    type_="keyUp",
                    key=key,
                    code=code,
                    windows_virtual_key_code=vk,
                    native_virtual_key_code=vk,
                )
            ),
            timeout=8,
        )

    # PRIMARY: keyboard TAB+SPACE+Enter. This is the path that clears the
    # widget reliably in practice (the closed cross-origin shadow DOM takes
    # keyboard focus), so run it EVERY attempt — don't gate it behind the
    # mouse click. Cheap (no coords needed) and works headless/headful.
    try:
        log.debug("Attempting Turnstile bypass via keyboard TAB+SPACE")
        for num_tabs in (1, 2, 3):
            for _ in range(num_tabs):
                await press_key("Tab", "Tab", 9)
                await asyncio.sleep(0.15)

            await press_key(" ", "Space", 32)
            await asyncio.sleep(0.3)
            await press_key("Enter", "Enter", 13)
            await asyncio.sleep(0.5)
    except (TimeoutError, Exception):
        log.debug("Keyboard bypass attempt failed", exc_info=True)

    # SUPPLEMENT: humanized mouse move + click on the Turnstile checkbox
    # (~30px in from the iframe's left edge, vertically centred). Helps the
    # cases where keyboard focus doesn't reach the widget. Readiness-gated
    # so we never teleport to bad coords before the iframe renders.
    try:
        # Return a flat JS ARRAY, not an object — nodriver's evaluate
        # deserializes a JS object to a list of pairs (``.get`` then blows
        # up); an array comes back as a clean Python list we can index.
        # [present(0/1), x, y, w, h].
        rect = await asyncio.wait_for(
            page.evaluate(
                """
                (() => {
                    const iframe = document.querySelector(
                        'iframe[src*="challenges.cloudflare.com"]'
                    );
                    if (!iframe) return [0, 0, 0, 0, 0];
                    const r = iframe.getBoundingClientRect();
                    return [1, r.x, r.y, r.width, r.height];
                })()
                """,
                return_by_value=True,
            ),
            timeout=12,
        )
        vals = list(rect) if isinstance(rect, (list, tuple)) else []
        present = bool(vals and vals[0])
        rx = float(vals[1]) if len(vals) > 1 else 0.0
        ry = float(vals[2]) if len(vals) > 2 else 0.0
        w = float(vals[3]) if len(vals) > 3 else 0.0
        h = float(vals[4]) if len(vals) > 4 else 0.0
        if present and w >= 10 and h >= 10:
            # Widget rendered + clickable. We run AFTER the keyboard solve,
            # so a rendered widget here means keyboard didn't clear it this
            # round. Debug — the cleared/cached lines are the real signal.
            log.debug(
                "Turnstile widget present (size=%.0fx%.0f); humanized click", w, h
            )
            x = int(rx + 30)
            y = int(ry + h / 2)
            await human_mouse_click(page, x, y)
        else:
            # No interactable iframe. This is the COMMON success path: the
            # keyboard solve (which ran first) already cleared the challenge,
            # so the Turnstile iframe is gone. Also covers "not rendered yet"
            # on a slow box. Either way nothing to click — debug, not info,
            # so it stops reading like a failure.
            log.debug(
                "Turnstile iframe absent (cleared or not yet rendered); "
                "no click this round"
            )
    except (TimeoutError, Exception):
        log.debug("Humanized mouse click failed", exc_info=True)


async def solve_challenge_on_page(
    page,  # noqa: ANN001
    url: str,
    *,
    settle_seconds: float,
    solve_timeout: float,
    domain: str | None = None,
    progress: ProgressCb | None = None,
) -> bool:
    """Settle the page, then drive a state machine off the live page state
    until the challenge clears or the solve budget runs out.

    Two phases:
      1. ``settle_seconds`` (``config.challenge_wait_seconds``) — let
         Cloudflare's challenge JS start running.
      2. ``solve_timeout`` (``config.solve_timeout_seconds``) — poll
         :meth:`_classify_page_state` once a second and react to it (see
         :class:`CFPageState`): solve a rendered checkbox, wait out a
         running interstitial, reload an errored/wedged one, and fail fast
         on a hard block — instead of reloading on a blind timer.

    Returns ``True`` if cleared within the budget, ``False`` otherwise.
    Cookie / HTML extraction is the caller's job — this only handles the
    challenge clearance gate so the solve flow has one place for it.

    ``domain`` makes success cf_clearance-aware: Cloudflare can flip the
    interstitial title away before Turnstile finishes issuing cf_clearance,
    and on slow hardware a single solve click often doesn't take. When a
    ``domain`` is given (the solve path, which exists to MINT cf_clearance
    for curl_cffi), we keep re-dispatching the solve until the cookie
    actually lands — not merely until the title changes. Without a
    ``domain`` (the browser-fetch path, which just needs the HTML and works
    for JS-only-gated sites that issue no cf_clearance) the title gate alone
    decides.
    """
    safe_url = bypass_log_url(url)
    emit(progress, "Waiting for Cloudflare to check your browser…")
    await asyncio.sleep(settle_seconds)

    # After the interstitial clears, wait at most this long for cf_clearance
    # to commit before accepting the page without it. The content is already
    # the result; the cookie is only a caching bonus for the next search.
    cookie_grace = 12.0
    # Re-dispatch the Turnstile solve on this WALL-CLOCK cadence (not poll
    # count): a single classify eval can cost ~5-6s on a CPU-starved NAS, so
    # a ``poll % N`` cadence stretches unpredictably. Real time keeps the
    # attempt rate hardware-independent (~12 tries per 180s budget).
    solve_interval = 15.0
    # An interstitial that makes no progress for this long is wedged or
    # (for an INTERACTIVE challenge) having its checkbox withheld by CF
    # (flagged IP / soft block). Generous on purpose: CF's own challenge
    # meta-refresh is 360s and the orchestrator needs uninterrupted time to
    # run its fingerprint/PoW — the old 25s metronome reset that mid-run and
    # could itself be why the widget never appeared. We reload at most
    # ``max_reloads`` times, then fail fast rather than loop the whole budget.
    stall_window = 60.0
    max_reloads = 2
    loop = asyncio.get_event_loop()
    deadline = loop.time() + solve_timeout
    last_solve_at: float | None = None
    off_since: float | None = None
    stall_since: float | None = None
    reloads = 0
    solve_attempts = 0

    async def _reload(reason: str) -> bool:
        """Reload once to re-trigger a wedged/withheld challenge. Returns
        False when the reload budget is spent (caller should give up)."""
        nonlocal reloads, last_solve_at, stall_since
        if reloads >= max_reloads:
            return False
        reloads += 1
        last_solve_at = None
        stall_since = None
        log.info(
            "CF challenge %s on %s; reloading page (%d/%d)",
            reason,
            safe_url,
            reloads,
            max_reloads,
        )
        emit(progress, "Challenge stalled; reloading page…")
        try:
            await asyncio.wait_for(page.reload(), timeout=15)
        except Exception:
            log.debug("Page reload failed", exc_info=True)
        return True

    while loop.time() < deadline:
        state, ctype = await classify_page_state(page)
        now = loop.time()

        if state is CFPageState.CONTENT:
            # Real page is up. (Don't accept on cf_clearance ALONE while
            # still on the interstitial: CF sets the cookie a beat before the
            # DOM redirects off "Just a moment". Here we're already off it.)
            if domain is None or await browser_has_cookie(page, domain, "cf_clearance"):
                emit(progress, "Challenge cleared")
                return True
            # Content up but cf_clearance not committed yet; brief grace,
            # then accept without a cookie to cache.
            if off_since is None:
                off_since = now
            elif now - off_since >= cookie_grace:
                log.info(
                    "Challenge cleared for %s but cf_clearance not captured; "
                    "using the page without caching a cookie",
                    safe_url,
                )
                emit(progress, "Challenge cleared (no cookie to cache)")
                return True

        elif state is CFPageState.WIDGET:
            off_since = stall_since = None
            # (Re)dispatch the solve on first sight of the checkbox, then
            # once per SOLVE_INTERVAL of wall-clock time.
            if last_solve_at is None or (now - last_solve_at) >= solve_interval:
                last_solve_at = now
                solve_attempts += 1
                log.info(
                    "Solving Cloudflare Turnstile checkbox for %s (attempt %d)",
                    safe_url,
                    solve_attempts,
                )
                emit(
                    progress,
                    f"Solving Turnstile checkbox (attempt {solve_attempts})…",
                )
                try:
                    # Cap the interaction so a stalled CDP call can't block
                    # clear-detection: the challenge often auto-clears in the
                    # real browser WITHOUT our click, so the priority is to
                    # return to the poll loop and notice the clear.
                    await asyncio.wait_for(solve_via_keyboard(page), timeout=12)
                except Exception:
                    log.debug("Turnstile solve attempt failed", exc_info=True)

        elif state is CFPageState.BLOCKED:
            # Hard firewall block (1020 / "you have been blocked"). Not
            # solvable by clicking — fail fast so the caller's breaker trips
            # instead of burning the whole budget re-polling it.
            log.warning(
                "CF served a hard block for %s (not a solvable challenge); giving up",
                safe_url,
            )
            emit(progress, "Blocked by Cloudflare (not a solvable challenge)")
            return False

        elif state is CFPageState.ERROR:
            # Challenge JS errored. A reload re-triggers it; out of reloads,
            # it won't recover — give up.
            off_since = None
            if not await _reload("errored"):
                log.warning(
                    "CF challenge errored on %s and reload budget spent; giving up",
                    safe_url,
                )
                emit(progress, "Challenge failed to run; giving up")
                return False

        else:
            # INTERSTITIAL or UNKNOWN: "Just a moment…" orchestrator running
            # (or page unreadable), no checkbox yet. Expect it to auto-pass
            # or render a widget — WAIT, don't poke it. Only act on a stall.
            off_since = None
            if stall_since is None:
                stall_since = now
                emit(progress, "Cloudflare is checking your browser…")
                # TEMP DIAGNOSTIC: snapshot what the page actually is on first
                # interstitial sight (automation-leak signals + widget state).
                await debug_dump_challenge(page, url)
            elif now - stall_since >= stall_window:
                # No transition for a full stall window. A MANAGED /
                # non-interactive challenge clears itself given time, so keep
                # waiting it out. An INTERACTIVE one should have shown a
                # checkbox by now — CF is withholding it (flagged) or the
                # orchestrator wedged: reload once, then give up rather than
                # loop the whole budget.
                if ctype is CFChallengeType.MANAGED:
                    stall_since = now  # reset the window; keep waiting
                elif not await _reload("stalled with no checkbox"):
                    log.warning(
                        "CF interstitial on %s never produced a checkbox or "
                        "cleared (likely IP-flagged soft block); giving up",
                        safe_url,
                    )
                    emit(progress, "Challenge never appeared; giving up")
                    return False

        await asyncio.sleep(1)
    # Budget exhausted. Success = the interstitial actually cleared (the page
    # HTML is fetchable). The cf_clearance chase was best-effort — don't fail
    # a genuinely-cleared JS-only-gated page just because it issued no cookie.
    return not await is_on_challenge_page(page)
