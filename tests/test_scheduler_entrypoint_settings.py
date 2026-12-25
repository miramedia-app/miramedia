"""Dedicated scheduler loads DB settings and reconciles revisions."""

from __future__ import annotations

import asyncio
import sys
import types
from collections.abc import Callable
from contextlib import asynccontextmanager, contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from miramedia.config import MiraMediaConfig
from miramedia.encode.service import policy_snapshot
from miramedia.events.bus import EventBus
from miramedia.notifications import delivery_health, provider_snapshot
from miramedia.scheduler_leadership import SchedulerLeadership
from miramedia.settings.reload import (
    get_local_committed_revision,
    publish_settings_revision_changed,
    reset_settings_reload_state_for_tests,
    reset_settings_subscriber_for_tests,
)
from miramedia.settings.service import apply_live_config_from_overrides


@contextmanager
def _mock_db_session(
    *,
    overrides: dict,
    revision: int,
    repo_state: dict[str, object] | None = None,
):
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    session.commit = AsyncMock()

    repo = MagicMock()

    async def _get_overrides() -> tuple[dict, int]:
        if repo_state is not None:
            return repo_state["overrides"], repo_state["revision"]
        return overrides, revision

    repo.get_overrides_with_revision = AsyncMock(side_effect=_get_overrides)

    with (
        patch("miramedia.database.SessionLocalBackground", return_value=session),
        patch(
            "miramedia.settings.repository.SettingsRepository",
            return_value=repo,
        ),
    ):
        yield session, repo


@asynccontextmanager
async def _scheduler_entrypoint_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    overrides: dict,
    revision: int,
    repo_state: dict[str, object] | None = None,
    bridge_disabled: bool = False,
    bridge_startup_raises: Exception | None = None,
    bootstrap_raises: Exception | None = None,
    runtime_raises: Exception | None = None,
):
    """Patch scheduler entrypoint dependencies for isolated settings tests."""
    reset_settings_reload_state_for_tests()
    reset_settings_subscriber_for_tests()
    apply_live_config_from_overrides({})

    main_stub = types.ModuleType("miramedia.main")
    main_stub.app = object()
    monkeypatch.setitem(sys.modules, "miramedia.main", main_stub)

    runtime_starts = 0

    async def fake_runtime(stop: asyncio.Event) -> None:
        nonlocal runtime_starts
        runtime_starts += 1
        if runtime_raises is not None:
            raise runtime_raises
        await stop.wait()

    encode_started = asyncio.Event()
    encode_config_at_start: dict[str, object] = {}

    async def fake_encode(stop: asyncio.Event) -> None:
        encode_config_at_start["enabled"] = MiraMediaConfig().encode.enabled
        encode_started.set()
        await stop.wait()

    async def fake_encode_preview(stop: asyncio.Event) -> None:
        await stop.wait()

    bus = EventBus()
    bridge_starts = 0

    async def _start_bridge(_dsn: str) -> None:
        nonlocal bridge_starts
        if bridge_startup_raises is not None:
            raise bridge_startup_raises
        bridge_starts += 1
        bus._bridge_task = asyncio.create_task(asyncio.Event().wait())

    if bootstrap_raises is not None:
        auth_init = AsyncMock(side_effect=bootstrap_raises)
    else:
        from miramedia.auth.runtime import initialize_auth_runtime

        auth_init = initialize_auth_runtime

    env = {
        "MIRAMEDIA_EVENT_BRIDGE_DISABLED": "true" if bridge_disabled else "false",
    }

    with (
        patch.dict("os.environ", env, clear=False),
        patch("miramedia.database.init_engine"),
        patch("miramedia.logging.attach_db_handler"),
        patch("miramedia.events.bus.get_event_bus", return_value=bus),
        patch.object(bus, "start_postgres_bridge", _start_bridge),
        patch("miramedia.database.render_db_url", return_value="postgresql://fake"),
        patch(
            "miramedia.scheduler_leadership.acquire_scheduler_leadership",
            AsyncMock(
                return_value=SchedulerLeadership(
                    connection=None, is_leader=True, backend_pid=1
                )
            ),
        ),
        patch("miramedia.startup.run_task_runtime", fake_runtime),
        patch("miramedia.encode.worker.run_encode_worker_loop", fake_encode),
        patch(
            "miramedia.encode.preview_worker.run_encode_preview_loop",
            fake_encode_preview,
        ),
        patch("miramedia.config.MiraMediaConfig", MiraMediaConfig),
        patch("miramedia.auth.runtime.initialize_auth_runtime", auth_init),
        patch(
            "miramedia.startup.start_scheduler_leadership_monitor",
            lambda *_a, **_k: None,
        ),
        _mock_db_session(
            overrides=overrides,
            revision=revision,
            repo_state=repo_state,
        ),
    ):
        yield {
            "runtime_starts": lambda: runtime_starts,
            "bridge_starts": lambda: bridge_starts,
            "encode_started": encode_started,
            "encode_config_at_start": encode_config_at_start,
            "bus": bus,
            "auth_init": auth_init,
        }


@pytest.fixture(autouse=True)
def _reset_live_config() -> None:
    reset_settings_reload_state_for_tests()
    reset_settings_subscriber_for_tests()
    apply_live_config_from_overrides({})
    yield
    reset_settings_reload_state_for_tests()
    reset_settings_subscriber_for_tests()
    apply_live_config_from_overrides({})


def test_scheduler_applies_encode_disable_before_encode_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    async def run() -> None:
        async with _scheduler_entrypoint_env(
            monkeypatch,
            overrides={"encode": {"native": {"enabled": True}}},
            revision=2,
        ) as ctx:
            task = asyncio.create_task(entrypoint._run())
            await ctx["encode_started"].wait()
            assert ctx["encode_config_at_start"]["enabled"] is True
            assert get_local_committed_revision() == 2
            assert delivery_health._mailbox is not None
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert delivery_health._mailbox is None

    asyncio.run(run())


def test_scheduler_initial_health_publication_failure_reaches_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    def failing_publish(_revision: int) -> None:
        msg = "initial publication failed"
        raise RuntimeError(msg)

    async def run() -> None:
        async with _scheduler_entrypoint_env(
            monkeypatch,
            overrides={},
            revision=0,
        ) as ctx:
            monkeypatch.setattr(
                provider_snapshot, "publish_provider_build_snapshot", failing_publish
            )
            with pytest.raises(RuntimeError, match="initial publication failed"):
                await entrypoint._run()
            assert ctx["bridge_starts"]() == 0
            assert delivery_health._mailbox is None

    asyncio.run(run())


def test_scheduler_bootstrap_failure_skips_task_runtime_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    async def run() -> None:
        async with _scheduler_entrypoint_env(
            monkeypatch,
            overrides={},
            revision=0,
            bootstrap_raises=RuntimeError("settings bootstrap failed"),
        ) as ctx:
            code = await entrypoint._run()
            assert code == 1
            assert ctx["runtime_starts"]() == 0

    asyncio.run(run())


def test_shutdown_scheduler_settings_runtime_stops_subscriber_before_bridge() -> None:
    import miramedia.startup as startup_mod

    order: list[str] = []

    async def track_subscriber_stop() -> None:
        order.append("subscriber")

    async def track_bridge_stop() -> None:
        order.append("bridge")

    async def run() -> None:
        bus = EventBus()
        with (
            patch(
                "miramedia.settings.reload.stop_settings_revision_subscriber",
                track_subscriber_stop,
            ),
            patch("miramedia.events.bus.get_event_bus", return_value=bus),
            patch.object(bus, "stop_postgres_bridge", track_bridge_stop),
        ):
            await startup_mod.shutdown_scheduler_settings_runtime(
                event_bridge_started=True,
            )
        assert order == ["subscriber", "bridge"]

    asyncio.run(run())


async def _wait_for_subscriber_running() -> None:
    import miramedia.settings.reload as settings_reload

    for _ in range(200):
        task = settings_reload._subscriber_task
        if task is not None and not task.done():
            return
        await asyncio.sleep(0.01)
    msg = "settings revision subscriber never started"
    raise AssertionError(msg)


async def _wait_until(
    predicate: Callable[[], bool],
    *,
    timeout_s: float = 2.0,
    interval_s: float = 0.02,
) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval_s)
    msg = "condition not met before timeout"
    raise AssertionError(msg)


def test_scheduler_converges_on_revision_event_via_bus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    repo_state: dict[str, object] = {
        "revision": 1,
        "overrides": {"misc": {"development": False}},
    }

    async def run() -> None:
        async with _scheduler_entrypoint_env(
            monkeypatch,
            overrides={"misc": {"development": False}},
            revision=1,
            repo_state=repo_state,
        ):
            task = asyncio.create_task(entrypoint._run())
            await _wait_for_subscriber_running()
            assert MiraMediaConfig().misc.development is False
            assert get_local_committed_revision() == 1

            repo_state["revision"] = 3
            repo_state["overrides"] = {"misc": {"development": True}}
            publish_settings_revision_changed(3)

            await _wait_until(
                lambda: (
                    MiraMediaConfig().misc.development is True
                    and get_local_committed_revision() == 3
                )
            )
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    asyncio.run(run())


def test_scheduler_reconciles_missed_revision_without_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint
    import miramedia.settings.reload as settings_reload

    repo_state: dict[str, object] = {
        "revision": 1,
        "overrides": {"misc": {"development": False}},
    }

    async def run() -> None:
        monkeypatch.setattr(settings_reload, "RECONCILE_INTERVAL_SECONDS", 0.02)
        async with _scheduler_entrypoint_env(
            monkeypatch,
            overrides={"misc": {"development": False}},
            revision=1,
            repo_state=repo_state,
        ):
            task = asyncio.create_task(entrypoint._run())
            await _wait_for_subscriber_running()
            repo_state["revision"] = 4
            repo_state["overrides"] = {"misc": {"development": True}}

            await _wait_until(
                lambda: (
                    MiraMediaConfig().misc.development is True
                    and get_local_committed_revision() == 4
                ),
                timeout_s=3.0,
            )
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    asyncio.run(run())


def test_scheduler_bridge_start_failure_still_runs_settings_and_encode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    bridge_stops = 0

    async def run() -> None:
        async with _scheduler_entrypoint_env(
            monkeypatch,
            overrides={"encode": {"native": {"enabled": True}}},
            revision=1,
            bridge_startup_raises=RuntimeError("bridge unavailable"),
        ) as ctx:
            bus = ctx["bus"]

            async def counting_stop() -> None:
                nonlocal bridge_stops
                bridge_stops += 1

            with patch.object(bus, "stop_postgres_bridge", counting_stop):
                task = asyncio.create_task(entrypoint._run())
                await ctx["encode_started"].wait()
                assert ctx["bridge_starts"]() == 0
                assert get_local_committed_revision() == 1
                assert ctx["encode_config_at_start"]["enabled"] is True
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            assert bridge_stops == 0

    asyncio.run(run())


def test_scheduler_bridge_disabled_still_loads_initial_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint

    async def run() -> None:
        async with _scheduler_entrypoint_env(
            monkeypatch,
            overrides={"encode": {"native": {"enabled": True}}},
            revision=1,
            bridge_disabled=True,
        ) as ctx:
            task = asyncio.create_task(entrypoint._run())
            await ctx["encode_started"].wait()
            assert ctx["bridge_starts"]() == 0
            assert ctx["encode_config_at_start"]["enabled"] is True
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run())


def test_policy_snapshot_frozen_when_live_encode_config_changes() -> None:
    apply_live_config_from_overrides({"encode": {"native": {"enabled": True}}})
    frozen = policy_snapshot(MiraMediaConfig().encode)
    apply_live_config_from_overrides({"encode": {"native": {"enabled": False}}})
    assert MiraMediaConfig().encode.enabled is False
    assert frozen["crf"] == MiraMediaConfig().encode.native.crf
    assert "preset" in frozen


def test_scheduler_failure_after_subscriber_still_stops_subscriber(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import miramedia.scheduler_entrypoint as entrypoint
    import miramedia.settings.reload as settings_reload

    stop_calls = 0
    original_stop = settings_reload.stop_settings_revision_subscriber

    async def counting_stop() -> None:
        nonlocal stop_calls
        stop_calls += 1
        await original_stop()

    async def run() -> None:
        async with _scheduler_entrypoint_env(
            monkeypatch,
            overrides={},
            revision=1,
            runtime_raises=RuntimeError("task runtime failed"),
        ):
            with patch.object(
                settings_reload,
                "stop_settings_revision_subscriber",
                counting_stop,
            ):
                code = await entrypoint._run()
                assert code == 1
            assert stop_calls >= 1
            assert settings_reload._subscriber_task is None

    asyncio.run(run())


def test_start_settings_subscriber_idempotent_in_scheduler_boot() -> None:
    import miramedia.settings.reload as settings_reload
    import miramedia.startup as startup_mod

    async def run() -> None:
        session = MagicMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=False)
        repo = MagicMock()
        repo.get_overrides_with_revision = AsyncMock(return_value=({}, 0))
        with (
            patch("miramedia.database.SessionLocalBackground", return_value=session),
            patch(
                "miramedia.settings.repository.SettingsRepository", return_value=repo
            ),
            patch(
                "miramedia.auth.runtime.initialize_auth_runtime",
                new_callable=AsyncMock,
            ),
        ):
            first = await startup_mod.start_committed_settings_runtime()
            second = await startup_mod.start_committed_settings_runtime()
        assert first is second
        assert settings_reload._subscriber_task is not None
        await settings_reload.stop_settings_revision_subscriber()

    asyncio.run(run())
