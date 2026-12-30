from __future__ import annotations

import logging
import math
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import TYPE_CHECKING, ClassVar, TypeVar, cast
from urllib.parse import quote, urlencode, urlparse

import httpx2

from miramedia.indexers import health
from miramedia.indexers.contracts import InvalidResponseError
from miramedia.indexers.http_retry import (
    bounded_request,
    indexer_fanout_deadline,
    indexer_get,
    same_origin,
)
from miramedia.indexers.metrics import inc_mirror_failure
from miramedia.indexers.mirrors import (
    MirrorPreference,
    is_allowed_mirror_origin,
    mirror_health,
)
from miramedia.indexers.release_identity import canonical_btih, usable_title
from miramedia.indexers.schemas import IndexerQueryResult

_T = TypeVar("_T")
_R = TypeVar("_R")
_DETAIL_FETCH_WORKERS = 3
_MIN_MIRROR_BUDGET_SECONDS = 5.0

if TYPE_CHECKING:
    from uuid import UUID

    from miramedia.cloudflare import CloudflareBypass, CloudflareSession
    from miramedia.movies.schemas import Movie
    from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)


_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)


def _log_safe_url(url: str) -> str:
    """Return only the URL origin for logs and error messages."""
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


def _tracker_origin(url: str) -> str:
    """Drop the parts that do not name the tracker: scheme, ``www.``, and path."""
    authority = url.lower().partition("://")[2].partition("/")[0]
    return f"https://{authority.removeprefix('www.')}"


def _session_cookies_for(session: CloudflareSession, url: str) -> dict[str, str]:
    """Cookies of ``session`` that belong to the host of ``url``.

    One session serves every mirror, so its jar also holds cookies of other hosts.
    """
    from miramedia.cloudflare.challenge import cookie_domain_matches

    host = urlparse(url).hostname or ""
    return {
        cookie.name: cookie.value
        for cookie in session.cookies.jar
        if cookie.value is not None and cookie_domain_matches(cookie.domain, host)
    }


@lru_cache(maxsize=1)
def _get_http_client() -> httpx2.Client:
    """Module-level singleton httpx2.Client.

    Reuses TCP connections via HTTP/1.1 keep-alive and is safely shared
    across threads (httpx2.Client is thread-safe for ``send()``).

    HTTP/2 is NOT enabled: the ``h2`` package isn't a hard dep and lazy
    imports inside httpcore2 mean an ``http2=True`` flag here breaks every
    request with ``ModuleNotFoundError`` at first send time. HTTP/1.1
    keep-alive is enough for indexer search volume.

    Binds the local socket to ``0.0.0.0`` (AF_INET) so all outbound
    connections use IPv4. Without this, containers that have no IPv6
    interface (Synology default) but receive an AAAA record from DNS
    crash with ``[Errno 99] Cannot assign requested address`` because the
    kernel refuses to bind an AF_INET6 source. The behaviour shows up
    most often on indexer hosts like limetorrents.info / tracker hosts
    that publish v6 records.
    """
    timeout = httpx2.Timeout(30.0, connect=10.0)
    headers = {"User-Agent": _DEFAULT_USER_AGENT}
    transport = httpx2.HTTPTransport(local_address="0.0.0.0", retries=1)  # noqa: S104 — intentional IPv4 source bind, see docstring
    return httpx2.Client(
        timeout=timeout,
        follow_redirects=True,
        headers=headers,
        # The TCP pool is shared by unrelated sites and users. Never share
        # a provider's session. Sites that need a session create a local one.
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
        transport=transport,
    )


def close_http_client() -> None:
    """Close the cached httpx2.Client. Call from app lifespan finally.

    Idempotent: safe to invoke even if the client was never constructed,
    and never raises so it can sit in a shutdown ``finally`` block.
    """
    try:
        info = _get_http_client.cache_info()
        if info.currsize > 0:
            _get_http_client().close()
            _get_http_client.cache_clear()
    except Exception:  # noqa: BLE001, S110
        pass


# Well-known torrent tracker announce URLs for magnet link construction.
# UDP endpoints cover the common case; HTTP(S) mirrors help on VPNs and
# networks where UDP is blocked. HTTP(S) entries were reviewed 2026-08-09
# (dummy-hash announce probes); Torlink candidates were not copied blindly.
DEFAULT_TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.bittor.pw:1337/announce",
    "udp://public.popcorn-tracker.org:6969/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://exodus.desync.com:6969",
    "udp://open.demonii.com:1337/announce",
    # HTTP(S) — reviewed healthy announces; see plan 324 maintenance notes.
    "http://tracker.opentrackr.org:1337/announce",
    "http://tracker.dler.org:6969/announce",
    "https://tracker.bt4g.com:443/announce",
    "https://tracker.leechshield.link:443/announce",
]

_SIZE_TEXT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([KMGT])i?B", re.IGNORECASE)
_SIZE_MULTIPLIERS = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}


def parse_size_to_bytes(text: str) -> int:
    """Parse a binary size label, such as ``1.5 GB`` or ``700 MiB``."""
    match = _SIZE_TEXT_RE.search(text or "")
    if not match:
        return 0
    try:
        value = float(match.group(1).replace(",", ""))
        if not math.isfinite(value):
            return 0
        size = int(value * _SIZE_MULTIPLIERS[match.group(2).upper()])
    except (ValueError, OverflowError):
        return 0
    return size if 0 < size < 2**63 else 0


def build_magnet(info_hash: str, name: str) -> str:
    """Build a magnet URI from an info hash and display name.

    Raises ``ValueError`` on a malformed info hash — scraped rows with a
    broken hash must be dropped by the caller's existing per-row error
    handling rather than produce a magnet the client can't use.
    """
    cleaned = info_hash.strip()
    if canonical_btih(cleaned) is None:
        msg = f"Invalid btih info hash (len={len(cleaned)})"
        raise ValueError(msg)
    if not usable_title(name):
        msg = "Invalid magnet display name"
        raise ValueError(msg)
    trackers = "&".join(f"tr={quote(t, safe='')}" for t in DEFAULT_TRACKERS)
    return f"magnet:?xt=urn:btih:{cleaned}&dn={quote(name, safe='')}&{trackers}"


def _remaining(deadline: float) -> float:
    """Seconds left of the search budget."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        msg = "search budget exhausted"
        raise RuntimeError(msg)
    return remaining


class BaseSite(ABC):
    """Base class for all native indexer site definitions."""

    name: str
    site_id: UUID
    config_revision: int = 1
    priority: int = 100
    url: str
    supports_tv: bool = True
    supports_movies: bool = True
    private_endpoint: bool = False
    cloudflare_protected: bool = False
    # True when ``latest`` can read a JSON or RSS list of the newest releases.
    has_latest: bool = False
    # Whether this site is enabled when first seeded into the DB. Override to
    # False for sites that are unreliable by default (e.g. Cloudflare-walled).
    # Only applies on first seed — user changes are never overwritten.
    default_enabled: bool = True
    # Path appended to ``url`` for connectivity tests. Defaults to the root.
    # Override when the root isn't representative — e.g. a JSON API whose root
    # 403s behind Cloudflare while its data endpoint serves fine, so probing
    # the root would falsely flag the site as Cloudflare-walled.
    test_path: str = ""
    # Seed-only fallback mirror origins. This class list SEEDS the DB row on
    # first load; the live mirror list is ``self.mirror_urls`` (set from the DB
    # column the UI manages — see ``__init__`` / the native backend). Populate
    # per-site from the tracker's OWN first-party domains only — never
    # third-party unblock proxies (proxyninja / mrunblock / etc.), which inject
    # ads and don't serve the JSON/HTML endpoints these scrapers hit.
    available_urls: ClassVar[list[str]] = []
    # Lazily-built, instance-local last-known-good ordering. Shadowed per
    # instance on first use; the class-level None is only the default.
    _mirror_pref: MirrorPreference | None = None

    def _mirror_list(self) -> tuple[str, ...]:
        """De-duplicated mirror origins, ``url`` first, trailing slash stripped."""
        seen: set[str] = set()
        mirrors: list[str] = []
        for candidate in (self.url, *self.mirror_urls):
            normalized = candidate.rstrip("/")
            if normalized and normalized not in seen:
                seen.add(normalized)
                mirrors.append(normalized)
        return tuple(mirrors)

    def _map_bounded(
        self,
        fn: Callable[[_T], _R],
        items: list[_T],
        *,
        max_workers: int = _DETAIL_FETCH_WORKERS,
    ) -> list[_R | None]:
        """Run ``fn`` over ``items`` with bounded concurrency and stable order."""

        def safe(item: _T) -> _R | None:
            if health.stopped():
                return None
            try:
                return fn(item)
            except Exception as exc:  # noqa: BLE001
                health.note_exception(exc)
                log.debug("%s: detail fetch failed (%s)", self.name, type(exc).__name__)
                return None

        if health.current() is not None or max_workers <= 1 or len(items) < 2:
            return [safe(item) for item in items]
        with ThreadPoolExecutor(
            max_workers=min(max_workers, len(items)),
            thread_name_prefix=f"{self.name}-detail",
        ) as pool:
            return list(pool.map(safe, items))

    def _get_mirror_pref(self) -> MirrorPreference:
        if self._mirror_pref is None:
            self._mirror_pref = MirrorPreference(self._mirror_list())
        return self._mirror_pref

    def _ordered_mirrors(self) -> tuple[str, ...]:
        """All mirrors: the last good one first, the ones that keep failing last."""
        return mirror_health.demoted_last(self.name, self._get_mirror_pref().ordered())

    def _mirror_succeeded(self, origin: str) -> None:
        mirror_health.record_success(self.name, origin)
        self._get_mirror_pref().mark_success(origin)

    def _mirror_failed(self, origin: str) -> None:
        mirror_health.record_failure(self.name, origin)
        inc_mirror_failure(self.name)

    def _fetch_over_mirrors(
        self,
        path: str,
        *,
        params: dict | None = None,
        fetch: Callable[..., _T] | None = None,
        as_json: bool = False,
        parse_json: Callable[[dict | list], _T] | None = None,
        parse_text: Callable[[str], _T] | None = None,
        deadline: float | None = None,
    ) -> _T:
        """Fetch ``path`` from each mirror in preference order until one works.

        ``path`` is appended to each mirror origin. The first mirror that
        returns without raising wins and is promoted for future searches.
        The ``parse_text`` and ``parse_json`` callbacks can reject invalid data before
        promotion. A valid empty result is still a success. The last
        error is re-raised only when every mirror fails; callers keep their
        existing try/except to turn that into an empty result list.
        """
        if deadline is None:
            deadline = indexer_fanout_deadline()
        mirrors = self._ordered_mirrors()
        last_exc: Exception | None = None
        for index, origin in enumerate(mirrors):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or health.stopped():
                break
            mirrors_left = len(mirrors) - index
            slice_seconds = max(_MIN_MIRROR_BUDGET_SECONDS, remaining / mirrors_left)
            mirror_deadline = min(deadline, time.monotonic() + slice_seconds)
            url = f"{origin}{path}"
            try:
                if fetch is not None:
                    payload = fetch(url, params=params)
                    health.validate(self.name, payload)
                elif as_json or parse_json is not None:
                    data = self._fetch_json(
                        url, params=params, deadline=mirror_deadline
                    )
                    health.validate(self.name, data)
                    payload = parse_json(data) if parse_json else cast("_T", data)
                else:
                    text = self._fetch(
                        url,
                        params=params,
                        allowed_origins=self._mirror_list(),
                        deadline=mirror_deadline,
                    )
                    health.validate(self.name, text)
                    payload = parse_text(text) if parse_text else cast("_T", text)
            except Exception as exc:  # record error and try the next mirror  # noqa: BLE001
                last_exc = exc
                health.note_exception(exc)
                log.debug("%s: mirror failed (%s)", self.name, type(exc).__name__)
                self._mirror_failed(origin)
                continue
            self._mirror_succeeded(origin)
            return payload
        if last_exc is not None:
            raise last_exc
        msg = f"{self.name}: no mirrors configured or search budget exhausted"
        raise RuntimeError(msg)

    def __init__(
        self,
        bypass: CloudflareBypass | None = None,
        timeout: int | None = None,
    ) -> None:
        # Limit of one HTTP request. The Cloudflare settings limit a solve.
        self.bypass = bypass
        self.timeout = timeout if timeout is not None else 120
        # Per-instance override of the live failover mirror list. The native
        # backend sets this from the DB column the UI edits; when unset the
        # list falls back to the class seed ``available_urls``.
        self._mirror_urls_override: list[str] | None = None

    @property
    def mirror_urls(self) -> list[str]:
        """Live failover mirror list — DB override if set, else the class seed."""
        if self._mirror_urls_override is not None:
            return self._mirror_urls_override
        return list(self.available_urls)

    @mirror_urls.setter
    def mirror_urls(self, value: list[str]) -> None:
        self._mirror_urls_override = list(value)

    def _require_tracker_origin(self, final_url: str, requested_url: str) -> None:
        """Raise when a redirect leads outside this tracker's own mirrors.

        The one origin rule for every fetch path and site. The ``www.`` form of
        a mirror is the same tracker, and an ``https://`` request never accepts
        a plain HTTP answer.
        """
        secure = final_url.startswith("https://") or (
            final_url.startswith("http://") and requested_url.startswith("http://")
        )
        if not secure or not is_allowed_mirror_origin(
            _tracker_origin(final_url), map(_tracker_origin, self._mirror_list())
        ):
            health.note_failure("unsafe_redirect")
            msg = f"{self.name}: redirected to an unconfigured origin"
            raise RuntimeError(msg)

    def _fetch(
        self,
        url: str,
        params: dict | None = None,
        *,
        allowed_origins: tuple[str, ...] | None = None,
        deadline: float | None = None,
    ) -> str:
        """
        Fetch a URL, handling Cloudflare bypass when configured.
        Returns the response body text.

        For Cloudflare-protected sites we route through
        ``CloudflareSession`` which uses curl_cffi to impersonate a real
        Chrome TLS+HTTP/2 fingerprint. Without that, modern CF rejects the
        request even when we replay the correct ``cf_clearance`` cookie —
        cookies alone aren't enough, the JA3/JA4 fingerprint has to match.
        """
        if deadline is None:
            deadline = indexer_fanout_deadline()
        if self.private_endpoint and urlparse(url).username is not None:
            raise InvalidResponseError(reason="unsafe_redirect")
        if (
            self.cloudflare_protected
            and not self.private_endpoint
            and health.current() is None
            and self.bypass
            and self.bypass.config.enabled
        ):
            full_url = url
            if params:
                full_url = url + ("&" if "?" in url else "?") + urlencode(params)

            # A Cloudflare-protected fetch needs a valid cf_clearance cookie.
            #
            # STEP 1 — curl_cffi via CloudflareSession: rides a cached
            # cf_clearance cookie when one exists (no chromium) and returns the
            # page directly. On a fresh challenge (no cookie yet, or expired) it
            # returns None — it only DETECTS the challenge, it doesn't solve.
            html = self._fetch_via_cloudflare_session(
                full_url,
                tracker_only=allowed_origins is not None,
                timeout=min(float(self.timeout), _remaining(deadline)),
            )
            if html is not None:
                return html

            # STEP 2 — browser solve: no usable cookie, so drive the bypass
            # browser. It clears the challenge, returns the page HTML directly,
            # and caches cf_clearance so the NEXT search rides it via curl_cffi
            # (step 1) and skips chromium.
            if self.bypass:
                # The Cloudflare config limits each phase. The search budget
                # limits the whole operation.
                page = self.bypass.solve(full_url, timeout=_remaining(deadline))
                if page and page.html:
                    if allowed_origins is not None and page.final_url:
                        self._require_tracker_origin(page.final_url, full_url)
                    return page.html

            safe_url = _log_safe_url(full_url)
            msg = (
                f"Cloudflare fetch returned no usable HTML for {safe_url} "
                "(curl_cffi challenged and bypass browser empty)"
            )
            raise RuntimeError(msg)

        client = _get_http_client()
        response = indexer_get(
            client,
            url,
            params=params,
            timeout=self.timeout,
            deadline=deadline,
            validate_redirect=self._require_tracker_origin
            if allowed_origins is not None
            else same_origin,
        )
        response.raise_for_status()
        if allowed_origins is not None:
            self._require_tracker_origin(str(response.url), url)
        elif self.private_endpoint:
            same_origin(str(response.url), url)
        return response.text

    def _fetch_via_cloudflare_session(
        self, url: str, *, tracker_only: bool = False, timeout: float
    ) -> str | None:
        """Fetch ``url`` through ``CloudflareSession`` (curl_cffi).

        Reuses any cached cf_clearance cookie + harvested User-Agent for the
        domain. It does NOT solve — on a fresh challenge it returns ``None`` so
        the caller drives the browser solve. Also returns ``None`` if the
        request errored or returned an HTTP error, so the caller never passes a
        challenge/error page to the parser. ``tracker_only`` raises when the
        answer came from outside the mirror list.
        """
        safe_url = _log_safe_url(url)
        try:
            from miramedia.cloudflare.challenge import is_cloudflare_challenge
            from miramedia.cloudflare.session import CloudflareSession
        except Exception:
            log.debug(
                "CloudflareSession unavailable for curl_cffi fallback", exc_info=True
            )
            return None

        session = getattr(self, "_cf_session", None)
        if session is None:
            try:
                session = CloudflareSession(bypass=self.bypass)
            except Exception:
                log.debug("Failed to build CloudflareSession", exc_info=True)
                return None
            self._cf_session = session  # type: ignore[attr-defined]

        # Send browser-navigation headers. Some sites (1337x) return their
        # generic "Error something went wrong" page for a bare GET to
        # /search/ even with a valid cf_clearance cookie — they expect the
        # request to look like a same-origin navigation. curl_cffi's
        # impersonate profile already sets UA + sec-ch-ua; we add the Referer
        # and Sec-Fetch-* set a real document navigation carries.
        from urllib.parse import urlparse

        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}/"
        headers = {
            "Referer": origin,
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,image/apng,*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
        }

        try:
            response = session.get(url, headers=headers, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "curl_cffi request failed for %s (%s)", safe_url, type(exc).__name__
            )
            return None

        # Before the challenge check, so that only a mirror can start a solve.
        if tracker_only:
            self._require_tracker_origin(response.url, url)

        if is_cloudflare_challenge(response):
            # First request to this domain (or the cached cookie expired): it's
            # behind a Cloudflare challenge. Hand off to the browser solve.
            log.info(
                "Cloudflare challenge on %s; handing off to browser solve", safe_url
            )
            return None
        if response.status_code >= 400:
            log.info(
                "curl_cffi got HTTP %s for %s",
                response.status_code,
                safe_url,
            )
            return None
        # Success without a challenge: fold the (possibly rotated) CF cookies
        # from this response back into the shared cache so the next request —
        # even from a cold session after a restart — keeps riding them and
        # skips the browser solve / Turnstile.
        if self.bypass is not None:
            try:
                self.bypass.refresh_cache_from_cookies(
                    urlparse(url).netloc,
                    _session_cookies_for(session, url),
                    session.headers.get("User-Agent"),
                )
            except Exception:
                log.debug(
                    "CF cache refresh from curl_cffi response failed", exc_info=True
                )
        return response.text

    def _fetch_json(
        self, url: str, params: dict | None = None, *, deadline: float | None = None
    ) -> dict | list:
        """Fetch a URL and parse the JSON response."""
        client = _get_http_client()
        response = indexer_get(
            client,
            url,
            params=params,
            timeout=self.timeout,
            deadline=deadline if deadline is not None else indexer_fanout_deadline(),
            validate_redirect=self._require_tracker_origin,
        )
        response.raise_for_status()
        self._require_tracker_origin(str(response.url), url)
        return response.json()

    def _post_form_json(
        self, url: str, data: dict, *, deadline: float | None = None
    ) -> dict | list:
        """A bounded, single-origin form submission for a documented read API."""
        self._require_tracker_origin(url, url)
        response = bounded_request(
            _get_http_client(),
            url,
            data=data,
            timeout=self.timeout,
            deadline=deadline or indexer_fanout_deadline(),
        )
        if reason := health.note_response(response):
            raise InvalidResponseError(reason)
        same_origin(str(response.url), url)
        return response.json()

    def latest(self) -> list[IndexerQueryResult]:
        """Return the newest releases. Raises when no mirror answers."""
        msg = f"{self.name} has no list of the newest releases"
        raise NotImplementedError(msg)

    @abstractmethod
    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        """Generic keyword search."""

    @abstractmethod
    def search_show(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        """Search for TV content."""

    @abstractmethod
    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        """Search for movie content."""
