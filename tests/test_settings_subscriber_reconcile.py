"""Subscriber reconciliation and missed-notification recovery tests."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import threading
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from miramedia.auth.runtime import (
    AuthRuntimeGeneration,
    auth_runtime_store,
    initialize_auth_runtime,
)
from miramedia.config import MiraMediaConfig
from miramedia.events.bus import Event
from miramedia.settings.reload import (
    RECONCILE_INTERVAL_SECONDS,
    get_local_committed_revision,
    reconcile_settings_revision_from_db,
    reset_settings_reload_state_for_tests,
    reset_settings_subscriber_for_tests,
    set_local_committed_revision,
)
from miramedia.settings.service import apply_live_config_from_overrides
from tests.oauth_test_helpers import ENDPOINT_A, ENDPOINT_B, build_openid_client_mock


@pytest.fixture(autouse=True)
def _reset() -> None:
    reset_settings_reload_state_for_tests()
    reset_settings_subscriber_for_tests()
    apply_live_config_from_overrides({})
    yield
    reset_settings_reload_state_for_tests()
    reset_settings_subscriber_for_tests()
    apply_live_config_from_overrides({})


def test_reconcile_loads_newer_db_revision() -> None:
    async def _fetch() -> tuple[dict, int]:
        return {"misc": {"development": True}}, 3

    async def _run() -> None:
        set_local_committed_revision(1)
        await reconcile_settings_revision_from_db(_fetch)
        assert MiraMediaConfig().misc.development is True
        assert get_local_committed_revision() == 3

    asyncio.run(_run())


def test_reconcile_ignores_stale_db_revision() -> None:
    async def _fetch() -> tuple[dict, int]:
        return {"misc": {"development": True}}, 1

    async def _run() -> None:
        set_local_committed_revision(2)
        await reconcile_settings_revision_from_db(_fetch)
        assert MiraMediaConfig().misc.development is False
        assert get_local_committed_revision() == 2

    asyncio.run(_run())


def test_subscriber_loop_reconciles_on_queue_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.settings import reload as reload_mod

    reconcile = AsyncMock()
    monkeypatch.setattr(reload_mod, "reconcile_settings_revision_from_db", reconcile)
    monkeypatch.setattr(reload_mod, "RECONCILE_INTERVAL_SECONDS", 0.01)

    queue: asyncio.Queue[Event] = asyncio.Queue()

    async def _run() -> None:
        reload_mod._subscriber_queue = queue
        task = asyncio.create_task(reload_mod._subscriber_loop())
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert reconcile.await_count >= 1

    asyncio.run(_run())


def test_reconcile_interval_is_bounded() -> None:
    assert RECONCILE_INTERVAL_SECONDS <= 60


def test_subscriber_reconciles_despite_unrelated_event_flood(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.settings import reload as reload_mod

    reconcile = AsyncMock()
    monkeypatch.setattr(reload_mod, "reconcile_settings_revision_from_db", reconcile)
    monkeypatch.setattr(reload_mod, "RECONCILE_INTERVAL_SECONDS", 0.05)

    queue: asyncio.Queue[Event] = asyncio.Queue()

    async def _run() -> None:
        reload_mod._subscriber_queue = queue
        task = asyncio.create_task(reload_mod._subscriber_loop())
        for _ in range(20):
            await queue.put(Event(type="unrelated.noise", data={}))
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.08)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert reconcile.await_count >= 1

    asyncio.run(_run())


def test_subscriber_restart_cleans_dead_subscription(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.settings import reload as reload_mod

    monkeypatch.setattr(reload_mod, "_subscriber_loop", AsyncMock())

    async def _run() -> None:
        first = await reload_mod.start_settings_revision_subscriber()
        first_sub_id = reload_mod._subscriber_sub_id
        assert first_sub_id is not None
        first.cancel()
        try:
            await first
        except asyncio.CancelledError:
            pass

        second = await reload_mod.start_settings_revision_subscriber()
        assert second is not first
        assert reload_mod._subscriber_sub_id is not None
        assert reload_mod._subscriber_sub_id != first_sub_id
        await reload_mod.stop_settings_revision_subscriber()
        assert reload_mod._subscriber_sub_id is None

    asyncio.run(_run())


# --- Stored provider that does not load ----------------------------------------


@pytest.fixture
def unreachable(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Discovery URLs that do not load. A test can add and remove entries."""
    endpoints: set[str] = set()

    def _factory(**kwargs: Any) -> MagicMock:
        endpoint = kwargs["openid_configuration_endpoint"]
        if endpoint in endpoints:
            msg = "discovery failed"
            raise RuntimeError(msg)
        return build_openid_client_mock(endpoint=endpoint)

    monkeypatch.setattr("miramedia.auth.runtime.OpenID", _factory)
    return endpoints


def _stored(endpoint: str, *, development: bool = False) -> dict[str, Any]:
    return {
        "auth": {
            "openid_connect": {
                "enabled": True,
                "client_id": "client-a",
                "client_secret": "secret",
                "configuration_endpoint": endpoint,
            }
        },
        "misc": {"development": development, "frontend_url": "https://new.example/"},
    }


def _start_with(overrides: dict[str, Any]) -> AuthRuntimeGeneration:
    apply_live_config_from_overrides(overrides)
    return asyncio.run(initialize_auth_runtime())


def _state(generation: AuthRuntimeGeneration) -> tuple[object, ...]:
    return (
        generation.oidc_enabled,
        generation.client,
        generation.configuration_endpoint,
        generation.cookie_secure,
        generation.frontend_url,
        generation.session_lifetime,
    )


class _Ticks:
    """Runs the real subscriber loop with short ticks against a stored revision."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from miramedia.settings import reload as reload_mod

        self.module = reload_mod
        self.stored: tuple[dict, int] = ({}, 0)
        self.fetched = asyncio.Queue[None]()

        async def _fetch() -> tuple[dict, int]:
            self.fetched.put_nowait(None)
            return copy.deepcopy(self.stored[0]), self.stored[1]

        monkeypatch.setattr(reload_mod, "_fetch_db_revision", _fetch)
        monkeypatch.setattr(reload_mod, "RECONCILE_INTERVAL_SECONDS", 0.001)

    def run(
        self,
        *phases: Callable[[], None],
        until: Callable[[], bool] = lambda: True,
    ) -> None:
        """Run a few ticks, then each phase and more ticks, then ``until`` is true."""

        async def _run() -> None:
            self.fetched = asyncio.Queue()
            self.module._subscriber_queue = asyncio.Queue()
            task = asyncio.create_task(self.module._subscriber_loop())
            await self._wait()
            for phase in phases:
                phase()
                await self._wait()
            async with asyncio.timeout(10):
                while not until():
                    await self.fetched.get()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

        asyncio.run(_run())

    async def _wait(self) -> None:
        async with asyncio.timeout(10):
            for _ in range(self.fetched.qsize() + 5):
                await self.fetched.get()


@pytest.fixture
def ticks(monkeypatch: pytest.MonkeyPatch) -> _Ticks:
    return _Ticks(monkeypatch)


def _problems(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno == level and record.name.startswith("miramedia.")
    ]


def test_tick_applies_stored_settings_when_their_provider_does_not_load(
    ticks: _Ticks, unreachable: set[str], caplog: pytest.LogCaptureFixture
) -> None:
    unreachable.add(ENDPOINT_B)
    after_start = _state(_start_with(_stored(ENDPOINT_B, development=True)))
    caplog.clear()

    assert _start_with(_stored(ENDPOINT_A)).oidc_enabled is True
    ticks.stored = (_stored(ENDPOINT_B, development=True), 2)
    ticks.run()

    assert MiraMediaConfig().misc.development is True
    assert get_local_committed_revision() == 2
    assert _state(auth_runtime_store.get_active()) == after_start
    assert auth_runtime_store.get_active().oidc_enabled is False
    assert len(_problems(caplog, logging.ERROR)) == 1
    assert len(_problems(caplog, logging.WARNING)) <= 1

    # A second stored state gets its own line.
    ticks.stored = (_stored(ENDPOINT_B), 3)
    ticks.run()
    assert MiraMediaConfig().misc.development is False
    assert len(_problems(caplog, logging.ERROR)) == 2


def test_tick_loads_a_provider_that_is_available_again(
    ticks: _Ticks, unreachable: set[str]
) -> None:
    unreachable.add(ENDPOINT_B)
    ticks.stored = (_stored(ENDPOINT_B), 2)
    ticks.run(
        unreachable.clear,
        until=lambda: auth_runtime_store.get_active().oidc_enabled,
    )
    active = auth_runtime_store.get_active()
    assert active.configuration_endpoint == ENDPOINT_B
    assert active.frontend_url == "https://new.example/"


def test_tick_loads_a_provider_that_an_administrator_corrected(
    ticks: _Ticks, unreachable: set[str]
) -> None:
    unreachable.add(ENDPOINT_B)
    ticks.stored = (_stored(ENDPOINT_B), 2)

    def _correct() -> None:
        ticks.stored = (_stored(ENDPOINT_A), 3)

    ticks.run(_correct)
    assert auth_runtime_store.get_active().configuration_endpoint == ENDPOINT_A


def test_tick_keeps_an_equal_provider_that_is_down_for_a_moment(
    ticks: _Ticks, unreachable: set[str], caplog: pytest.LogCaptureFixture
) -> None:
    working = _start_with(_stored(ENDPOINT_A))
    unreachable.add(ENDPOINT_A)
    ticks.stored = (_stored(ENDPOINT_A, development=True), 2)
    ticks.run()
    assert MiraMediaConfig().misc.development is True
    assert auth_runtime_store.get_active().client is working.client
    assert _problems(caplog, logging.ERROR) == []


class _SlowProvider:
    """A provider that loads only after ``release``."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def build(self, **kwargs: Any) -> MagicMock:
        self.entered.set()
        assert self.release.wait(timeout=10)
        return build_openid_client_mock(
            endpoint=kwargs["openid_configuration_endpoint"]
        )


@pytest.fixture
def slow_retry(
    monkeypatch: pytest.MonkeyPatch, unreachable: set[str]
) -> Iterator[_SlowProvider]:
    """The provider was down at the start; the next attempt is slow."""
    unreachable.add(ENDPOINT_B)
    assert _start_with(_stored(ENDPOINT_B)).oidc_enabled is False
    set_local_committed_revision(2)
    slow = _SlowProvider()
    monkeypatch.setattr("miramedia.auth.runtime.OpenID", slow.build)
    yield slow
    slow.release.set()


def _provider_turned_off() -> dict[str, Any]:
    overrides = _stored(ENDPOINT_B, development=True)
    overrides["auth"]["openid_connect"]["enabled"] = False
    return overrides


def test_slow_retry_does_not_delay_other_stored_settings(
    ticks: _Ticks, slow_retry: _SlowProvider
) -> None:
    ticks.stored = (_stored(ENDPOINT_B), 2)

    def _save() -> None:
        assert slow_retry.entered.is_set()
        ticks.stored = (_provider_turned_off(), 3)

    # The provider answers nothing until the test ends.
    ticks.run(_save, until=lambda: get_local_committed_revision() == 3)
    assert MiraMediaConfig().misc.development is True


def test_retry_in_progress_does_not_turn_a_removed_provider_on_again(
    slow_retry: _SlowProvider,
) -> None:
    from miramedia.settings.reload import (
        _retry_unloaded_provider,
        reload_committed_settings,
    )

    async def _run() -> None:
        retry = asyncio.create_task(_retry_unloaded_provider())
        assert await asyncio.to_thread(slow_retry.entered.wait, 10)
        await reload_committed_settings(_provider_turned_off(), revision=3)
        slow_retry.release.set()
        await retry

    asyncio.run(_run())
    assert auth_runtime_store.get_active().oidc_enabled is False
