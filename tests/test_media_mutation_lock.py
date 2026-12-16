from __future__ import annotations

import asyncio
from unittest.mock import patch
from uuid import uuid4

from miramedia.media_mutation_lock import media_lock_key, media_mutation_lock


class FakeConnection:
    def __init__(self, *, acquired: bool = True, fail_unlock: bool = False):
        self.acquired = acquired
        self.fail_unlock = fail_unlock
        self.statements: list[str] = []
        self.invalidated = False
        self.closed = False
        self.isolation_level = None

    async def execution_options(self, **kwargs):
        self.isolation_level = kwargs.get("isolation_level")
        return self

    async def scalar(self, statement, _params):
        sql = str(statement)
        self.statements.append(sql)
        if "try_advisory_lock" in sql:
            return self.acquired
        if self.fail_unlock:
            raise RuntimeError
        return True

    async def invalidate(self):
        self.invalidated = True

    async def close(self):
        self.closed = True


class FakeEngine:
    def __init__(self, connection):
        self.connection = connection

    async def connect(self):
        return self.connection


def test_logical_media_lock_is_stable_and_title_scoped():
    first = uuid4()
    assert media_lock_key("movie", first) == media_lock_key("movie", first)
    assert media_lock_key("movie", first) != media_lock_key("episode", first)
    assert media_lock_key("movie", first) != media_lock_key("movie", uuid4())


def test_busy_media_lock_returns_without_waiting():
    connection = FakeConnection(acquired=False)
    with patch("miramedia.database.engine", FakeEngine(connection)):

        async def run():
            async with media_mutation_lock("movie", uuid4()) as acquired:
                assert acquired is False

        asyncio.run(run())
    assert connection.closed
    assert connection.isolation_level == "AUTOCOMMIT"
    assert not any("advisory_unlock" in sql for sql in connection.statements)


def test_lock_is_released_after_error_and_cancellation():
    for error in (RuntimeError("boom"), asyncio.CancelledError()):
        connection = FakeConnection()
        with patch("miramedia.database.engine", FakeEngine(connection)):

            async def run(error=error):
                async with media_mutation_lock("movie", uuid4()) as acquired:
                    assert acquired
                    raise error

            try:
                asyncio.run(run())
            except (RuntimeError, asyncio.CancelledError):
                pass
        assert any("advisory_unlock" in sql for sql in connection.statements)
        assert connection.closed


def test_uncertain_unlock_invalidates_connection():
    connection = FakeConnection(fail_unlock=True)
    with patch("miramedia.database.engine", FakeEngine(connection)):

        async def run():
            async with media_mutation_lock("movie", uuid4()):
                pass

        asyncio.run(run())
    assert connection.invalidated
    assert connection.closed


class SharedLockConnection(FakeConnection):
    def __init__(self, held):
        super().__init__()
        self.held = held

    async def scalar(self, statement, params):
        sql = str(statement)
        self.statements.append(sql)
        key = params["key"]
        if "try_advisory_lock" in sql:
            if key in self.held:
                return False
            self.held.add(key)
            return True
        if "advisory_unlock" in sql:
            self.held.remove(key)
            return True
        raise AssertionError(sql)


class SharedLockEngine:
    def __init__(self):
        self.held = set()

    async def connect(self):
        return SharedLockConnection(self.held)


def test_prune_and_encode_contend_on_same_title_but_not_other_titles():
    engine = SharedLockEngine()
    movie_id = uuid4()
    other_movie_id = uuid4()
    with patch("miramedia.database.engine", engine):

        async def run():
            async with media_mutation_lock("movie", movie_id) as prune_acquired:
                async with media_mutation_lock("movie", movie_id) as encode_acquired:
                    assert prune_acquired
                    assert not encode_acquired
                async with media_mutation_lock(
                    "movie", other_movie_id
                ) as other_acquired:
                    assert other_acquired

        asyncio.run(run())
    assert not engine.held
