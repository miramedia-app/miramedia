"""Thread-safe last-known-good mirror ordering for native indexer sites."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from urllib.parse import urlparse


def _canonical_https_origin(value: str) -> str | None:
    """Return a canonical bare HTTPS origin, or None for invalid input."""
    try:
        parsed = urlparse(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme.lower() != "https"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        return None
    host = f"[{hostname.lower()}]" if ":" in hostname else hostname.lower()
    authority = host if port in (None, 443) else f"{host}:{port}"
    return f"https://{authority}"


def is_allowed_mirror_origin(origin: str, mirrors: Iterable[str]) -> bool:
    """True when ``origin`` is an https URL whose origin is in ``mirrors``.

    Used to reject redirect-derived origins that leave the configured mirror
    set — a malicious mirror must not be able to steer detail fetches to an
    arbitrary host.
    """
    normalized = _canonical_https_origin(origin)
    if normalized is None:
        return False
    return normalized in {
        candidate
        for mirror in mirrors
        if (candidate := _canonical_https_origin(mirror)) is not None
    }


def response_origin(response: object, fallback: str) -> str:
    """Return the final response origin, or a slash-trimmed fallback."""
    parsed = urlparse(str(getattr(response, "url", "")))
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return fallback.rstrip("/")


@dataclass
class MirrorHealth:
    consecutive_failures: int = 0
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    demoted_until: float = 0.0

    @property
    def demoted(self) -> bool:
        return self.demoted_until > 0 and time.monotonic() < self.demoted_until


class MirrorHealthRegistry:
    """Search results of each mirror, in the memory of this process.

    A mirror with several failures in a row goes to the end of the order for some
    minutes. It is never left out, because it can be the only one that works.
    """

    _FAILURES_TO_DEMOTE = 3
    _DEMOTE_SECONDS = 300.0

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str], MirrorHealth] = {}
        self._lock = threading.Lock()

    def record_success(self, site: str, mirror: str) -> None:
        with self._lock:
            entry = self._entries.setdefault((site, mirror), MirrorHealth())
            entry.consecutive_failures = 0
            entry.demoted_until = 0.0
            entry.last_success_at = datetime.now(UTC)

    def record_failure(self, site: str, mirror: str) -> None:
        with self._lock:
            entry = self._entries.setdefault((site, mirror), MirrorHealth())
            entry.consecutive_failures += 1
            entry.last_failure_at = datetime.now(UTC)
            if entry.consecutive_failures >= self._FAILURES_TO_DEMOTE:
                entry.demoted_until = time.monotonic() + self._DEMOTE_SECONDS

    def get(self, site: str, mirror: str) -> MirrorHealth:
        with self._lock:
            return replace(self._entries.get((site, mirror), MirrorHealth()))

    def demoted_last(self, site: str, mirrors: Iterable[str]) -> tuple[str, ...]:
        """``mirrors`` in the same order, with the demoted ones at the end."""
        return tuple(sorted(mirrors, key=lambda mirror: self.get(site, mirror).demoted))

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


mirror_health = MirrorHealthRegistry()


class MirrorPreference:
    """Instance-local hint for which mirror to try first.

    Callers must iterate the entire snapshot from :meth:`ordered`; the preferred
    mirror is an optimization only and must never be used to skip mirrors.
    """

    def __init__(self, mirrors: Iterable[str]) -> None:
        seen: set[str] = set()
        normalized: list[str] = []
        for mirror in mirrors:
            if mirror in seen:
                continue
            seen.add(mirror)
            normalized.append(mirror)
        if not normalized:
            msg = "mirror list must not be empty"
            raise ValueError(msg)
        self._mirrors = tuple(normalized)
        self._preferred = self._mirrors[0]
        self._lock = threading.Lock()

    def ordered(self) -> tuple[str, ...]:
        with self._lock:
            preferred = self._preferred
            mirrors = self._mirrors
        if preferred == mirrors[0]:
            return mirrors
        rest = tuple(mirror for mirror in mirrors if mirror != preferred)
        return (preferred, *rest)

    def mark_success(self, mirror: str) -> None:
        """Move ``mirror`` to the front of future ``ordered()`` snapshots.

        Unknown mirrors are ignored: preference is a pure optimization and a
        stale/redirect-derived origin must never fail an otherwise successful
        request.
        """
        if mirror not in self._mirrors:
            return
        with self._lock:
            self._preferred = mirror
