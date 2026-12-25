"""The Chromium processes of the solver and their messages."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from pathlib import Path

import pytest

from miramedia.cloudflare import chromium


def test_the_clean_up_keeps_the_exit_code_of_another_program() -> None:
    encode = subprocess.Popen([sys.executable, "-c", "raise SystemExit(7)"])
    time.sleep(0.5)

    chromium.reap_zombies()

    assert encode.wait(timeout=10) == 7


def test_the_clean_up_takes_the_status_of_a_process_that_it_killed() -> None:
    browser = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

    chromium.kill_chrome_tree(browser.pid)
    for _ in range(50):
        chromium.reap_zombies()
        if browser.pid not in chromium._killed:
            break
        time.sleep(0.1)

    assert browser.pid not in chromium._killed


def test_only_the_profiles_of_this_solver_are_removed(tmp_path: Path) -> None:
    own, closed, foreign = (tmp_path / name for name in ("own", "closed", "foreign"))
    for folder in (own, closed, foreign):
        folder.mkdir()
    browsers = chromium.OwnBrowsers()
    browsers.track(None, str(own))
    browsers.track(None, str(closed))
    browsers.forget(None, str(closed))

    browsers.remove_profiles()

    assert [own.exists(), closed.exists(), foreign.exists()] == [False, True, True]


CRASH = "Network service crashed, restarting service."


@pytest.mark.parametrize(
    ("lines", "ready", "fatal"),
    [
        (["DevTools listening on ws://127.0.0.1:9222/x"], True, False),
        ([CRASH, "DevTools listening on ws://127.0.0.1:9222/x"], True, False),
        ([CRASH, CRASH], False, False),
        ([CRASH, CRASH, CRASH], False, True),
        (["Failed to launch GPU process"], False, True),
    ],
)
def test_the_messages_of_chromium_tell_if_it_started(
    lines: list[str], ready: bool, fatal: bool
) -> None:
    async def run() -> tuple[bool, bool, list[str]]:
        stream = asyncio.StreamReader()
        stream.feed_data("\n".join(lines).encode())
        stream.feed_eof()
        ready_event, fatal_event = asyncio.Event(), asyncio.Event()
        out: list[str] = []
        await chromium.tail_chromium_stderr(stream, ready_event, out, fatal_event)
        return ready_event.is_set(), fatal_event.is_set(), out

    assert asyncio.run(run()) == (ready, fatal, lines)


def test_known_noise_does_not_hide_a_real_message() -> None:
    assert chromium.filter_chromium_noise(
        ["ERROR:dbus/bus.cc(408) no bus", "Failed to move to new namespace"]
    ) == ["Failed to move to new namespace"]
