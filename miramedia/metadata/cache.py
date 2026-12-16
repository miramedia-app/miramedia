"""In-process TTL cache for metadata provider lookups.

Library scans and scheduled metadata refreshes can repeat the same lookup.
``cached`` stores successful results in per-method TTL caches. The key
includes the settings namespace captured when a provider is constructed.

The cache is process-local. The event loop and ``asyncio.to_thread``
workers both use it. cachetools ``TTLCache`` is not thread-safe
(https://cachetools.readthedocs.io/en/stable/), so every shared cache,
generation, and entry-token update takes ``_lock``.
"""

from __future__ import annotations

import contextvars
import hashlib
import inspect
import json
import os
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps
from typing import Any

from cachetools import TTLCache

from miramedia.metadata.config import MetadataProviderConfig

_DEFAULT_NAMESPACE = "default"
_DEFAULT_TTL = int(
    os.getenv("MIRAMEDIA_METADATA_CACHE_TTL_SECONDS", str(60 * 60 * 24))
)  # 24h
# Conservative default — a single cached Show/Movie payload is ~500KB once
# season/episode embeds are materialised, so 1024 entries ≈ ~500MB worst
# case. On a NAS deployment that's the limit we want to budget before
# eviction kicks in. Operators can raise via env if they have RAM to spare.
_DEFAULT_MAXSIZE = int(os.getenv("MIRAMEDIA_METADATA_CACHE_MAXSIZE", "1024"))

# Separate caches per call shape so a `get_show` and `search_show("foo")`
# don't collide. Keyed by a tuple of (namespace, args, kwargs).
_caches: dict[str, TTLCache] = {}
_generations: dict[str, int] = {}
_lock = threading.Lock()
_CacheKey = tuple[Any, ...]


@dataclass
class _EntryState:
    token: int = 0
    publish_fence: int = 0
    inflight: int = 0


_entry_states: dict[str, dict[_CacheKey, _EntryState]] = {}


@dataclass
class _RefreshScope:
    """Mutable flag shared with workers that copied this context.

    ``asyncio.to_thread`` copies the context by reference to this object.
    https://docs.python.org/3.13/library/asyncio-task.html#asyncio.to_thread
    https://docs.python.org/3.13/library/contextvars.html
    """

    closed: bool = False

    def close(self) -> None:
        with _lock:
            self.closed = True


_refresh_scope: contextvars.ContextVar[_RefreshScope | None] = contextvars.ContextVar(
    "miramedia_metadata_forced_refresh",
    default=None,
)


@dataclass
class _Ticket:
    is_hit: bool
    hit: object
    generation: int
    token: int
    publish_fence: int
    refreshing: bool
    scope: _RefreshScope | None
    reserved: bool


@dataclass
class CacheStats:
    """Per-cache hit/miss/set counters.

    Integer ``+= 1`` is GIL-atomic under CPython, so we deliberately skip
    locking — being off by a handful under extreme concurrency is fine for
    observability and avoids contention in a hot path.
    """

    hits: int = 0
    misses: int = 0
    sets: int = 0

    @property
    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0


_stats: dict[str, CacheStats] = {}


def _get_stats(name: str) -> CacheStats:
    # ``setdefault`` is GIL-atomic on a dict, so two concurrent callers can't
    # both win — the loser discards its fresh ``CacheStats`` and reads the
    # winner's row.
    stats = _stats.get(name)
    if stats is None:
        stats = _stats.setdefault(name, CacheStats())
    return stats


def _get_cache(name: str, ttl: int | None = None) -> TTLCache:
    """Return the named cache, creating it under ``_lock`` when needed."""
    with _lock:
        cache = _caches.get(name)
        if cache is None:
            cache = TTLCache(
                maxsize=_DEFAULT_MAXSIZE,
                ttl=ttl if ttl is not None else _DEFAULT_TTL,
            )
            _caches[name] = cache
        # Ensure a stats row exists alongside every cache so get_all_cache_stats
        # reports zero-traffic caches too (handy for spotting unused decorators).
        _get_stats(name)
        return cache


def _canonical_metadata(metadata: MetadataProviderConfig) -> str:
    payload = metadata.model_dump(mode="json")
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def metadata_cache_namespace(metadata: MetadataProviderConfig) -> str:
    """Return a stable digest of one metadata snapshot.

    Secret fields are digest input only. Callers must not log the snapshot,
    the canonical text, or this digest.
    """
    return hashlib.sha256(_canonical_metadata(metadata).encode("utf-8")).hexdigest()


def metadata_settings_differ(
    before: MetadataProviderConfig,
    after: MetadataProviderConfig,
) -> bool:
    """Return whether two metadata snapshots normalize to different values."""
    return _canonical_metadata(before) != _canonical_metadata(after)


def _namespace_of(owner: object) -> str:
    namespace = getattr(owner, "_metadata_cache_namespace", None)
    if isinstance(namespace, str) and namespace:
        return namespace
    return _DEFAULT_NAMESPACE


def _cache_key(
    owner: object,
    args: tuple[object, ...],
    kwargs: dict[str, object],
) -> _CacheKey:
    return (_namespace_of(owner), args, tuple(sorted(kwargs.items())))


def _advance_generation(name: str) -> None:
    _generations[name] = _generations.get(name, 0) + 1


def _reserve_entry(name: str, key: _CacheKey) -> _EntryState:
    states = _entry_states.get(name)
    if states is None:
        states = {}
        _entry_states[name] = states
    state = states.get(key)
    if state is None:
        state = _EntryState()
        states[key] = state
    return state


def _release_entry(name: str, key: _CacheKey) -> None:
    states = _entry_states.get(name)
    if not states:
        return
    state = states.get(key)
    if state is None:
        return
    if state.inflight > 0:
        state.inflight -= 1
    if state.inflight == 0:
        states.pop(key, None)
        if not states:
            _entry_states.pop(name, None)


def _begin(name: str, cache: TTLCache, key: _CacheKey) -> _Ticket:
    with _lock:
        scope = _refresh_scope.get()
        generation = _generations.get(name, 0)
        # A worker can enter a nested call after its copied scope has closed.
        # Run the provider, but leave entries, tokens, and fences unchanged.
        if scope is not None and scope.closed:
            return _Ticket(
                is_hit=False,
                hit=None,
                generation=generation,
                token=0,
                publish_fence=0,
                refreshing=True,
                scope=scope,
                reserved=False,
            )
        if scope is not None:
            cache.pop(key, None)
            state = _reserve_entry(name, key)
            state.token += 1
            state.inflight += 1
            return _Ticket(
                is_hit=False,
                hit=None,
                generation=generation,
                token=state.token,
                publish_fence=state.publish_fence,
                refreshing=True,
                scope=scope,
                reserved=True,
            )
        hit = cache.get(key)
        if hit is not None:
            return _Ticket(
                is_hit=True,
                hit=hit,
                generation=generation,
                token=0,
                publish_fence=0,
                refreshing=False,
                scope=None,
                reserved=False,
            )
        state = _reserve_entry(name, key)
        state.inflight += 1
        return _Ticket(
            is_hit=False,
            hit=None,
            generation=generation,
            token=state.token,
            publish_fence=state.publish_fence,
            refreshing=False,
            scope=None,
            reserved=True,
        )


def _publish(
    name: str,
    cache: TTLCache,
    stats: CacheStats,
    key: _CacheKey,
    ticket: _Ticket,
    result: object,
) -> None:
    if not result:
        return
    if _generations.get(name, 0) != ticket.generation:
        return
    states = _entry_states.get(name)
    if states is None:
        return
    state = states.get(key)
    if state is None or state.token != ticket.token:
        return
    if ticket.refreshing:
        scope = ticket.scope
        if scope is None or scope.closed:
            return
        # Move the fence before the store. A matching start token is not
        # enough for an ordinary fill to replace this refresh.
        state.publish_fence += 1
    elif state.publish_fence != ticket.publish_fence:
        return
    cache[key] = result
    stats.sets += 1


def _commit(
    name: str,
    cache: TTLCache,
    stats: CacheStats,
    key: _CacheKey,
    ticket: _Ticket,
    result: object,
) -> None:
    with _lock:
        try:
            _publish(name, cache, stats, key, ticket, result)
        finally:
            _release_entry(name, key)


def _abort(name: str, key: _CacheKey) -> None:
    with _lock:
        _release_entry(name, key)


def _finish(
    name: str,
    cache: TTLCache,
    stats: CacheStats,
    key: _CacheKey,
    ticket: _Ticket,
    result: object,
    *,
    failed: bool,
) -> None:
    # A closed scope does not reserve entry state, so it must not publish
    # and must not release another caller's in-flight count.
    if not ticket.reserved:
        return
    if failed:
        _abort(name, key)
        return
    _commit(name, cache, stats, key, ticket, result)


@contextmanager
def forced_metadata_refresh() -> Generator[None]:
    """Bypass cache reads until this scope ends.

    ``asyncio.to_thread`` copies the current context, so a worker sees this
    scope. Closing the scope blocks a later cache write. It does not stop
    the worker.
    """
    scope = _RefreshScope()
    token = _refresh_scope.set(scope)
    try:
        yield
    finally:
        scope.close()
        _refresh_scope.reset(token)


def cached(
    name: str, ttl: int | None = None
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorate a sync or async method on a metadata provider.

    Key = (settings namespace, args, sorted kwargs). Instances that do not
    capture a namespace share the default namespace. Self is not part of
    the key, so equal settings still share results.

    Negative results (None / [] / raised exceptions) are NOT cached so a
    transient outage doesn't poison the entry.
    """
    cache = _get_cache(name, ttl=ttl)
    stats = _get_stats(name)

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        is_coro = inspect.iscoroutinefunction(fn)

        if is_coro:

            @wraps(fn)
            async def awrapper(self: object, *args: object, **kwargs: object) -> Any:  # noqa: ANN401 — wraps arbitrary provider methods with dynamic return types
                key = _cache_key(self, args, kwargs)
                ticket = _begin(name, cache, key)
                if ticket.is_hit:
                    stats.hits += 1
                    return ticket.hit
                stats.misses += 1
                failed = False
                result: object = None
                try:
                    result = await fn(self, *args, **kwargs)
                except BaseException:
                    failed = True
                    raise
                finally:
                    _finish(
                        name,
                        cache,
                        stats,
                        key,
                        ticket,
                        result,
                        failed=failed,
                    )
                return result

            return awrapper

        @wraps(fn)
        def swrapper(self: object, *args: object, **kwargs: object) -> Any:  # noqa: ANN401 — wraps arbitrary provider methods with dynamic return types
            key = _cache_key(self, args, kwargs)
            ticket = _begin(name, cache, key)
            if ticket.is_hit:
                stats.hits += 1
                return ticket.hit
            stats.misses += 1
            failed = False
            result: object = None
            try:
                result = fn(self, *args, **kwargs)
            except BaseException:
                failed = True
                raise
            finally:
                _finish(
                    name,
                    cache,
                    stats,
                    key,
                    ticket,
                    result,
                    failed=failed,
                )
            return result

        return swrapper

    return decorator


def get_all_cache_stats() -> dict[str, dict[str, int | float]]:
    """Snapshot of every cache's hit/miss counters. Used by /health detail."""
    result: dict[str, dict[str, int | float]] = {}
    for name, s in _stats.items():
        with _lock:
            size = len(_caches.get(name, ()))
        result[name] = {
            "hits": s.hits,
            "misses": s.misses,
            "sets": s.sets,
            "hit_rate": round(s.hit_rate, 4),
            "size": size,
        }
    return result


def invalidate_all() -> None:
    """Drop every cache entry and advance each cache generation."""
    with _lock:
        names = set(_caches) | set(_generations)
        for cache in _caches.values():
            cache.clear()
        for name in names:
            _advance_generation(name)


def invalidate(name: str) -> None:
    """Drop one cache and advance its generation."""
    with _lock:
        cache = _caches.get(name)
        if cache is not None:
            cache.clear()
        _advance_generation(name)


__all__ = [
    "CacheStats",
    "cached",
    "forced_metadata_refresh",
    "get_all_cache_stats",
    "invalidate",
    "invalidate_all",
    "metadata_cache_namespace",
]
