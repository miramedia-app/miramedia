"""The Chromium processes of the solver: start conditions, clean-up, and their messages."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path

log = logging.getLogger(__name__)


# Substrings of chromium stderr lines that are benign in a headless,
# dbus-less, GPU-less container. They are emitted at chromium's ERROR
# level but are not actionable — chromium falls back fine. Filtered out of
# our captured stderr so a real crash line isn't buried under dozens of
# ``Failed to connect to the bus`` repeats.
_BENIGN_STDERR_MARKERS = (
    "dbus/bus.cc",
    "Failed to connect to the bus",
    "Failed to connect to socket /run/dbus",
    "bluez",
    "floss_manager",
    "GpuChannelManager",
    "viz::GpuServiceImpl",
)


def ensure_display() -> None:
    if os.environ.get("DISPLAY"):
        return
    try:
        out = subprocess.check_output(
            ["pgrep", "-a", "Xvfb"],  # noqa: S607 — pgrep resolved via PATH, intentional
            text=True,
            timeout=2,
        )
        for part in out.split():
            if part.startswith(":"):
                os.environ["DISPLAY"] = part
                log.info("Set DISPLAY=%s from running Xvfb process", part)
                return
    except (subprocess.SubprocessError, FileNotFoundError):
        pass

    if shutil.which("Xvfb"):
        os.environ["DISPLAY"] = ":99"
        log.info("Set DISPLAY=:99 (Xvfb available, assuming default)")


def filter_live_pids(pids: list[int]) -> list[int]:
    """Drop zombie / vanished PIDs from a list. Saves SIGKILLing
    <defunct> entries (no-op) and avoids racing with reapers.
    """
    live: list[int] = []
    for pid in pids:
        try:
            with Path(f"/proc/{pid}/status").open() as fh:
                state_line = next(
                    (line for line in fh if line.startswith("State:")), ""
                )
            if "Z" in state_line:
                continue
        except (OSError, StopIteration):
            continue
        live.append(pid)
    return live


# The processes that this module killed and that can still be a zombie.
_killed: set[int] = set()
_killed_lock = threading.Lock()


def reap_zombies() -> None:
    """Take the exit status of the processes that this module killed.

    Without this, each killed child stays as a ``<defunct>`` entry. Do not wait
    for "any child" here: that takes the exit status of an encode or of another
    program of this process, and its owner then sees a wrong result.
    """
    with _killed_lock:
        for pid in list(_killed):
            try:
                done, _ = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                done = pid  # Not a child of this process, or gone already.
            if done:
                _killed.discard(pid)


def kill_chrome_tree(pid: int) -> None:
    try:
        child_pids = (
            subprocess.check_output(  # noqa: S603
                ["pgrep", "-P", str(pid)],  # noqa: S607 — pgrep resolved via PATH, intentional
                text=True,
                timeout=2,
            )
            .strip()
            .split()
        )
        for cpid in child_pids:
            kill_chrome_tree(int(cpid))
    except (subprocess.SubprocessError, FileNotFoundError, ValueError):
        pass

    try:
        os.kill(pid, signal.SIGKILL)
        with _killed_lock:
            _killed.add(pid)
        log.debug("Killed Chrome process %s", pid)
    except (ProcessLookupError, PermissionError):
        pass

    reap_zombies()


def kill_chromium_by_profile(profile_dir: str) -> None:
    """Find chromium processes launched with ``--user-data-dir=<profile_dir>``
    and kill their process trees. Used to reap chromium spawned by a
    cancelled/failed ``uc.start`` call where we never captured the PID
    through the normal path.
    """
    try:
        # NB: the pattern must NOT start with a dash. ``pgrep -f
        # --user-data-dir=...`` makes pgrep parse the pattern as an
        # (unrecognised) option — it errors, prints its help, and matches
        # nothing, so the orphaned chromium tree is NEVER reaped. Over a
        # long-running container the leaked chromium processes exhaust FDs
        # and the kernel starts dropping sockets (asyncpg ``BrokenPipe`` /
        # ``connection is closed`` on live queries). Strip the leading
        # dashes — ``-f`` matches the full cmdline, so the dashless
        # substring still pins the right processes.
        out = subprocess.check_output(  # noqa: S603
            ["pgrep", "-f", f"user-data-dir={profile_dir}"],  # noqa: S607
            text=True,
            timeout=3,
        ).strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        return
    if not out:
        return
    # Find roots only (parent not in our matched set) so we don't
    # double-kill children that the tree kill will handle.
    pids = [int(p) for p in out.splitlines() if p.strip().isdigit()]
    if not pids:
        return
    pids_set = set(pids)
    roots: list[int] = []
    for pid in pids:
        try:
            with Path(f"/proc/{pid}/status").open() as fh:
                ppid = 0
                for line in fh:
                    if line.startswith("PPid:"):
                        ppid = int(line.split()[1])
                        break
            if ppid not in pids_set:
                roots.append(pid)
        except (OSError, ValueError):
            roots.append(pid)
    log.info(
        "Killing %s chromium tree(s) bound to profile %s: %s",
        len(roots),
        profile_dir,
        roots,
    )
    for root in roots:
        try:
            kill_chrome_tree(root)
        except Exception:
            log.debug("Profile-targeted kill failed for pid %s", root, exc_info=True)


def nuke_all_chrome_if_enabled() -> None:
    """Emergency-only blanket ``pgrep -f chrom`` sweep, gated behind
    ``MIRAMEDIA_CHROMIUM_NUKE=1``. Off by default — see OwnBrowsers.kill_all
    for why. Useful when state is wedged and the container can't restart.
    """
    if os.getenv("MIRAMEDIA_CHROMIUM_NUKE") != "1":
        return
    try:
        out = subprocess.check_output(
            ["pgrep", "-f", "chrom"],  # noqa: S607 — pgrep resolved via PATH, intentional
            text=True,
            timeout=3,
        ).strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        return
    if not out:
        return
    pids = [int(p) for p in out.splitlines() if p.strip().isdigit()]
    live_pids = filter_live_pids(pids)
    if live_pids:
        log.warning(
            "MIRAMEDIA_CHROMIUM_NUKE=1: blanket-killing %s chrome PID(s): %s",
            len(live_pids),
            live_pids,
        )
        for pid in live_pids:
            try:
                os.kill(pid, signal.SIGKILL)
                with _killed_lock:
                    _killed.add(pid)
            except (ProcessLookupError, PermissionError):
                pass
    reap_zombies()


async def tail_chromium_stderr(
    stream: asyncio.StreamReader,
    ready_event: asyncio.Event,
    lines_out: list[str],
    fatal_event: asyncio.Event | None = None,
) -> None:
    """Read chromium stderr line-by-line.

    - Set ``ready_event`` on ``DevTools listening on ws://`` (the
      authoritative ready marker — break probe loop right away).
    - Set ``fatal_event`` only on genuinely-unrecoverable conditions:
      a GPU-process launch failure, or a *repeated* NetworkService
      crash (a restart loop). A SINGLE ``Network service crashed ...
      restarting service`` line is recoverable — chromium 148 emits it
      on cold start under NAS memory pressure, restarts the service
      out-of-process, and DevTools (served by the browser process, not
      the network service) stays up. Treating that lone blip as fatal
      was killing browsers that would have come up fine.
    - Append all lines into ``lines_out`` so we can dump them later
      if the probe never converges.
    """
    # chromium auto-restarts a crashed NetworkService. One restart is
    # normal; a tight loop of them means it can't stay up — only then
    # is it worth aborting the probe early.
    ns_crash_fatal_threshold = 3
    ns_crashes = 0
    try:
        while True:
            line = await stream.readline()
            if not line:
                break
            text = line.decode(errors="replace").rstrip()
            if text:
                lines_out.append(text)
            if "DevTools listening on ws://" in text:
                ready_event.set()
            if fatal_event is not None:
                if "Failed to launch GPU process" in text:
                    fatal_event.set()
                elif "Network service crashed" in text:
                    ns_crashes += 1
                    if ns_crashes >= ns_crash_fatal_threshold:
                        fatal_event.set()
            if len(lines_out) > 200:
                del lines_out[: len(lines_out) - 200]
    except asyncio.CancelledError:
        raise
    except Exception:
        log.debug("chromium stderr tail failed", exc_info=True)


def filter_chromium_noise(lines: list[str]) -> list[str]:
    """Drop known-benign chromium stderr lines (dbus / bluetooth / GPU)."""
    return [ln for ln in lines if not any(m in ln for m in _BENIGN_STDERR_MARKERS)]


def log_stderr_lines(lines: list[str]) -> None:
    if not lines:
        return
    meaningful = filter_chromium_noise(lines)
    if not meaningful:
        log.debug(
            "chromium stderr: %d line(s), all benign (dbus/gpu noise)",
            len(lines),
        )
        return
    log.error(
        "chromium stderr (last %d line(s) before timeout):\n%s",
        len(meaningful),
        "\n".join(meaningful[-50:]),
    )


async def dump_chromium_stderr(browser) -> None:  # noqa: ANN001
    """Drain whatever chromium has written to stderr/stdout (asyncio
    StreamReaders piped by nodriver) and log it. If chromium is hung but
    alive we won't get a clean EOF, so we kill the process first to flush
    the pipes, then read with a short timeout.
    """
    proc = getattr(browser, "_process", None)
    if proc is None:
        log.error("chromium failed to start (no process handle to inspect)")
        return

    rc = proc.returncode
    if rc is None:
        # Still alive but DevTools never came up — kill so the pipes close.
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except TimeoutError:
            pass
        rc = proc.returncode

    async def _drain(stream: asyncio.StreamReader | None, label: str) -> str:
        if stream is None:
            return ""
        try:
            data = await asyncio.wait_for(stream.read(), timeout=2.0)
        except TimeoutError:
            log.warning("chromium %s drain timed out — pipe likely still open", label)
            return ""
        except RuntimeError as exc:
            # nodriver's own transport already owns this StreamReader, so
            # our best-effort diagnostic read collides with it:
            # ``RuntimeError: read() called while another coroutine is
            # already waiting for incoming data``. Expected during teardown
            # — debug, not an ERROR+traceback.
            log.debug("chromium %s drain skipped (%s)", label, exc)
            return ""
        except Exception:
            log.exception("chromium %s drain failed", label)
            return ""
        return data.decode(errors="replace").strip()

    stderr_text = await _drain(getattr(proc, "stderr", None), "stderr")
    stdout_text = await _drain(getattr(proc, "stdout", None), "stdout")

    if stderr_text:
        meaningful = "\n".join(filter_chromium_noise(stderr_text.splitlines())).strip()
        if meaningful:
            log.error(
                "chromium subprocess (pid=%s, rc=%s) stderr:\n%s",
                proc.pid,
                rc,
                meaningful,
            )
    if stdout_text:
        log.error(
            "chromium subprocess (pid=%s, rc=%s) stdout:\n%s",
            proc.pid,
            rc,
            stdout_text,
        )
    if not stderr_text and not stdout_text:
        log.error(
            "chromium subprocess (pid=%s, rc=%s): no stderr/stdout captured",
            proc.pid,
            rc,
        )


class OwnBrowsers:
    """The browser processes and profile folders that one solver made. The
    clean-up touches only these, and never another Chromium."""

    def __init__(self) -> None:
        self._pids: set[int] = set()
        self._profiles: set[str] = set()
        self._lock = threading.Lock()

    def track(self, pid: int | None, profile_dir: str | None) -> None:
        with self._lock:
            if pid is not None:
                self._pids.add(pid)
            if profile_dir is not None:
                self._profiles.add(profile_dir)

    def forget(self, pid: int | None, profile_dir: str | None) -> None:
        with self._lock:
            if pid is not None:
                self._pids.discard(pid)
            if profile_dir is not None:
                self._profiles.discard(profile_dir)

    def kill_all(self) -> None:
        """Kill only chromium process trees we've explicitly spawned.

        Replaces the old ``pgrep -f chrom`` blanket sweep, which would kill
        any process matching the pattern — including sibling chromiums from
        concurrent code paths (solve while fetch in flight, etc.) and
        whatever the just-spawned launch was bringing up.
        """
        with self._lock:
            pids = list(self._pids)
            self._pids.clear()
        if not pids:
            reap_zombies()
            return
        log.info("Killing %s tracked Chrome process tree(s): %s", len(pids), pids)
        for pid in pids:
            try:
                kill_chrome_tree(pid)
            except Exception:
                log.debug("Tracked tree kill failed for pid %s", pid, exc_info=True)
        reap_zombies()

    def remove_profiles(self) -> None:
        with self._lock:
            dirs = list(self._profiles)
            self._profiles.clear()
        for d in dirs:
            shutil.rmtree(d, ignore_errors=True)
