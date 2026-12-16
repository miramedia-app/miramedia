"""Bounded async offload for password hashing and verification."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Coroutine
from typing import Any, Self

import anyio
import bcrypt
import pytest
from fastapi.security import OAuth2PasswordRequestForm

from miramedia.auth.db import User
from miramedia.auth.passwords import (
    PasswordHasher,
    _password_work_limiter,
    hash_password,
)
from miramedia.auth.users import UserManager
from tests.fakes.auth import MemoryUserDatabase


async def _run_pending_cancellation_turns(*, turns: int = 20) -> None:
    for _ in range(turns):
        await asyncio.sleep(0)


# Controller watchdog so a regression fails instead of hanging; not a timing check.
_DEADLINE_S = 30.0


async def _bounded[T](awaitable: Awaitable[T]) -> T:
    async with asyncio.timeout(_DEADLINE_S):
        return await awaitable


def _limiter_stats() -> Any:
    return _password_work_limiter().statistics()


class _PhysicalWorkTracker:
    """Counts in-flight physical work; blocks until release is set.

    On exit it releases every worker and settles the tasks it spawned.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.in_flight = 0
        self.peak = 0
        self._release = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._target: int | None = None
        self._ready: asyncio.Event | None = None
        self._tasks: list[asyncio.Task[Any]] = []

    async def __aenter__(self) -> Self:
        self._loop = asyncio.get_running_loop()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self.release_all()
        if self._tasks:
            await asyncio.wait(self._tasks, timeout=_DEADLINE_S)

    def spawn[T](self, coro: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.create_task(coro)
        self._tasks.append(task)
        return task

    def release_all(self) -> None:
        self._release.set()

    async def wait_until_in_flight(self, count: int) -> None:
        if self.in_flight >= count:
            return
        self._target = count
        self._ready = asyncio.Event()
        if self.in_flight >= count:
            return
        await _bounded(self._ready.wait())

    def _entered(self) -> None:
        with self._lock:
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)
            n = self.in_flight
        if (
            self._loop is not None
            and self._ready is not None
            and self._target is not None
            and n >= self._target
        ):
            self._loop.call_soon_threadsafe(self._ready.set)

    def _exited(self) -> None:
        with self._lock:
            self.in_flight -= 1

    def physical_work(self) -> None:
        self._entered()
        try:
            # No deadline here: the controller releases on exit, and its
            # watchdog is the only deadline that fails a test.
            self._release.wait()
        finally:
            self._exited()


class _BarrierHasher:
    def __init__(self, tracker: _PhysicalWorkTracker) -> None:
        self._tracker = tracker

    def hash(self, password: str) -> str:
        self._tracker.physical_work()
        return f"hashed:{password}"

    def verify_and_update(
        self, plain_password: str, hashed_password: str
    ) -> tuple[bool, str | None]:
        self._tracker.physical_work()
        if plain_password == "rehash-me":
            return True, "argon2id-upgraded"
        return plain_password == hashed_password, None

    def generate(self) -> str:
        return "generated-secret"


@pytest.mark.anyio
async def test_unrelated_coroutine_runs_while_hash_blocks() -> None:
    async with _PhysicalWorkTracker() as tracker:
        hasher = _BarrierHasher(tracker)
        progressed = asyncio.Event()

        async def slow_hash() -> str:
            return await hash_password(hasher, "blocked")  # type: ignore[arg-type]

        async def marker() -> None:
            progressed.set()

        hash_task = tracker.spawn(slow_hash())
        await tracker.wait_until_in_flight(1)
        marker_task = tracker.spawn(marker())
        await _bounded(marker_task)
        assert progressed.is_set()
        tracker.release_all()
        await _bounded(hash_task)


@pytest.mark.anyio
async def test_at_most_two_physical_jobs_with_three_callers() -> None:
    async with _PhysicalWorkTracker() as tracker:
        hasher = _BarrierHasher(tracker)

        async def one_hash(label: str) -> str:
            return await hash_password(hasher, label)  # type: ignore[arg-type]

        tasks = [tracker.spawn(one_hash(f"job-{i}")) for i in range(3)]
        await tracker.wait_until_in_flight(2)
        assert tracker.in_flight == 2
        assert tracker.peak == 2
        tracker.release_all()
        await _bounded(asyncio.gather(*tasks))
        assert tracker.peak == 2


@pytest.mark.anyio
async def test_asyncio_task_cancel_keeps_capacity_until_worker_returns() -> None:
    async with _PhysicalWorkTracker() as tracker:
        hasher = _BarrierHasher(tracker)

        first = tracker.spawn(hash_password(hasher, "one"))  # type: ignore[arg-type]
        second = tracker.spawn(hash_password(hasher, "two"))  # type: ignore[arg-type]
        await tracker.wait_until_in_flight(2)
        blocked = tracker.spawn(hash_password(hasher, "three"))  # type: ignore[arg-type]
        first.cancel()
        await _run_pending_cancellation_turns()
        stats = _limiter_stats()
        assert not first.done()
        assert stats.borrowed_tokens == 2
        assert stats.tasks_waiting == 1
        assert tracker.in_flight == 2
        assert tracker.peak == 2
        tracker.release_all()
        with pytest.raises(asyncio.CancelledError):
            await _bounded(first)
        await _bounded(second)
        await _bounded(blocked)
        assert tracker.peak == 2


@pytest.mark.anyio
async def test_repeated_asyncio_cancel_does_not_admit_third_job() -> None:
    async with _PhysicalWorkTracker() as tracker:
        hasher = _BarrierHasher(tracker)

        first = tracker.spawn(hash_password(hasher, "one"))  # type: ignore[arg-type]
        second = tracker.spawn(hash_password(hasher, "two"))  # type: ignore[arg-type]
        await tracker.wait_until_in_flight(2)
        third = tracker.spawn(hash_password(hasher, "three"))  # type: ignore[arg-type]
        for _ in range(4):
            first.cancel()
            await _run_pending_cancellation_turns()
        stats = _limiter_stats()
        assert not first.done()
        assert stats.borrowed_tokens == 2
        assert stats.tasks_waiting == 1
        assert tracker.in_flight == 2
        assert tracker.peak == 2
        tracker.release_all()
        with pytest.raises(asyncio.CancelledError):
            await _bounded(first)
        await _bounded(second)
        await _bounded(third)
        assert tracker.peak == 2


@pytest.mark.anyio
async def test_anyio_cancel_scope_does_not_admit_third_job() -> None:
    async with _PhysicalWorkTracker() as tracker:
        hasher = _BarrierHasher(tracker)
        holder_scope: anyio.CancelScope | None = None

        async def hash_under_anyio_scope() -> str | None:
            nonlocal holder_scope
            with anyio.CancelScope() as scope:
                holder_scope = scope
                return await hash_password(hasher, "one")  # type: ignore[arg-type]
            return None

        first = tracker.spawn(hash_under_anyio_scope())
        second = tracker.spawn(hash_password(hasher, "two"))  # type: ignore[arg-type]
        await tracker.wait_until_in_flight(2)
        third = tracker.spawn(hash_password(hasher, "three"))  # type: ignore[arg-type]
        assert holder_scope is not None
        holder_scope.cancel()
        await _run_pending_cancellation_turns()
        stats = _limiter_stats()
        assert not first.done()
        assert stats.borrowed_tokens == 2
        assert stats.tasks_waiting == 1
        assert tracker.in_flight == 2
        assert tracker.peak == 2
        tracker.release_all()
        assert await first is None
        assert holder_scope.cancelled_caught
        await _bounded(second)
        await _bounded(third)
        assert tracker.peak == 2


class _ExplodingHasher:
    def __init__(self, tracker: _PhysicalWorkTracker) -> None:
        self._tracker = tracker
        self.calls = 0

    def hash(self, password: str) -> str:  # noqa: ARG002
        self.calls += 1
        if self.calls == 1:
            self._tracker.physical_work()
            msg = "hash failed"
            raise ValueError(msg)
        self._tracker.physical_work()
        return "recovered"

    def verify_and_update(
        self, _plain_password: str, _hashed_password: str
    ) -> tuple[bool, str | None]:
        return True, None

    def generate(self) -> str:
        return "gen"


@pytest.mark.anyio
async def test_worker_exception_propagates_and_slot_is_reusable() -> None:
    async with _PhysicalWorkTracker() as tracker:
        tracker.release_all()
        hasher = _ExplodingHasher(tracker)

        with pytest.raises(ValueError, match="hash failed"):
            await _bounded(hash_password(hasher, "boom"))  # type: ignore[arg-type]
        result = await _bounded(hash_password(hasher, "ok"))  # type: ignore[arg-type]
        assert result == "recovered"
        assert hasher.calls == 2


def test_two_sequential_asyncio_loops_each_hash() -> None:
    hasher = PasswordHasher()

    async def once() -> str:
        return await _bounded(hash_password(hasher, "loop-password"))

    first = asyncio.run(once())
    second = asyncio.run(once())
    assert first.startswith("$argon2id$")
    assert second.startswith("$argon2id$")


class _CountingHasher(PasswordHasher):
    def __init__(self) -> None:
        super().__init__()
        self.dummy_hashes = 0

    def hash(self, password: str) -> str:
        self.dummy_hashes += 1
        return super().hash(password)


@pytest.mark.anyio
async def test_unknown_email_still_hashes_dummy_password() -> None:
    hasher = _CountingHasher()
    manager = UserManager(MemoryUserDatabase(), password_helper=hasher)

    class _Creds:
        username = "missing@example.com"
        password = "secret-pass-1"

    user = await _bounded(manager.authenticate(_Creds()))  # type: ignore[arg-type]
    assert user is None
    assert hasher.dummy_hashes == 1


@pytest.mark.anyio
async def test_legacy_rehash_persisted_after_successful_authenticate() -> None:
    legacy = bcrypt.hashpw(b"login-pass", bcrypt.gensalt(rounds=4)).decode()
    db = MemoryUserDatabase()
    stored = db.add_local_user(email="rehash@example.com", hashed_password=legacy)
    manager = UserManager(db)

    creds = OAuth2PasswordRequestForm(
        username="rehash@example.com", password="login-pass"
    )
    user = await _bounded(manager.authenticate(creds))

    assert user is not None
    assert stored.hashed_password.startswith("$argon2id$")


class _SpyDatabase(MemoryUserDatabase):
    def __init__(self) -> None:
        super().__init__()
        self.rehash_updates = 0

    async def update(self, user: User, update_dict: dict[str, Any]) -> User:
        if "hashed_password" in update_dict:
            self.rehash_updates += 1
        return await super().update(user, update_dict)


@pytest.mark.anyio
async def test_cancelled_authenticate_does_not_persist_rehash() -> None:
    async with _PhysicalWorkTracker() as tracker:
        hasher = _BarrierHasher(tracker)
        db = _SpyDatabase()
        db.add_local_user(email="hold@example.com", hashed_password="stored")
        manager = UserManager(db, password_helper=hasher)  # type: ignore[arg-type]

        class _Creds:
            username = "hold@example.com"
            password = "rehash-me"

        auth = tracker.spawn(manager.authenticate(_Creds()))  # type: ignore[arg-type]
        await tracker.wait_until_in_flight(1)
        auth.cancel()
        tracker.release_all()
        with pytest.raises(asyncio.CancelledError):
            await _bounded(auth)
        assert db.rehash_updates == 0
