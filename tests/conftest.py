"""Shared pytest fixtures for backend tests."""

from __future__ import annotations

import _socket
import logging
import re
import socket
import sys
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.oauth_test_helpers import install_openid_client_factory


@pytest.fixture(autouse=True)
def _mock_oidc_openid_client_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    install_openid_client_factory(monkeypatch)


@pytest.fixture(autouse=True)
def _no_name_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests need no DNS server. A lookup of a ``.local`` name takes seconds."""
    real = _socket.getaddrinfo

    def _local_only(host: object, *args: Any, **kwargs: Any) -> list:
        name = host.decode() if isinstance(host, bytes) else str(host or "")
        if name in ("", "localhost") or re.fullmatch(
            r"[\d.]+|[0-9a-fA-F:.%\w]*:.*", name
        ):
            return real(host, *args, **kwargs)
        raise socket.gaierror(socket.EAI_NONAME, "no name lookups in unit tests")

    monkeypatch.setattr(_socket, "getaddrinfo", _local_only)


@pytest.fixture
def free_request_locks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Grant the PostgreSQL locks of the request jobs without a database."""

    @asynccontextmanager
    async def _granted(_key: int, *, wait: bool = False) -> AsyncGenerator[bool]:  # noqa: ARG001
        yield True

    for module in (
        "scheduler_tasks.media",
        "requests.sync",
        "requests.backends.composite",
    ):
        monkeypatch.setattr(f"miramedia.{module}.advisory_lock", _granted)


@pytest.fixture(autouse=True)
def _forget_mirror_health() -> None:
    from miramedia.indexers.mirrors import mirror_health

    mirror_health.clear()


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


@pytest.fixture(autouse=True, scope="session")
def _keep_database_log_handler_off_postgres() -> None:
    """Give the log handler no engine, also after the last test.

    Never restored: a forgotten handler flushes once more at interpreter exit.
    """
    import miramedia.logs.handler as log_handler

    pytest.MonkeyPatch().setattr(log_handler, "_get_sync_session_maker", lambda: None)


@pytest.fixture(autouse=True)
def _fail_on_leaked_database_log_handler() -> Generator[None]:
    from miramedia.logs.handler import DatabaseLogHandler

    yield
    root = logging.getLogger()
    leaked = [h for h in root.handlers if isinstance(h, DatabaseLogHandler)]
    for handler in leaked:
        root.removeHandler(handler)
        handler.drain()
        handler.close()
    if leaked:
        pytest.fail("test left a database log handler on the root logger")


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
) -> Generator[list[tuple[str, tuple, dict]]]:
    """Keep unit tests off Postgres: record enqueued tasks instead of storing them.

    A test that opens a ``DBOSClient`` fails.

    Tests marked ``postgresql`` or ``integration`` use the real task runtime.
    """
    calls: list[tuple[str, tuple, dict]] = []
    if request.node.get_closest_marker("postgresql") or request.node.get_closest_marker(
        "integration"
    ):
        yield calls
        return
    import miramedia.task_runtime as task_runtime

    async def _record(name: str, _lane: str, *args: object, **kwargs: object) -> str:
        calls.append((name, args, kwargs))
        return f"test-job-{len(calls)}"

    monkeypatch.setattr(task_runtime, "ensure_task_schema", lambda: None)
    monkeypatch.setattr(task_runtime, "enqueue_task", _record)

    # The application can catch the error, so the teardown fails the test too.
    refused: list[str] = []

    def _refuse_client(**_kwargs: object) -> None:
        msg = "a unit test must not open a DBOSClient"
        refused.append(msg)
        raise RuntimeError(msg)

    monkeypatch.setattr(task_runtime, "DBOSClient", _refuse_client)
    yield calls
    if refused:
        pytest.fail(refused[0])


@pytest.fixture(autouse=True)
def _media_locks_without_postgres(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every title lock is free. The tests of the locks override this fixture."""
    if request.node.get_closest_marker("postgresql") or request.node.get_closest_marker(
        "integration"
    ):
        return

    @asynccontextmanager
    async def _free(_targets: object) -> AsyncGenerator[None]:
        yield

    monkeypatch.setattr("miramedia.media_mutation_lock.media_mutation_locks", _free)


@pytest.fixture(autouse=True)
def _forget_shared_health_result(monkeypatch: pytest.MonkeyPatch) -> None:
    from miramedia.core import router as core_router

    monkeypatch.setattr(core_router, "_health_result", None)


@pytest.fixture
def health_engine(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """A fake health probe engine on which every check succeeds."""
    from miramedia.core import router as core_router

    revision = MagicMock()
    revision.first.return_value = ("head",)
    engine = MagicMock()
    connection = engine.connect.return_value.__aenter__.return_value
    connection.execute = AsyncMock(return_value=revision)
    monkeypatch.setattr("miramedia.database.healthcheck_engine", engine)
    monkeypatch.setattr("miramedia.database.background_engine", None)
    monkeypatch.setattr("miramedia.database.get_engine", lambda: None)
    monkeypatch.setattr(core_router, "expected_alembic_head", lambda: "head")
    return engine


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


@pytest.fixture(autouse=True)
def _fresh_openid_limit() -> None:
    """All tests share one client address, and the app counts its calls."""
    main = sys.modules.get("miramedia.main")
    if main is not None:
        main._openid_limiter._buckets.clear()
