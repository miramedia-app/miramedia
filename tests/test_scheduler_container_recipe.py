"""Docker scheduler bootstrap recipe — shell role dispatch (no containers)."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import subprocess
import sys
import textwrap
import types
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
STARTUP_SOURCE = REPO_ROOT / "scripts" / "startup.sh"
_STARTUP_TIMEOUT_SEC = 30


def _rewrite_startup_paths(script_text: str, app_root: Path, tmp_path: Path) -> str:
    runtime_tmp = tmp_path / "runtime-tmp"
    data_dir = tmp_path / "data"
    paths = {"app": app_root, "tmp": runtime_tmp}
    # The new app path can itself be under /tmp.
    script_text = re.sub(
        r"/(app|tmp)/", lambda match: f"{paths[match[1]]}/", script_text
    )
    script_text = script_text.replace('[ -d "/data" ]', f'[ -d "{data_dir}" ]')
    script_text = script_text.replace("stat -c '%U' /data", f"stat -c '%U' {data_dir}")
    return script_text.replace(
        "chown -R miramedia:miramedia /data",
        f"chown -R miramedia:miramedia {data_dir}",
    )


def _write_executable(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _prepare_startup_tree(
    tmp_path: Path,
    *,
    record_file: Path,
    events_file: Path | None = None,
) -> tuple[Path, Path]:
    """Lay out a minimal /app tree and a startup.sh with paths rewritten."""
    app_root = tmp_path / "app"
    app_root.mkdir()
    runtime_tmp = tmp_path / "runtime-tmp"
    (runtime_tmp / ".X11-unix").mkdir(parents=True)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.toml").write_text(
        textwrap.dedent(
            """
            [misc]
            development = false
            [auth]
            token_secret = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    example = REPO_ROOT / "config.example.toml"
    (app_root / "config.example.toml").write_text(
        example.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    venv_bin = app_root / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    events = events_file or tmp_path / "events.log"
    python_stub = venv_bin / "python"
    _write_executable(
        python_stub,
        textwrap.dedent(
            f"""\
            #!/bin/bash
            set -euo pipefail
            printf 'scheduler_exec\\n' >> "{events}"
            printf 'USER scheduler=%s\\n' "${{STUB_USER:-root}}" >> "{events}"
            printf 'ENV DISPLAY=%s\\n' "${{DISPLAY:-}}" >> "{record_file}"
            printf 'ENV DBUS=%s\\n' "${{DBUS_SESSION_BUS_ADDRESS:-}}" >> "{record_file}"
            printf '%s\\n' "$*" >> "{record_file}"
            exit 0
            """
        ),
    )

    script_text = _rewrite_startup_paths(
        STARTUP_SOURCE.read_text(encoding="utf-8"), app_root, tmp_path
    )
    startup = tmp_path / "startup.sh"
    startup.write_text(script_text, encoding="utf-8")
    startup.chmod(0o755)
    return startup, config_dir


def _install_startup_stubs(
    bin_dir: Path,
    *,
    events_file: Path,
    uid: int,
    include_xvfb: bool,
    include_dbus: bool,
    xvfb_socket_dir: Path | None = None,
    xvfb_exits_without_socket: bool = False,
    xvfb_never_ready: bool = False,
) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)

    _write_executable(
        bin_dir / "id",
        textwrap.dedent(
            f"""\
            #!/bin/bash
            if [ "${{1:-}}" = "-u" ]; then
              echo "{uid}"
              exit 0
            fi
            if [ "${{1:-}}" = "-nG" ]; then
              echo "miramedia"
              exit 0
            fi
            exit 0
            """
        ),
    )

    _write_executable(
        bin_dir / "gosu",
        textwrap.dedent(
            """\
            #!/bin/bash
            export STUB_USER="$1"
            shift
            exec "$@"
            """
        ),
    )

    _write_executable(
        bin_dir / "sleep",
        textwrap.dedent(
            """\
            #!/bin/bash
            exit 0
            """
        ),
    )

    for name in (
        "chown",
        "stat",
        "getent",
        "groupadd",
        "usermod",
        "mkdir",
        "cp",
        "sed",
        "grep",
    ):
        _write_executable(
            bin_dir / name,
            textwrap.dedent(
                """\
                #!/bin/bash
                exit 0
                """
            ),
        )

    _write_executable(
        bin_dir / "openssl",
        textwrap.dedent(
            """\
            #!/bin/bash
            echo "deadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
            """
        ),
    )

    _write_executable(
        bin_dir / "uv",
        textwrap.dedent(
            f"""\
            #!/bin/bash
            set -euo pipefail
            if [ "$1" = "run" ]; then
              shift
              if [ "$1" = "alembic" ]; then
                printf 'alembic_run\\n' >> "{events_file}"
                printf 'USER migration=%s\\n' "${{STUB_USER:-root}}" >> "{events_file}"
                exit 0
              fi
              if [ "$1" = "uvicorn" ]; then
                shift
                printf 'server_exec\\n' >> "{events_file}"
                printf 'USER server=%s\\n' "${{STUB_USER:-root}}" >> "{events_file}"
                printf 'ARGS %s\\n' "$*" >> "{events_file}"
                printf 'ENV DISPLAY=%s\\n' "${{DISPLAY:-}}" >> "{events_file}"
                printf 'ENV DBUS=%s\\n' "${{DBUS_SESSION_BUS_ADDRESS:-}}" >> "{events_file}"
                exit 0
              fi
            fi
            exit 1
            """
        ),
    )

    if include_xvfb:
        socket_dir = xvfb_socket_dir or Path("/tmp/.X11-unix")  # noqa: S108
        if xvfb_never_ready:
            xvfb_body = textwrap.dedent(
                f"""\
                #!/bin/bash
                printf 'xvfb_start\\n' >> "{events_file}"
                printf 'USER Xvfb=%s\\n' "${{STUB_USER:-root}}" >> "{events_file}"
                exec /bin/sleep 20 </dev/null >/dev/null 2>&1
                """
            )
        elif xvfb_exits_without_socket:
            xvfb_body = textwrap.dedent(
                f"""\
                #!/bin/bash
                printf 'xvfb_start\\n' >> "{events_file}"
                printf 'USER Xvfb=%s\\n' "${{STUB_USER:-root}}" >> "{events_file}"
                exit 1
                """
            )
        else:
            xvfb_body = textwrap.dedent(
                f"""\
                #!/bin/bash
                set -euo pipefail
                printf 'xvfb_start\\n' >> "{events_file}"
                printf 'USER Xvfb=%s\\n' "${{STUB_USER:-root}}" >> "{events_file}"
                socket_dir="${{XVFB_SOCKET_DIR:-{socket_dir}}}"
                mkdir -p "$socket_dir"
                : > "$socket_dir/X99"
                sleep 3600 &
                exit 0
                """
            )
        _write_executable(bin_dir / "Xvfb", xvfb_body)

    if include_dbus:
        _write_executable(
            bin_dir / "dbus-launch",
            textwrap.dedent(
                f"""\
                #!/bin/bash
                printf 'dbus_launch\\n' >> "{events_file}"
                printf 'USER dbus=%s\\n' "${{STUB_USER:-root}}" >> "{events_file}"
                echo "DBUS_SESSION_BUS_ADDRESS=unix:path=/fake/session-bus"
                echo "export DBUS_SESSION_BUS_ADDRESS"
                echo "DBUS_SESSION_BUS_PID=424242"
                echo "export DBUS_SESSION_BUS_PID"
                """
            ),
        )


def _scrub_browser_env(env: dict[str, str]) -> None:
    for key in list(env):
        if key in (
            "DISPLAY",
            "DBUS_SESSION_BUS_ADDRESS",
            "DBUS_SESSION_BUS_PID",
        ) or key.startswith("DBUS_"):
            env.pop(key, None)


def _run_startup(
    startup: Path,
    config_dir: Path,
    tmp_path: Path,
    *args: str,
    uid: int = 1000,
    include_xvfb: bool = False,
    include_dbus: bool = False,
    extra_env: dict[str, str] | None = None,
    xvfb_exits_without_socket: bool = False,
    xvfb_never_ready: bool = False,
) -> subprocess.CompletedProcess[str]:
    events_file = tmp_path / "events.log"
    bin_dir = tmp_path / "bin"
    xvfb_socket_dir = tmp_path / "runtime-tmp" / ".X11-unix"
    _install_startup_stubs(
        bin_dir,
        events_file=events_file,
        uid=uid,
        include_xvfb=include_xvfb,
        include_dbus=include_dbus,
        xvfb_socket_dir=xvfb_socket_dir,
        xvfb_exits_without_socket=xvfb_exits_without_socket,
        xvfb_never_ready=xvfb_never_ready,
    )
    env = os.environ.copy()
    _scrub_browser_env(env)
    env["MIRAMEDIA_CONFIG_DIR"] = str(config_dir)
    env["MIRAMEDIA_UPDATES__DOCKER_SOCKET_PATH"] = str(tmp_path / "no-docker.sock")
    env["PATH"] = str(bin_dir)
    if include_xvfb:
        env["XVFB_SOCKET_DIR"] = str(xvfb_socket_dir)
        # Only a display that never comes up waits for the full limit.
        env["XVFB_READY_TIMEOUT_S"] = "1" if xvfb_never_ready else "20"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(  # noqa: S603
        ["/bin/bash", str(startup), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=_STARTUP_TIMEOUT_SEC,
    )


def _read_events(tmp_path: Path) -> list[str]:
    events_file = tmp_path / "events.log"
    if not events_file.exists():
        return []
    return events_file.read_text(encoding="utf-8").strip().splitlines()


def _event_index(events: list[str], name: str) -> int:
    try:
        return events.index(name)
    except ValueError:
        return -1


def test_scheduler_role_execs_project_interpreter_module(tmp_path: Path) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        "scheduler",
        include_xvfb=True,
        include_dbus=True,
    )
    assert result.returncode == 0
    lines = record.read_text(encoding="utf-8").strip().splitlines()
    assert lines
    joined = " ".join(lines)
    assert "-m" in joined
    assert "miramedia.scheduler_entrypoint" in joined
    assert "alembic" not in result.stdout.lower()


def test_startup_prepares_the_file_of_the_config_file_variable(tmp_path: Path) -> None:
    startup, config_dir = _prepare_startup_tree(
        tmp_path, record_file=tmp_path / "invocations.log"
    )
    custom = tmp_path / "custom" / "miramedia.toml"
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        "scheduler",
        extra_env={"MIRAMEDIA_CONFIG_FILE": str(custom)},
    )
    assert result.returncode == 0, result.stderr
    assert (
        f"Config file not found. Copying example config to: {custom}" in result.stdout
    )


def test_unknown_startup_mode_rejected(tmp_path: Path) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(startup, config_dir, tmp_path, "worker")
    assert result.returncode == 1
    assert "Unknown startup mode" in result.stderr
    assert not record.exists()


def test_scheduler_browser_prerequisites_before_exec(tmp_path: Path) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        "scheduler",
        include_xvfb=True,
        include_dbus=True,
    )
    assert result.returncode == 0
    events = _read_events(tmp_path)
    assert _event_index(events, "xvfb_start") >= 0
    assert _event_index(events, "dbus_launch") >= 0
    assert _event_index(events, "scheduler_exec") >= 0
    assert _event_index(events, "xvfb_start") < _event_index(events, "scheduler_exec")
    assert _event_index(events, "dbus_launch") < _event_index(events, "scheduler_exec")
    assert "alembic_run" not in events
    record_text = record.read_text(encoding="utf-8")
    assert "ENV DISPLAY=:99" in record_text
    assert "ENV DBUS=unix:path=/fake/session-bus" in record_text


def test_scheduler_slim_image_without_browser_binaries(tmp_path: Path) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        "scheduler",
        include_xvfb=False,
        include_dbus=False,
    )
    assert result.returncode == 0
    events = _read_events(tmp_path)
    assert "xvfb_start" not in events
    assert "dbus_launch" not in events
    assert "scheduler_exec" in events
    record_text = record.read_text(encoding="utf-8")
    assert "ENV DISPLAY=" in record_text
    assert "ENV DBUS=" in record_text


def test_scheduler_preserves_preset_display_and_dbus(tmp_path: Path) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        "scheduler",
        include_xvfb=True,
        include_dbus=True,
        extra_env={
            "DISPLAY": ":42",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/preset/bus",
        },
    )
    assert result.returncode == 0
    events = _read_events(tmp_path)
    assert "xvfb_start" not in events
    assert "dbus_launch" not in events
    record_text = record.read_text(encoding="utf-8")
    assert "ENV DISPLAY=:42" in record_text
    assert "ENV DBUS=unix:path=/preset/bus" in record_text


@pytest.mark.parametrize(
    ("role", "services"),
    [("api", {"migration", "server"}), ("scheduler", {"scheduler"})],
)
def test_root_start_leaves_no_long_process_as_root(
    tmp_path: Path, role: str, services: set[str]
) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        role,
        uid=0,
        include_xvfb=True,
        include_dbus=True,
    )
    assert result.returncode == 0
    events = _read_events(tmp_path)
    users = {line for line in events if line.startswith("USER ")}
    assert users == {f"USER {name}=miramedia" for name in {"Xvfb", "dbus", *services}}
    environment = events if role == "api" else record.read_text("utf-8").splitlines()
    assert "ENV DISPLAY=:99" in environment
    assert "ENV DBUS=unix:path=/fake/session-bus" in environment


def test_api_browser_prerequisites_after_migrations(tmp_path: Path) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        "api",
        include_xvfb=True,
        include_dbus=True,
    )
    assert result.returncode == 0
    events = _read_events(tmp_path)
    assert "alembic_run" in events
    assert "xvfb_start" in events
    assert "dbus_launch" in events
    assert "server_exec" in events
    assert _event_index(events, "alembic_run") < _event_index(events, "xvfb_start")
    assert _event_index(events, "xvfb_start") < _event_index(events, "server_exec")
    assert any("ENV DISPLAY=:99" in line for line in events)


def test_api_continues_when_xvfb_exits_without_display(tmp_path: Path) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        "api",
        include_xvfb=True,
        include_dbus=True,
        xvfb_exits_without_socket=True,
    )
    assert result.returncode == 0
    events = _read_events(tmp_path)
    assert "alembic_run" in events
    assert "xvfb_start" in events
    assert "server_exec" in events
    assert not any("ENV DISPLAY=:99" in line for line in events)
    assert any(
        "ENV DISPLAY=" in line and "ENV DISPLAY=:99" not in line for line in events
    )
    assert "Xvfb did not become ready" in result.stderr


def test_api_keeps_display_when_xvfb_is_slow_to_start(tmp_path: Path) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        "api",
        include_xvfb=True,
        include_dbus=True,
        xvfb_never_ready=True,
    )
    assert result.returncode == 0
    events = _read_events(tmp_path)
    assert "server_exec" in events
    assert any("ENV DISPLAY=:99" in line for line in events)
    assert "Xvfb is not ready yet" in result.stderr


def test_api_slim_without_browser_binaries(tmp_path: Path) -> None:
    record = tmp_path / "invocations.log"
    startup, config_dir = _prepare_startup_tree(tmp_path, record_file=record)
    result = _run_startup(
        startup,
        config_dir,
        tmp_path,
        "api",
        include_xvfb=False,
        include_dbus=False,
    )
    assert result.returncode == 0
    events = _read_events(tmp_path)
    assert "alembic_run" in events
    assert "server_exec" in events
    assert (
        "ARGS miramedia.main:app --app-dir /app --host 0.0.0.0 --port 8000"
        " --no-proxy-headers --workers 1"
    ) in events
    assert "xvfb_start" not in events
    assert "dbus_launch" not in events


def test_sigterm_exits_zero_after_coordinated_shutdown() -> None:
    """Dispatch SIGTERM to a subprocess running the entrypoint wait loop."""
    probe = textwrap.dedent(
        f"""
        import sys
        sys.path.insert(0, r"{REPO_ROOT}")
        from tests.test_scheduler_container_recipe import _sigterm_probe_main
        raise SystemExit(_sigterm_probe_main())
        """
    )
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", probe],
        cwd=REPO_ROOT,
        env={**os.environ, "MIRAMEDIA_LOG_FILE": "/dev/null"},
    )
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        msg = "entrypoint did not exit after SIGTERM"
        raise AssertionError(msg) from None
    assert proc.returncode == 0


def _sigterm_probe_main() -> int:
    """Child process: run mocked entrypoint and deliver SIGTERM."""
    import asyncio
    import signal
    import types
    from unittest.mock import AsyncMock, patch

    import miramedia.scheduler_entrypoint as entrypoint

    main_stub = types.ModuleType("miramedia.main")
    main_stub.app = object()
    sys.modules["miramedia.main"] = main_stub

    async def fake_runtime(stop: asyncio.Event) -> None:
        await stop.wait()

    async def fake_encode(stop: asyncio.Event) -> None:
        await stop.wait()

    from miramedia.scheduler_leadership import SchedulerLeadership

    patches = [
        patch("miramedia.database.init_engine", lambda *_a, **_k: None),
        patch("miramedia.logging.attach_db_handler", lambda: None),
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
            fake_encode,
        ),
        patch(
            "miramedia.startup.start_notification_delivery_health",
            AsyncMock(return_value=None),
        ),
        patch(
            "miramedia.startup.start_postgres_event_bridge",
            AsyncMock(return_value=False),
        ),
        patch(
            "miramedia.startup.start_committed_settings_runtime",
            AsyncMock(return_value=None),
        ),
        patch(
            "miramedia.startup.shutdown_scheduler_settings_runtime",
            AsyncMock(return_value=None),
        ),
        patch(
            "miramedia.startup.start_scheduler_leadership_monitor",
            lambda *_a, **_k: None,
        ),
        patch(
            "miramedia.config.MiraMediaConfig",
            lambda: type("Cfg", (), {"database": object()})(),
        ),
    ]

    async def runner() -> int:
        for p in patches:
            p.start()
        try:
            loop = asyncio.get_running_loop()
            ready = asyncio.Event()
            add_handler = loop.add_signal_handler

            def track_add(sig: int, *args: object) -> None:
                add_handler(sig, *args)
                if sig == signal.SIGTERM:
                    ready.set()

            loop.add_signal_handler = track_add  # type: ignore[method-assign]
            task = asyncio.create_task(entrypoint._run())
            # Without the handler, the signal stops the complete test run.
            await asyncio.wait_for(ready.wait(), timeout=30)
            os.kill(os.getpid(), signal.SIGTERM)
            return await asyncio.wait_for(task, timeout=10.0)
        finally:
            for p in patches:
                p.stop()

    return asyncio.run(runner())


def _tracking_loop_run(coro) -> tuple[object, list[signal.Signals]]:
    loop = asyncio.new_event_loop()
    removed: list[signal.Signals] = []
    orig_remove = loop.remove_signal_handler

    def track_remove(sig: signal.Signals) -> None:
        removed.append(sig)
        orig_remove(sig)

    loop.remove_signal_handler = track_remove  # type: ignore[method-assign]
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro), removed
    finally:
        loop.close()


def _patch_common_entrypoint_stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    main_stub = types.ModuleType("miramedia.main")
    main_stub.app = object()
    monkeypatch.setitem(sys.modules, "miramedia.main", main_stub)
    monkeypatch.setattr("miramedia.database.init_engine", lambda *_a, **_k: None)
    monkeypatch.setattr("miramedia.logging.attach_db_handler", lambda: None)

    monkeypatch.setenv("MIRAMEDIA_LOG_FILE", "/dev/null")
    monkeypatch.setenv(
        "MIRAMEDIA_CONFIG_FILE",
        str(REPO_ROOT / "config.example.toml"),
    )
    monkeypatch.setenv(
        "MIRAMEDIA_AUTH__TOKEN_SECRET",
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    monkeypatch.setattr(
        "miramedia.startup.start_postgres_event_bridge",
        AsyncMock(return_value=False),
    )
    monkeypatch.setattr(
        "miramedia.startup.shutdown_scheduler_settings_runtime",
        AsyncMock(return_value=None),
    )


def test_signal_handlers_removed_when_settings_bootstrap_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_common_entrypoint_stubs(monkeypatch)
    import miramedia.scheduler_entrypoint as entrypoint

    monkeypatch.setattr(
        "miramedia.startup.start_committed_settings_runtime",
        AsyncMock(side_effect=RuntimeError("settings bootstrap failed")),
    )

    async def run_entrypoint() -> int:
        return await entrypoint._run()

    code, removed = _tracking_loop_run(run_entrypoint())
    assert code == 1
    assert signal.SIGTERM in removed
    assert signal.SIGINT in removed


def test_signal_handlers_removed_when_leadership_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.scheduler_leadership import SchedulerLeadership

    _patch_common_entrypoint_stubs(monkeypatch)
    import miramedia.scheduler_entrypoint as entrypoint

    monkeypatch.setattr(
        "miramedia.startup.start_committed_settings_runtime",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "miramedia.scheduler_leadership.acquire_scheduler_leadership",
        AsyncMock(
            return_value=SchedulerLeadership(
                connection=None, is_leader=False, backend_pid=None
            )
        ),
    )

    async def run_entrypoint() -> int:
        return await entrypoint._run()

    code, removed = _tracking_loop_run(run_entrypoint())
    assert code == 1
    assert signal.SIGTERM in removed
    assert signal.SIGINT in removed
