"""Metadata cache settings identity and explicit-refresh fences."""

from __future__ import annotations

import asyncio
import contextvars
import threading
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import miramedia.metadata.cache as cache_mod
from miramedia.config import MiraMediaConfig
from miramedia.metadata.backends.native import NativeMetadataProvider
from miramedia.metadata.backends.tmdb import TmdbMetadataProvider
from miramedia.metadata.backends.tvdb import TvdbMetadataProvider
from miramedia.metadata.cache import cached, invalidate, invalidate_all
from miramedia.metadata.schemas import MetaDataProviderSearchResult
from miramedia.settings.service import (
    apply_live_config_from_overrides,
    revert_field_to_toml_default,
)
from tests.fakes import build_movie_service, build_show_service, run_async
from tests.fakes.repositories import (
    FakeMovieRepository,
    FakeShowRepository,
    make_movie,
    make_show,
)

_GATE_TIMEOUT_SECONDS = 5


@pytest.fixture(autouse=True)
def _clear_metadata_caches() -> None:
    import tmdbsimple

    previous_key = getattr(tmdbsimple, "API_KEY", None)
    invalidate_all()
    states = getattr(cache_mod, "_entry_states", None)
    if isinstance(states, dict):
        states.clear()
    yield
    invalidate_all()
    if isinstance(states, dict):
        states.clear()
    tmdbsimple.API_KEY = previous_key


def _force():
    factory = getattr(cache_mod, "forced_metadata_refresh", None)
    if factory is None:
        pytest.fail("forced_metadata_refresh is not available")
    return factory()


def _apply(overrides: dict) -> None:
    apply_live_config_from_overrides(overrides)


def _release_all(events: list[threading.Event] | list[asyncio.Event]) -> None:
    for event in events:
        event.set()


def _join(thread: threading.Thread | None) -> None:
    if thread is None:
        return
    thread.join(timeout=_GATE_TIMEOUT_SECONDS)
    assert not thread.is_alive()


def _thread_in(context: contextvars.Context, target, *args) -> threading.Thread:
    thread = threading.Thread(target=context.run, args=(target, *args))
    thread.start()
    return thread


def _assert_tokens_drained() -> None:
    states = getattr(cache_mod, "_entry_states", None)
    if not isinstance(states, dict):
        pytest.fail("entry token bookkeeping is missing")
    assert states == {}


def _stats(name: str) -> dict[str, int | float]:
    return cache_mod.get_all_cache_stats().get(name, {})


class _TmdbProbe(TmdbMetadataProvider):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    @cached("probe.tmdb.language")
    def probe(self, _key: str) -> str:
        self.calls += 1
        return self.default_language


class _NativeProbe(NativeMetadataProvider):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    @cached("probe.native.language")
    def probe(self, _key: str) -> str:
        self.calls += 1
        languages = self._desired_languages
        return languages[0] if languages else ""


class _FakeTvdb:
    def __init__(self, api_key: str, pin: str = "") -> None:
        del pin
        self.label = "alpha" if api_key.endswith("alpha") else "beta"


class _TvdbProbe(TvdbMetadataProvider):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    @cached("probe.tvdb.key")
    def probe(self, _key: str) -> str:
        self.calls += 1
        return str(getattr(self.client, "label", ""))


def _assert_old_then_new(make, retarget, old_value: str, new_value: str) -> None:
    old = make()
    retarget()
    assert old.probe("title") == old_value
    assert old.calls == 1
    fresh = make()
    assert fresh.probe("title") == new_value
    assert fresh.calls == 1
    assert old.probe("title") == old_value
    assert old.calls == 1
    twin = make()
    assert twin.probe("title") == new_value
    assert twin.calls == 0


def test_old_tmdb_after_language_change() -> None:
    _apply({"metadata": {"tmdb": {"default_language": "en"}}})

    def retarget() -> None:
        _apply({"metadata": {"tmdb": {"default_language": "fr"}}})

    _assert_old_then_new(_TmdbProbe, retarget, "en", "fr")


def test_old_native_after_language_change() -> None:
    _apply({"metadata": {"desired_languages": ["en"]}})

    def retarget() -> None:
        _apply({"metadata": {"desired_languages": ["fr"]}})

    _assert_old_then_new(_NativeProbe, retarget, "en", "fr")


def test_old_tvdb_after_key_change(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "miramedia.metadata.backends.tvdb.TvdbClient",
        _FakeTvdb,
    )
    _apply({"metadata": {"tvdb": {"api_key": "cache-probe-alpha"}}})

    def retarget() -> None:
        _apply({"metadata": {"tvdb": {"api_key": "cache-probe-beta"}}})

    _assert_old_then_new(_TvdbProbe, retarget, "alpha", "beta")


def test_repeated_metadata_settings_do_not_flush() -> None:
    overrides = {"metadata": {"tmdb": {"default_language": "de"}}}
    _apply(overrides)
    first = _TmdbProbe()
    assert first.probe("title") == "de"
    _apply(overrides)
    second = _TmdbProbe()
    assert second.probe("title") == "de"
    assert second.calls == 0
    assert first.calls == 1


def test_unrelated_settings_do_not_flush() -> None:
    _apply({"metadata": {"tmdb": {"default_language": "en"}}})
    first = _TmdbProbe()
    assert first.probe("title") == "en"
    development = MiraMediaConfig().misc.development
    _apply(
        {
            "misc": {"development": not development},
            "metadata": {"tmdb": {"default_language": "en"}},
        }
    )
    second = _TmdbProbe()
    assert second.probe("title") == "en"
    assert second.calls == 0
    assert first.probe("title") == "en"
    assert first.calls == 1


def test_revert_metadata_flushes_and_unrelated_revert_does_not() -> None:
    baseline = MiraMediaConfig.load_isolated().metadata.tmdb.default_language
    changed = "de" if baseline != "de" else "fr"
    _apply(
        {
            "metadata": {"tmdb": {"default_language": changed}},
            "misc": {"development": not MiraMediaConfig().misc.development},
        }
    )
    provider = _TmdbProbe()
    assert provider.probe("title") == changed
    assert provider.calls == 1

    revert_field_to_toml_default(["misc", "development"])
    unchanged = _TmdbProbe()
    assert unchanged.probe("title") == changed
    assert unchanged.calls == 0

    revert_field_to_toml_default(["metadata", "tmdb", "default_language"])
    assert provider.probe("title") == changed
    assert provider.calls == 2
    restored = _TmdbProbe()
    assert restored.probe("title") == baseline
    assert restored.calls == 1


def test_distinct_namespaces_do_not_share_and_default_namespace_does() -> None:
    class _Left:
        _metadata_cache_namespace = "ns-left"
        calls = 0

        @cached("probe.namespace.share")
        def lookup(self, _key: str) -> str:
            type(self).calls += 1
            return f"left:{_key}"

    class _Right:
        _metadata_cache_namespace = "ns-right"

        @cached("probe.namespace.share")
        def lookup(self, _key: str) -> str:
            return f"right:{_key}"

    class _Plain:
        calls = 0

        @cached("probe.namespace.default")
        def lookup(self, _key: str) -> str:
            type(self).calls += 1
            return f"plain:{_key}"

    left = _Left()
    assert left.lookup("title") == "left:title"
    assert _Right().lookup("title") == "right:title"
    assert left.calls == 1

    first = _Plain()
    second = _Plain()
    assert first.lookup("title") == "plain:title"
    assert second.lookup("title") == "plain:title"
    assert _Plain.calls == 1


def _sync_blocker(cache_name: str, results: list[str]):
    lock = threading.Lock()
    entered = [threading.Event() for _ in results]
    release = [threading.Event() for _ in results]

    class _Provider:
        calls = 0

        @cached(cache_name)
        def lookup(self, _key: str) -> str:
            with lock:
                index = _Provider.calls
                _Provider.calls += 1
            if index >= len(results):
                msg = "unexpected extra provider call"
                raise AssertionError(msg)
            entered[index].set()
            if not release[index].wait(timeout=_GATE_TIMEOUT_SECONDS):
                msg = "test gate was not released"
                raise AssertionError(msg)
            return results[index]

    return _Provider(), entered, release


def _async_blocker(cache_name: str, results: list[str]):
    entered = [asyncio.Event() for _ in results]
    release = [asyncio.Event() for _ in results]

    class _Provider:
        calls = 0

        @cached(cache_name)
        async def lookup(self, _key: str) -> str:
            index = _Provider.calls
            _Provider.calls += 1
            if index >= len(results):
                msg = "unexpected extra provider call"
                raise AssertionError(msg)
            entered[index].set()
            await asyncio.wait_for(release[index].wait(), timeout=_GATE_TIMEOUT_SECONDS)
            return results[index]

    return _Provider(), entered, release


def test_late_sync_fill_does_not_republish_after_invalidate() -> None:
    entered = threading.Event()
    release = threading.Event()

    class _Provider:
        calls = 0

        @cached("late.sync")
        def lookup(self, _key: str) -> str:
            type(self).calls += 1
            if type(self).calls == 1:
                entered.set()
                if not release.wait(timeout=_GATE_TIMEOUT_SECONDS):
                    msg = "test gate was not released"
                    raise AssertionError(msg)
            return "stale"

    provider = _Provider()
    thread = None
    try:
        thread = threading.Thread(target=provider.lookup, args=("title",))
        thread.start()
        assert entered.wait(timeout=_GATE_TIMEOUT_SECONDS)
        invalidate("late.sync")
        release.set()
        _join(thread)
        assert provider.calls == 1
        assert provider.lookup("title") == "stale"
        assert provider.calls == 2
    finally:
        release.set()
        _join(thread)


def test_late_async_fill_does_not_republish_after_invalidate_all() -> None:
    async def main() -> None:
        entered = asyncio.Event()
        release = asyncio.Event()

        class _Provider:
            calls = 0

            @cached("late.async")
            async def lookup(self, _key: str) -> str:
                type(self).calls += 1
                if type(self).calls == 1:
                    entered.set()
                    await asyncio.wait_for(
                        release.wait(),
                        timeout=_GATE_TIMEOUT_SECONDS,
                    )
                return "stale"

        provider = _Provider()
        task = asyncio.create_task(provider.lookup("title"))
        try:
            await asyncio.wait_for(entered.wait(), timeout=_GATE_TIMEOUT_SECONDS)
            invalidate_all()
            release.set()
            assert await task == "stale"
            assert provider.calls == 1
            assert await provider.lookup("title") == "stale"
            assert provider.calls == 2
        finally:
            release.set()
            if not task.done():
                task.cancel()

    run_async(main())


def test_late_fill_after_metadata_change_does_not_republish() -> None:
    _apply({"metadata": {"tmdb": {"default_language": "en"}}})
    entered = threading.Event()
    release = threading.Event()

    class _BlockingProbe(_TmdbProbe):
        @cached("probe.tmdb.late")
        def probe(self, _key: str) -> str:
            self.calls += 1
            entered.set()
            if not release.wait(timeout=_GATE_TIMEOUT_SECONDS):
                msg = "test gate was not released"
                raise AssertionError(msg)
            return self.default_language

    provider = _BlockingProbe()
    thread = None
    try:
        thread = threading.Thread(target=provider.probe, args=("title",))
        thread.start()
        assert entered.wait(timeout=_GATE_TIMEOUT_SECONDS)
        _apply({"metadata": {"tmdb": {"default_language": "fr"}}})
        release.set()
        _join(thread)
        assert provider.calls == 1
        assert provider.probe("title") == "en"
        assert provider.calls == 2
        fresh = _BlockingProbe()
        assert fresh.probe("title") == "fr"
        assert fresh.calls == 1
    finally:
        release.set()
        _join(thread)


def test_cache_stats_keep_hit_miss_and_set_counts() -> None:
    class _Provider:
        @cached("stats.basic")
        def lookup(self, _key: str) -> str | None:
            if _key == "empty":
                return None
            return "value"

    provider = _Provider()
    before = _stats("stats.basic")
    assert provider.lookup("title") == "value"
    assert provider.lookup("title") == "value"
    assert provider.lookup("empty") is None
    assert provider.lookup("empty") is None
    after = _stats("stats.basic")
    assert after["misses"] - before.get("misses", 0) == 3
    assert after["hits"] - before.get("hits", 0) == 1
    assert after["sets"] - before.get("sets", 0) == 1


def test_explicit_refresh_replaces_one_entry_and_keeps_stats() -> None:
    class _Provider:
        calls = 0

        @cached("refresh.sync")
        def lookup(self, _key: str) -> str:
            type(self).calls += 1
            return f"value-{type(self).calls}"

    provider = _Provider()
    before = _stats("refresh.sync")
    assert provider.lookup("touch") == "value-1"
    assert provider.lookup("keep") == "value-2"
    with _force():
        assert provider.lookup("touch") == "value-3"
    assert provider.lookup("touch") == "value-3"
    assert provider.lookup("keep") == "value-2"
    assert provider.calls == 3
    after = _stats("refresh.sync")
    assert after["misses"] - before.get("misses", 0) == 3
    assert after["hits"] - before.get("hits", 0) == 2
    assert after["sets"] - before.get("sets", 0) == 3


def test_async_explicit_refresh_returns_new_value() -> None:
    async def main() -> None:
        class _Provider:
            calls = 0

            @cached("refresh.async")
            async def lookup(self, _key: str) -> str:
                type(self).calls += 1
                return f"value-{type(self).calls}"

        provider = _Provider()
        assert await provider.lookup("title") == "value-1"
        with _force():
            assert await provider.lookup("title") == "value-2"
        assert await provider.lookup("title") == "value-2"
        assert provider.calls == 2

    run_async(main())


def test_refresh_success_wins_over_later_ordinary_fill() -> None:
    provider, entered, release = _sync_blocker(
        "order.sync",
        ["refreshed", "ordinary"],
    )
    refresh_thread = None
    ordinary_thread = None
    try:
        with _force():
            refresh_thread = _thread_in(
                contextvars.copy_context(),
                provider.lookup,
                "title",
            )
            assert entered[0].wait(timeout=_GATE_TIMEOUT_SECONDS)
            ordinary_thread = _thread_in(
                contextvars.Context(),
                provider.lookup,
                "title",
            )
            assert entered[1].wait(timeout=_GATE_TIMEOUT_SECONDS)
            release[0].set()
            _join(refresh_thread)
            release[1].set()
            _join(ordinary_thread)
        assert provider.lookup("title") == "refreshed"
        assert provider.calls == 2
    finally:
        _release_all(release)
        _join(refresh_thread)
        _join(ordinary_thread)


def test_async_refresh_success_wins_over_later_ordinary_fill() -> None:
    async def main() -> None:
        provider, entered, release = _async_blocker(
            "order.async",
            ["refreshed", "ordinary"],
        )
        start_ordinary = asyncio.Event()
        ordinary_task = None
        refresh_task = None

        async def ordinary() -> str:
            await start_ordinary.wait()
            return await provider.lookup("title")

        ordinary_task = asyncio.create_task(ordinary())
        try:
            with _force():
                refresh_task = asyncio.create_task(provider.lookup("title"))
                await asyncio.wait_for(entered[0].wait(), timeout=_GATE_TIMEOUT_SECONDS)
                start_ordinary.set()
                await asyncio.wait_for(entered[1].wait(), timeout=_GATE_TIMEOUT_SECONDS)
                release[0].set()
                assert await refresh_task == "refreshed"
                release[1].set()
                assert await ordinary_task == "ordinary"
            assert await provider.lookup("title") == "refreshed"
            assert provider.calls == 2
        finally:
            _release_all(release)
            start_ordinary.set()
            for task in (refresh_task, ordinary_task):
                if task is not None and not task.done():
                    task.cancel()

    run_async(main())


def test_older_ordinary_fill_cannot_overwrite_refresh() -> None:
    provider, entered, release = _sync_blocker(
        "order.older",
        ["ordinary", "refreshed"],
    )
    ordinary_thread = None
    refresh_thread = None
    try:
        ordinary_thread = _thread_in(contextvars.Context(), provider.lookup, "title")
        assert entered[0].wait(timeout=_GATE_TIMEOUT_SECONDS)
        with _force():
            refresh_thread = _thread_in(
                contextvars.copy_context(),
                provider.lookup,
                "title",
            )
            assert entered[1].wait(timeout=_GATE_TIMEOUT_SECONDS)
            release[1].set()
            _join(refresh_thread)
        release[0].set()
        _join(ordinary_thread)
        assert provider.lookup("title") == "refreshed"
        assert provider.calls == 2
    finally:
        _release_all(release)
        _join(ordinary_thread)
        _join(refresh_thread)


def test_slower_older_refresh_cannot_overwrite_later_refresh() -> None:
    provider, entered, release = _sync_blocker(
        "refresh.overlap",
        ["older", "newer"],
    )
    older = None
    newer = None
    try:
        with _force():
            older_ctx = contextvars.copy_context()
            older = _thread_in(older_ctx, provider.lookup, "title")
            assert entered[0].wait(timeout=_GATE_TIMEOUT_SECONDS)
            newer_ctx = contextvars.copy_context()
            newer = _thread_in(newer_ctx, provider.lookup, "title")
            assert entered[1].wait(timeout=_GATE_TIMEOUT_SECONDS)
            release[1].set()
            _join(newer)
            release[0].set()
            _join(older)
        assert provider.lookup("title") == "newer"
        assert provider.calls == 2
        _assert_tokens_drained()
    finally:
        _release_all(release)
        _join(older)
        _join(newer)


def test_empty_and_error_refresh_drop_positive_entries() -> None:
    class _Provider:
        def __init__(self) -> None:
            self.calls = 0
            self.mode = "value"

        @cached("refresh.negative")
        def lookup(self, _key: str) -> str | list[str] | None:
            self.calls += 1
            if self.mode == "empty":
                return None
            if self.mode == "blank":
                return []
            if self.mode == "error":
                msg = "provider failed"
                raise RuntimeError(msg)
            return "kept"

    provider = _Provider()
    assert provider.lookup("title") == "kept"
    provider.mode = "empty"
    with _force():
        assert provider.lookup("title") is None
    provider.mode = "value"
    assert provider.lookup("title") == "kept"
    assert provider.calls == 3

    provider.mode = "blank"
    with _force():
        assert provider.lookup("title") == []
    provider.mode = "value"
    assert provider.lookup("title") == "kept"
    assert provider.calls == 5

    provider.mode = "error"
    with pytest.raises(RuntimeError, match="provider failed"):
        with _force():
            provider.lookup("title")
    provider.mode = "value"
    assert provider.lookup("title") == "kept"
    assert provider.calls == 7


def test_negative_ordinary_results_stay_uncached() -> None:
    class _Provider:
        calls = 0

        @cached("refresh.ordinary-negative")
        def lookup(self, _key: str) -> list[str]:
            type(self).calls += 1
            return []

    provider = _Provider()
    assert provider.lookup("title") == []
    assert provider.lookup("title") == []
    assert provider.calls == 2


def test_cancelled_async_refresh_drops_positive_entry() -> None:
    async def main() -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        class _Provider:
            calls = 0

            @cached("refresh.cancel")
            async def lookup(self, _key: str) -> str:
                type(self).calls += 1
                if type(self).calls == 1:
                    return "seed"
                if type(self).calls == 2:
                    started.set()
                    await release.wait()
                    return "fresh"
                return "after"

        provider = _Provider()
        assert await provider.lookup("title") == "seed"
        task = None
        try:
            with _force():
                task = asyncio.create_task(provider.lookup("title"))
                await asyncio.wait_for(started.wait(), timeout=_GATE_TIMEOUT_SECONDS)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            assert provider.calls == 2
            assert await provider.lookup("title") == "after"
            assert provider.calls == 3
        finally:
            release.set()
            if task is not None and not task.done():
                task.cancel()

    run_async(main())


def test_to_thread_refresh_publishes_while_scope_is_open() -> None:
    async def main() -> None:
        class _Provider:
            calls = 0

            @cached("refresh.thread.open")
            def lookup(self, _key: str) -> str:
                type(self).calls += 1
                return f"value-{type(self).calls}"

        provider = _Provider()
        assert provider.lookup("title") == "value-1"
        with _force():
            assert await asyncio.to_thread(provider.lookup, "title") == "value-2"
        outside = asyncio.create_task(asyncio.to_thread(provider.lookup, "title"))
        assert await outside == "value-2"
        assert provider.calls == 2

    run_async(main())


def test_ended_scope_blocks_late_thread_publish() -> None:
    async def main() -> None:
        started = threading.Event()
        release = threading.Event()

        class _Provider:
            calls = 0

            @cached("refresh.thread.end")
            def lookup(self, _key: str) -> str:
                type(self).calls += 1
                if type(self).calls == 1:
                    return "seed"
                started.set()
                if not release.wait(timeout=_GATE_TIMEOUT_SECONDS):
                    msg = "test gate was not released"
                    raise AssertionError(msg)
                return "from-thread"

        provider = _Provider()
        assert provider.lookup("title") == "seed"
        holder: list[asyncio.Task[str]] = []
        try:
            with _force():
                holder.append(
                    asyncio.create_task(asyncio.to_thread(provider.lookup, "title"))
                )
                assert await asyncio.to_thread(started.wait, _GATE_TIMEOUT_SECONDS)
            # The worker is still inside the provider call. Closing the scope
            # blocks the cache write. It does not stop the thread.
            release.set()
            assert await holder[0] == "from-thread"
            assert provider.calls == 2
            assert provider.lookup("title") == "from-thread"
            assert provider.calls == 3
        finally:
            release.set()

    run_async(main())


def test_cancelled_scope_blocks_late_thread_publish() -> None:
    async def main() -> None:
        started = threading.Event()
        release = threading.Event()

        class _Provider:
            calls = 0

            @cached("refresh.thread.cancel")
            def lookup(self, _key: str) -> str:
                type(self).calls += 1
                if type(self).calls == 1:
                    return "seed"
                started.set()
                if not release.wait(timeout=_GATE_TIMEOUT_SECONDS):
                    msg = "test gate was not released"
                    raise AssertionError(msg)
                return "from-thread"

        provider = _Provider()
        assert provider.lookup("title") == "seed"
        holder: list[asyncio.Task[str]] = []

        async def owner() -> None:
            with _force():
                holder.append(
                    asyncio.create_task(asyncio.to_thread(provider.lookup, "title"))
                )
                await asyncio.to_thread(started.wait, _GATE_TIMEOUT_SECONDS)
                await asyncio.Event().wait()

        owner_task = asyncio.create_task(owner())
        try:
            assert await asyncio.to_thread(started.wait, _GATE_TIMEOUT_SECONDS)
            owner_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await owner_task
            release.set()
            assert holder
            assert await holder[0] == "from-thread"
            assert provider.calls == 2
            assert provider.lookup("title") == "from-thread"
            assert provider.calls == 3
        finally:
            release.set()
            if not owner_task.done():
                owner_task.cancel()

    run_async(main())


def test_closed_scope_nested_call_keeps_later_refresh() -> None:
    async def main() -> None:
        outer_started = threading.Event()
        release_outer = threading.Event()

        class _Provider:
            inner_calls = 0

            @cached("refresh.closed.inner")
            def inner(self, _key: str) -> str:
                type(self).inner_calls += 1
                return f"inner-{type(self).inner_calls}"

            @cached("refresh.closed.outer")
            def outer(self, key: str) -> str:
                outer_started.set()
                if not release_outer.wait(timeout=_GATE_TIMEOUT_SECONDS):
                    msg = "test gate was not released"
                    raise AssertionError(msg)
                return self.inner(key)

        provider = _Provider()
        holder: list[asyncio.Task[str]] = []
        try:
            with _force():
                holder.append(
                    asyncio.create_task(asyncio.to_thread(provider.outer, "title"))
                )
                assert await asyncio.to_thread(
                    outer_started.wait, _GATE_TIMEOUT_SECONDS
                )
            with _force():
                assert provider.inner("title") == "inner-1"
            release_outer.set()
            assert await holder[0] == "inner-2"
            assert provider.inner("title") == "inner-1"
            assert provider.inner_calls == 2
        finally:
            release_outer.set()

    run_async(main())


def test_nested_cached_calls_bypass_during_refresh() -> None:
    class _Provider:
        inner_calls = 0

        @cached("refresh.nested.inner")
        def inner(self, _key: str) -> str:
            type(self).inner_calls += 1
            return f"inner-{type(self).inner_calls}"

        @cached("refresh.nested.outer")
        def outer(self, key: str) -> str:
            return self.inner(key)

    provider = _Provider()
    assert provider.outer("title") == "inner-1"
    with _force():
        assert provider.outer("title") == "inner-2"
    assert provider.outer("title") == "inner-2"
    assert provider.inner_calls == 2


def test_context_resets_after_error_and_cancellation() -> None:
    scope = getattr(cache_mod, "_refresh_scope", None)
    if scope is None:
        pytest.fail("refresh scope is not available")

    def _raise_inside_refresh() -> None:
        with _force():
            msg = "refresh failed"
            raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="refresh failed"):
        _raise_inside_refresh()
    assert scope.get() is None

    async def main() -> None:
        started = asyncio.Event()

        async def body() -> None:
            with _force():
                started.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(body())
        await asyncio.wait_for(started.wait(), timeout=_GATE_TIMEOUT_SECONDS)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert scope.get() is None

    run_async(main())


def test_entry_tokens_drain_after_distinct_keys() -> None:
    class _Provider:
        @cached("refresh.bounds")
        def lookup(self, _key: str) -> str:
            return _key

    provider = _Provider()
    for index in range(30):
        assert provider.lookup(str(index)) == str(index)
    _assert_tokens_drained()

    entered = threading.Event()
    release = threading.Event()

    class _Blocked:
        @cached("refresh.bounds.inflight")
        def lookup(self, _key: str) -> str:
            entered.set()
            if not release.wait(timeout=_GATE_TIMEOUT_SECONDS):
                msg = "test gate was not released"
                raise AssertionError(msg)
            return "value"

    blocked = _Blocked()
    thread = None
    try:
        thread = threading.Thread(target=blocked.lookup, args=("title",))
        thread.start()
        assert entered.wait(timeout=_GATE_TIMEOUT_SECONDS)
        states = getattr(cache_mod, "_entry_states", None)
        if not isinstance(states, dict):
            pytest.fail("entry token bookkeeping is missing")
        assert len(states.get("refresh.bounds.inflight", {})) == 1
        release.set()
        _join(thread)
        _assert_tokens_drained()
    finally:
        release.set()
        _join(thread)


def _search_result(
    name: str, year: int, external_id: str
) -> MetaDataProviderSearchResult:
    return MetaDataProviderSearchResult(
        poster_path=None,
        overview=None,
        name=name,
        external_id=external_id,
        year=year,
        metadata_provider="tmdb",
        added=False,
    )


@pytest.mark.parametrize("kind", ["show", "movie"])
def test_library_refresh_bypasses_cached_provider(
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    monkeypatch.setattr(
        "miramedia.metadata.utils.poster_exists", lambda *_args, **_kwargs: True
    )
    if kind == "show":
        media = make_show(name="Refresh Show", year=2020).model_copy(
            update={"metadata_provider": "tmdb", "external_id": "ext-show"}
        )
        repo = FakeShowRepository()
        repo.add_show(media)
        repo.update_show_attributes = AsyncMock()
        service, _repo, _torrent = build_show_service(show_repo=repo)
        cache_name = "dispatch.show.direct"
    else:
        media = make_movie(name="Refresh Movie", year=2020).model_copy(
            update={"metadata_provider": "tmdb", "external_id": "ext-movie"}
        )
        repo = FakeMovieRepository()
        repo.add_movie(media)
        repo.update_movie_attributes = AsyncMock()
        service, _repo, _torrent = build_movie_service(movie_repo=repo)
        cache_name = "dispatch.movie.direct"

    class _Provider:
        name = "tmdb"
        storage_path = Path("posters")
        calls = 0

        def download_show_poster_image(self, _show: object) -> None:
            return None

        def download_movie_poster_image(self, _movie: object) -> None:
            return None

    if kind == "show":

        @cached(cache_name)
        def get_show_metadata(self, show_id: str, language: str | None = None):
            del show_id, language
            type(self).calls += 1
            return media.model_copy(update={"overview": f"ov-{type(self).calls}"})

        _Provider.get_show_metadata = get_show_metadata
    else:

        @cached(cache_name)
        def get_movie_metadata(self, movie_id: str, language: str | None = None):
            del movie_id, language
            type(self).calls += 1
            return media.model_copy(update={"overview": f"ov-{type(self).calls}"})

        _Provider.get_movie_metadata = get_movie_metadata

    provider = _Provider()
    monkeypatch.setattr(
        "miramedia.media_service._metadata_provider_for",
        lambda _name: provider,
    )
    if kind == "show":
        seeded = provider.get_show_metadata(
            show_id=media.external_id,
            language=media.original_language,
        )
    else:
        seeded = provider.get_movie_metadata(
            movie_id=media.external_id,
            language=media.original_language,
        )
    assert seeded.overview == "ov-1"
    run_async(service.refresh_metadata_with_fallback(media))
    assert provider.calls == 2
    if kind == "show":
        again = provider.get_show_metadata(
            show_id=media.external_id,
            language=media.original_language,
        )
    else:
        again = provider.get_movie_metadata(
            movie_id=media.external_id,
            language=media.original_language,
        )
    assert again.overview == "ov-2"
    assert provider.calls == 2


def test_show_imdb_fallback_refresh_bypasses_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = make_show(name="Imdb Show", year=2019).model_copy(
        update={"metadata_provider": "missing", "imdb_id": "tt0001234"}
    )
    repo = FakeShowRepository()
    repo.add_show(media)
    service, _repo, _torrent = build_show_service(show_repo=repo)
    captured: list[object] = []

    class _Provider:
        name = "tmdb"
        calls = 0

        @cached("dispatch.show.imdb")
        def get_show_metadata_by_imdb(self, imdb_id: str):
            del imdb_id
            type(self).calls += 1
            return media.model_copy(update={"overview": f"imdb-{type(self).calls}"})

    provider = _Provider()

    async def record(_media, _provider, fresh_data=None):
        captured.append(fresh_data)
        return fresh_data

    monkeypatch.setattr(
        "miramedia.media_service._metadata_provider_for",
        lambda _name: (_ for _ in ()).throw(RuntimeError("disabled")),
    )
    monkeypatch.setattr(
        "miramedia.metadata.dependencies.get_all_enabled_providers",
        lambda: [provider],
    )
    monkeypatch.setattr(service, "_refresh_update_metadata", record)
    seeded = provider.get_show_metadata_by_imdb(media.imdb_id)
    assert seeded.overview == "imdb-1"
    run_async(service.refresh_metadata_with_fallback(media))
    assert provider.calls == 2
    assert captured[0].overview == "imdb-2"
    again = provider.get_show_metadata_by_imdb(media.imdb_id)
    assert again.overview == "imdb-2"
    assert provider.calls == 2


def test_movie_search_fallback_refresh_bypasses_nested_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = make_movie(name="Search Movie", year=2018).model_copy(
        update={"metadata_provider": "missing", "imdb_id": None}
    )
    repo = FakeMovieRepository()
    repo.add_movie(media)
    service, _repo, _torrent = build_movie_service(movie_repo=repo)
    captured: list[object] = []

    class _Provider:
        name = "tmdb"
        search_calls = 0
        fetch_calls = 0

        @cached("dispatch.movie.search")
        def search_movie(self, query: str | None = None, skip: int = 0):
            del query, skip
            type(self).search_calls += 1
            return [_search_result(media.name, media.year, "ext-search")]

        @cached("dispatch.movie.fetch")
        def get_movie_metadata(self, movie_id: str, language: str | None = None):
            del movie_id, language
            type(self).fetch_calls += 1
            return media.model_copy(
                update={"overview": f"search-{type(self).fetch_calls}"}
            )

    provider = _Provider()

    async def record(_media, _provider, fresh_data=None):
        captured.append(fresh_data)
        return fresh_data

    monkeypatch.setattr(
        "miramedia.media_service._metadata_provider_for",
        lambda _name: (_ for _ in ()).throw(RuntimeError("disabled")),
    )
    monkeypatch.setattr(
        "miramedia.metadata.dependencies.get_all_enabled_providers",
        lambda: [provider],
    )
    monkeypatch.setattr(service, "_refresh_update_metadata", record)
    assert provider.search_movie(media.name)[0].external_id == "ext-search"
    assert provider.get_movie_metadata("ext-search").overview == "search-1"
    run_async(service.refresh_metadata_with_fallback(media))
    assert provider.search_calls == 2
    assert provider.fetch_calls == 2
    assert captured[0].overview == "search-2"
    assert provider.search_movie(media.name)[0].external_id == "ext-search"
    assert provider.get_movie_metadata("ext-search").overview == "search-2"
    assert provider.search_calls == 2
    assert provider.fetch_calls == 2
