"""The wait for a Cloudflare challenge page, on a clock that does not wait."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from miramedia.cloudflare.challenge import solve_challenge_on_page

CONTENT, INTERSTITIAL, WIDGET, ERROR, BLOCKED = 1, 2, 3, 4, 5
INTERACTIVE, MANAGED = 1, 2
URL = "https://tracker.example/q?key=secret"


class _FastLoop(asyncio.SelectorEventLoop):
    """A loop whose clock jumps to the next timer."""

    def __init__(self) -> None:
        self.now = 0.0
        super().__init__()
        select = self._selector.select

        def jump(timeout: float | None = None) -> list:
            self.now += timeout or 0
            return select(0)

        self._selector.select = jump  # type: ignore[method-assign]

    def time(self) -> float:
        return self.now


class _Page:
    """A page whose state is a function of the time in seconds."""

    def __init__(
        self,
        state: Callable[[float], object],
        kind: int = INTERACTIVE,
        cookie_at: float | None = None,
    ) -> None:
        self.state, self.kind, self.cookie_at = state, kind, cookie_at
        self.reloads: list[float] = []
        self.keys: list[float] = []
        self.title = "Just a moment..."

    async def evaluate(self, expression: str, **_: object) -> object:
        if expression == "document.title":
            return self.title
        if "_cf_chl_opt" not in expression:
            return [0, 0, 0, 0, 0]
        state = self.state(asyncio.get_running_loop().time())
        if isinstance(state, Exception):
            raise state
        return [state, self.kind]

    async def reload(self) -> None:
        self.reloads.append(asyncio.get_running_loop().time())

    async def send(self, command: Any) -> object:
        name = next(command)["method"]
        now = asyncio.get_running_loop().time()
        if name == "Storage.getCookies":
            if self.cookie_at is None or now < self.cookie_at:
                return []
            return [
                SimpleNamespace(
                    name="cf_clearance", value="v", domain=".tracker.example"
                )
            ]
        self.keys.append(now)
        return None


def _wait(page: _Page, *, domain: str | None = None) -> tuple[bool, float, list[str]]:
    """Whether the challenge cleared, after how many seconds, and the messages."""
    messages: list[str] = []

    async def run() -> tuple[bool, float]:
        cleared = await solve_challenge_on_page(
            page,
            URL,
            settle_seconds=0,
            solve_timeout=300,
            domain=domain,
            progress=messages.append,
        )
        return cleared, asyncio.get_running_loop().time()

    with asyncio.Runner(loop_factory=_FastLoop) as runner:
        return *runner.run(run()), messages


def test_a_page_without_a_challenge_is_ready_at_once() -> None:
    cleared, seconds, _ = _wait(_Page(lambda _: CONTENT))

    assert cleared
    assert seconds < 1


def test_the_wait_continues_until_the_cookie_is_there() -> None:
    page = _Page(lambda _: CONTENT, cookie_at=5)

    cleared, seconds, messages = _wait(page, domain="tracker.example")

    assert cleared
    assert 5 <= seconds < 7
    assert messages[-1] == "Challenge cleared"


def test_a_site_without_a_cookie_is_accepted_after_a_short_wait() -> None:
    cleared, seconds, messages = _wait(
        _Page(lambda _: CONTENT), domain="tracker.example"
    )

    assert cleared
    assert 12 <= seconds < 15
    assert messages[-1] == "Challenge cleared (no cookie to cache)"


def test_a_checkbox_is_used_again_after_15_seconds() -> None:
    page = _Page(lambda now: CONTENT if now > 32 else WIDGET)

    cleared, seconds, messages = _wait(page)

    assert cleared
    assert seconds < 60
    assert not page.reloads
    tries = [text for text in messages if text.startswith("Solving")]
    assert len(tries) == 3
    assert page.keys


def test_a_firewall_block_stops_the_wait_at_once() -> None:
    cleared, seconds, messages = _wait(_Page(lambda _: BLOCKED))

    assert not cleared
    assert seconds < 1
    assert "Blocked" in messages[-1]


@pytest.mark.parametrize(("state", "at_most"), [(ERROR, 10), (INTERSTITIAL, 200)])
def test_a_challenge_that_does_not_continue_gets_two_reloads(
    state: int, at_most: int
) -> None:
    page = _Page(lambda _: state)

    cleared, seconds, _ = _wait(page)

    assert not cleared
    assert len(page.reloads) == 2
    assert seconds < at_most


def test_a_challenge_without_a_checkbox_gets_the_full_time() -> None:
    page = _Page(lambda _: INTERSTITIAL, kind=MANAGED)

    cleared, seconds, _ = _wait(page)

    assert not cleared
    assert not page.reloads
    assert seconds >= 300


def test_a_page_that_gives_no_answer_is_not_a_success() -> None:
    cleared, _, _ = _wait(_Page(lambda _: RuntimeError("no answer")))

    assert not cleared


def test_messages_do_not_contain_the_address() -> None:
    _, _, messages = _wait(_Page(lambda _: BLOCKED))

    assert not any("secret" in text for text in messages)
