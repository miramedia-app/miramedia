"""DB-free lifecycle regression tests for scripts.smoke_stack."""

from __future__ import annotations

import json
import os
import signal
import stat
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from scripts import smoke_stack

PARENT_URL = "postgresql://test:secret@localhost:5432/miramedia_integration_test"


@dataclass
class FakeDbState:
    created: set[str] = field(default_factory=set)
    dropped: list[str] = field(default_factory=list)

    def create(self, parent_url: str, dbname: str) -> str:
        self.created.add(dbname)
        base = parent_url.rsplit("/", 1)[0]
        return f"{base}/{dbname}"

    def drop(self, _parent_url: str, dbname: str) -> None:
        if dbname not in self.created:
            msg = f"unexpected drop for unowned database {dbname!r}"
            raise RuntimeError(msg)
        self.created.remove(dbname)
        self.dropped.append(dbname)


@dataclass
class SmokeHarness:
    frontend: Path
    creds: Path
    fake_db: FakeDbState
    temp_roots: list[Path]
    events: list[str]


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SmokeHarness:
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    creds = tmp_path / "creds.json"
    fake_db = FakeDbState()
    temp_roots: list[Path] = []
    events: list[str] = []

    monkeypatch.setenv("MIRAMEDIA_TEST_DATABASE_URL", PARENT_URL)

    def mkdtemp(*_args: object, **_kwargs: object) -> str:
        root = tmp_path / f"smoke-root-{len(temp_roots)}"
        root.mkdir()
        temp_roots.append(root)
        return str(root)

    monkeypatch.setattr(smoke_stack.tempfile, "mkdtemp", mkdtemp)

    async def fake_seed() -> SimpleNamespace:
        return SimpleNamespace(
            email="smoke-admin@example.com",
            password="smoke-test-password-only-for-tests",
        )

    def fake_write_config(**kwargs: object) -> None:
        config_dir = kwargs["config_dir"]
        assert isinstance(config_dir, Path)
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "config.toml").write_text("smoke = true\n", encoding="utf-8")

    def tracked_drop(parent_url: str, dbname: str) -> None:
        events.append("drop_db")
        fake_db.drop(parent_url, dbname)

    monkeypatch.setattr(
        "miramedia.smoke.database.create_smoke_database",
        fake_db.create,
    )
    monkeypatch.setattr(
        "miramedia.smoke.database.drop_smoke_database",
        tracked_drop,
    )
    monkeypatch.setattr(
        "miramedia.smoke.config.write_smoke_config",
        fake_write_config,
    )
    monkeypatch.setattr(
        "miramedia.smoke.seed.seed_disposable_admin",
        fake_seed,
    )
    monkeypatch.setattr(smoke_stack, "_run_alembic_upgrade", lambda _url: None)
    monkeypatch.setattr(
        smoke_stack.subprocess,
        "run",
        MagicMock(side_effect=AssertionError("alembic subprocess must not run")),
    )

    return SmokeHarness(
        frontend=frontend,
        creds=creds,
        fake_db=fake_db,
        temp_roots=temp_roots,
        events=events,
    )


def _argv(h: SmokeHarness, *, skip_server: bool = False) -> list[str]:
    args = [
        "--frontend-dir",
        str(h.frontend),
        "--creds-file",
        str(h.creds),
        "--port",
        "43219",
    ]
    if skip_server:
        args.append("--skip-server")
    return args


def _assert_no_owned_resources(h: SmokeHarness) -> None:
    assert not h.fake_db.created
    assert not h.temp_roots or all(not root.exists() for root in h.temp_roots)
    assert not h.creds.exists()


def test_migration_failure_cleans_database_and_temp_dir(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    migration_error = SystemExit("migration failed")

    def fail_migration(_sync_url: str) -> None:
        raise migration_error

    monkeypatch.setattr(smoke_stack, "_run_alembic_upgrade", fail_migration)

    with pytest.raises(SystemExit) as exc_info:
        smoke_stack.main(_argv(harness))

    assert exc_info.value is migration_error
    _assert_no_owned_resources(harness)


def test_stop_signal_during_the_migrations_cleans_owned_resources(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(
        smoke_stack,
        "_run_alembic_upgrade",
        lambda _url: signal.raise_signal(signal.SIGTERM),
    )
    with pytest.raises(SystemExit) as raised:
        smoke_stack.main(_argv(harness))
    assert raised.value.code == 128 + signal.SIGTERM
    _assert_no_owned_resources(harness)
    assert signal.getsignal(signal.SIGTERM) is before


def test_seed_failure_cleans_database_and_temp_dir(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_error = RuntimeError("seed failed")

    async def fail_seed() -> SimpleNamespace:
        raise seed_error

    monkeypatch.setattr(
        "miramedia.smoke.seed.seed_disposable_admin",
        fail_seed,
    )

    with pytest.raises(RuntimeError) as exc_info:
        smoke_stack.main(_argv(harness))

    assert exc_info.value is seed_error
    _assert_no_owned_resources(harness)


def test_process_start_failure_removes_owned_credentials(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    popen_error = OSError("uvicorn failed to start")

    def fail_popen(*_args: object, **_kwargs: object) -> object:
        raise popen_error

    monkeypatch.setattr(smoke_stack.subprocess, "Popen", fail_popen)

    with pytest.raises(OSError, match="uvicorn failed to start") as exc_info:
        smoke_stack.main(_argv(harness))

    assert exc_info.value is popen_error
    _assert_no_owned_resources(harness)


def test_temp_dir_failure_after_database_creation_drops_database(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    mkdtemp_error = OSError("mkdtemp failed")

    def fail_mkdtemp(*_args: object, **_kwargs: object) -> str:
        raise mkdtemp_error

    monkeypatch.setattr(smoke_stack.tempfile, "mkdtemp", fail_mkdtemp)

    with pytest.raises(OSError, match="mkdtemp failed") as exc_info:
        smoke_stack.main(_argv(harness))

    assert exc_info.value is mkdtemp_error
    assert not harness.fake_db.created


def test_config_write_failure_cleans_partial_temp_dir(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_error = RuntimeError("config write failed")

    def fail_config(**_kwargs: object) -> None:
        raise config_error

    monkeypatch.setattr(
        "miramedia.smoke.config.write_smoke_config",
        fail_config,
    )

    with pytest.raises(RuntimeError) as exc_info:
        smoke_stack.main(_argv(harness))

    assert exc_info.value is config_error
    _assert_no_owned_resources(harness)


def test_database_creation_failure_does_not_drop_database(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    create_error = RuntimeError("create database failed")

    def fail_create(_parent_url: str, _dbname: str) -> str:
        raise create_error

    monkeypatch.setattr(
        "miramedia.smoke.database.create_smoke_database",
        fail_create,
    )

    with pytest.raises(RuntimeError) as exc_info:
        smoke_stack.main(_argv(harness))

    assert exc_info.value is create_error
    assert harness.fake_db.dropped == []


def test_pre_existing_credentials_file_is_preserved(harness: SmokeHarness) -> None:
    original = b'{"email":"kept@example.com","password":"unchanged"}'
    harness.creds.write_bytes(original)

    with pytest.raises(SystemExit):
        smoke_stack.main(_argv(harness))

    assert harness.creds.read_bytes() == original
    assert not harness.fake_db.created
    assert not harness.temp_roots or all(
        not root.exists() for root in harness.temp_roots
    )


def test_credentials_file_is_created_with_owner_only_mode(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[int, dict[str, str]]] = []
    stop = OSError("stop after credentials")

    def inspect_credentials(*_args: object, **_kwargs: object) -> object:
        mode = stat.S_IMODE(harness.creds.stat().st_mode)
        seen.append((mode, json.loads(harness.creds.read_text(encoding="utf-8"))))
        raise stop

    monkeypatch.setattr(smoke_stack.subprocess, "Popen", inspect_credentials)
    # Without chmod, the mode that remains is the mode at creation.
    monkeypatch.setattr(os, "chmod", lambda *_args, **_kwargs: None)

    previous_umask = os.umask(0)
    try:
        with pytest.raises(OSError, match="stop after credentials"):
            smoke_stack.main(_argv(harness))
    finally:
        os.umask(previous_umask)

    assert seen == [
        (
            0o600,
            {
                "email": "smoke-admin@example.com",
                "password": "smoke-test-password-only-for-tests",
            },
        )
    ]


def test_credentials_write_failure_removes_owned_file(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def seed_unwritable_password() -> SimpleNamespace:
        return SimpleNamespace(email="smoke-admin@example.com", password=object())

    monkeypatch.setattr(
        "miramedia.smoke.seed.seed_disposable_admin",
        seed_unwritable_password,
    )

    with pytest.raises(TypeError):
        smoke_stack.main(_argv(harness))

    _assert_no_owned_resources(harness)


def test_cleanup_continues_when_database_drop_fails(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    migration_error = SystemExit("migration failed")
    drop_calls = 0

    def fail_migration(_sync_url: str) -> None:
        raise migration_error

    def fail_drop(_parent_url: str, _dbname: str) -> None:
        nonlocal drop_calls
        drop_calls += 1
        drop_failed = RuntimeError("drop failed")
        raise drop_failed

    monkeypatch.setattr(smoke_stack, "_run_alembic_upgrade", fail_migration)
    monkeypatch.setattr(
        "miramedia.smoke.database.drop_smoke_database",
        fail_drop,
    )

    with pytest.raises(SystemExit) as exc_info:
        smoke_stack.main(_argv(harness))

    assert exc_info.value is migration_error
    assert drop_calls == 1
    assert not harness.temp_roots or all(
        not root.exists() for root in harness.temp_roots
    )


def test_readiness_failure_terminates_server_before_database_drop(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    readiness_error = RuntimeError("health check failed")

    class FakeProc:
        def __init__(self) -> None:
            self.returncode: int | None = None

        def poll(self) -> int | None:
            return self.returncode

        def terminate(self) -> None:
            harness.events.append("terminate_server")
            self.returncode = 0

        def wait(self, timeout: float | None = None) -> int:  # noqa: ARG002
            return self.returncode or 0

        def kill(self) -> None:
            harness.events.append("kill_server")
            self.returncode = -9

    fake_proc = FakeProc()

    def fake_popen(*_args: object, **_kwargs: object) -> FakeProc:
        return fake_proc

    def fail_ready(_base_url: str) -> None:
        raise readiness_error

    monkeypatch.setattr(smoke_stack.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        "miramedia.smoke.health.wait_for_smoke_stack_ready",
        fail_ready,
    )

    with pytest.raises(RuntimeError) as exc_info:
        smoke_stack.main(_argv(harness))

    assert exc_info.value is readiness_error
    assert harness.events.index("terminate_server") < harness.events.index("drop_db")
    _assert_no_owned_resources(harness)


def test_skip_server_cleans_owned_resources(harness: SmokeHarness) -> None:
    assert smoke_stack.main(_argv(harness, skip_server=True)) == 0
    _assert_no_owned_resources(harness)


def test_normal_server_exit_cleans_owned_resources(
    harness: SmokeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self._ready = False

        def poll(self) -> int | None:
            if self._ready:
                return self.returncode
            return None

        def terminate(self) -> None:
            self.returncode = 0

        def wait(self, timeout: float | None = None) -> int:  # noqa: ARG002
            return self.returncode or 0

        def kill(self) -> None:
            self.returncode = -9

    fake_proc = FakeProc()

    def fake_popen(*_args: object, **_kwargs: object) -> FakeProc:
        return fake_proc

    def ready_then_exit(_base_url: str) -> None:
        fake_proc._ready = True
        fake_proc.returncode = 0

    monkeypatch.setattr(smoke_stack.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        "miramedia.smoke.health.wait_for_smoke_stack_ready",
        ready_then_exit,
    )

    assert smoke_stack.main(_argv(harness)) == 0
    _assert_no_owned_resources(harness)
