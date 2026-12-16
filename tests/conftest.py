"""Shared pytest fixtures for backend tests."""

from __future__ import annotations

from collections.abc import Callable, Generator

import pytest

from tests.oauth_test_helpers import install_openid_client_factory


@pytest.fixture(autouse=True)
def _mock_oidc_openid_client_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    install_openid_client_factory(monkeypatch)


@pytest.fixture(autouse=True)
def _reset_settings_mutation_isolation() -> Generator[None]:
    from miramedia.auth.runtime import reset_auth_runtime_for_tests
    from miramedia.settings.mutation import reset_settings_mutation_state_for_tests
    from miramedia.settings.service import apply_live_config_from_overrides

    reset_auth_runtime_for_tests()
    reset_settings_mutation_state_for_tests()
    apply_live_config_from_overrides({})
    yield
    reset_auth_runtime_for_tests()
    reset_settings_mutation_state_for_tests()


@pytest.fixture(autouse=True)
def _isolate_notification_delivery_health() -> Generator[None]:
    from miramedia.notifications.delivery_health import (
        swap_delivery_health_mailbox_for_tests,
    )
    from miramedia.notifications.provider_snapshot import (
        swap_provider_snapshot_for_tests,
    )

    prior_snapshot = swap_provider_snapshot_for_tests(None)
    prior_mailbox = swap_delivery_health_mailbox_for_tests(None)
    yield
    swap_provider_snapshot_for_tests(prior_snapshot)
    leftover = swap_delivery_health_mailbox_for_tests(prior_mailbox)
    if leftover is not None and leftover.has_live_drain():
        pytest.fail("test left a live notification delivery health drain")


@pytest.fixture(autouse=True)
def task_queue_calls(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[str, tuple, dict]]:
    """Keep unit tests off Postgres: record enqueued tasks instead of storing them.

    Tests marked ``postgresql`` or ``integration`` use the real task runtime.
    """
    calls: list[tuple[str, tuple, dict]] = []
    if request.node.get_closest_marker("postgresql") or request.node.get_closest_marker(
        "integration"
    ):
        return calls
    import miramedia.task_runtime as task_runtime

    async def _record(name: str, _lane: str, *args: object, **kwargs: object) -> str:
        calls.append((name, args, kwargs))
        return f"test-job-{len(calls)}"

    monkeypatch.setattr(task_runtime, "ensure_task_schema", lambda: None)
    monkeypatch.setattr(task_runtime, "enqueue_task", _record)
    return calls


@pytest.fixture
def override_dependency() -> Generator[Callable[[Callable, object], None]]:
    """Override FastAPI dependencies with guaranteed restore.

    Usage:
        override_dependency(get_session, _stub_session)
        override_dependency(current_active_user, _active_user)
    Overrides accumulate for the test's duration; the prior mapping is
    restored afterwards even on failure.
    """
    from miramedia.main import app

    prior = dict(app.dependency_overrides)

    def _override(dependency: Callable, replacement: object) -> None:
        app.dependency_overrides[dependency] = replacement

    try:
        yield _override
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)
