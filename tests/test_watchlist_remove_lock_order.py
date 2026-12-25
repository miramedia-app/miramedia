"""DB-free regression: remove_item must lock the watchlist parent before deleting items."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Delete, Select

from miramedia.watchlists.models import Watchlist, WatchlistItem
from miramedia.watchlists.repository import WatchlistRepository

SEEDED_PARENT_UPDATED_AT = datetime(2020, 6, 15, 12, 0, 0, tzinfo=UTC)


def _uuid_from_clause_value(value: Any) -> UUID:
    if hasattr(value, "value"):
        return UUID(str(value.value))
    return UUID(str(value))


def _where_equalities(statement: Select[Any] | Delete) -> dict[str, UUID]:
    out: dict[str, UUID] = {}
    criteria = getattr(statement, "whereclause", None)
    if criteria is None:
        return out
    for clause in criteria.get_children():
        left = getattr(clause, "left", None)
        right = getattr(clause, "right", None)
        key = getattr(left, "key", None)
        if key is not None and right is not None:
            out[key] = _uuid_from_clause_value(right)
    return out


def _selects_watchlist(statement: Select[Any]) -> bool:
    if not statement.column_descriptions:
        return False
    entity = statement.column_descriptions[0].get("entity")
    if entity is Watchlist:
        return True
    mapper = getattr(entity, "mapper", None)
    return mapper is not None and mapper.class_ is Watchlist


def _has_for_update(statement: Select[Any]) -> bool:
    arg = getattr(statement, "_for_update_arg", None)
    if arg is None:
        return getattr(statement, "_for_update_clause", None) is not None
    return arg is not None and arg is not False


def _is_watchlist_for_update(statement: Any) -> bool:
    return (
        isinstance(statement, Select)
        and _selects_watchlist(statement)
        and _has_for_update(statement)
    )


def _is_watchlist_plain_select(statement: Any) -> bool:
    return (
        isinstance(statement, Select)
        and _selects_watchlist(statement)
        and not _has_for_update(statement)
    )


def _is_item_delete(statement: Any) -> bool:
    return (
        isinstance(statement, Delete)
        and statement.table.name == WatchlistItem.__tablename__
    )


class _FakeScalars:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def first(self) -> Any:
        return self._values[0] if self._values else None


class _FakeResult:
    def __init__(self, *, scalars: list[Any] | None = None, rowcount: int = 0) -> None:
        self._scalars = scalars or []
        self.rowcount = rowcount

    def scalars(self) -> _FakeScalars:
        return _FakeScalars(self._scalars)


class CoordinatedWatchlistSession:
    """Models parent row locks from SELECT ... FOR UPDATE for ordering tests."""

    def __init__(self) -> None:
        self.watchlists: dict[UUID, Watchlist] = {}
        self.items: dict[UUID, WatchlistItem] = {}
        self._parent_locks: dict[UUID, asyncio.Lock] = {}
        self.item_delete_count = 0
        self.commits = 0
        self.rollbacks = 0
        self.on_parent_locked: asyncio.Event | None = None

    def seed_watchlist(
        self,
        *,
        user_id: UUID,
        watchlist_id: UUID,
        item_id: UUID,
        movie_id: UUID,
    ) -> None:
        self.watchlists[watchlist_id] = Watchlist(
            id=watchlist_id,
            user_id=user_id,
            name="List",
            description=None,
            created_at=SEEDED_PARENT_UPDATED_AT,
            updated_at=SEEDED_PARENT_UPDATED_AT,
        )
        self.items[item_id] = WatchlistItem(
            id=item_id,
            watchlist_id=watchlist_id,
            position=0,
            movie_id=movie_id,
            show_id=None,
            episode_id=None,
            created_at=SEEDED_PARENT_UPDATED_AT,
        )

    def _lock_for(self, watchlist_id: UUID) -> asyncio.Lock:
        lock = self._parent_locks.get(watchlist_id)
        if lock is None:
            lock = asyncio.Lock()
            self._parent_locks[watchlist_id] = lock
        return lock

    def _watchlist_row_for_select(self, statement: Select[Any]) -> Watchlist | None:
        keys = _where_equalities(statement)
        watchlist_id = keys.get("id")
        if watchlist_id is None:
            return None
        row = self.watchlists.get(watchlist_id)
        if row is None:
            return None
        user_id = keys.get("user_id")
        if user_id is not None and row.user_id != user_id:
            return None
        return row

    async def execute(self, statement: Any) -> _FakeResult:
        if _is_watchlist_for_update(statement):
            keys = _where_equalities(statement)
            watchlist_id = keys.get("id")
            if watchlist_id is None:
                return _FakeResult()
            row = self._watchlist_row_for_select(statement)
            lock = self._lock_for(watchlist_id)
            await lock.acquire()
            if self.on_parent_locked is not None:
                self.on_parent_locked.set()
            if row is None:
                lock.release()
                return _FakeResult()
            return _FakeResult(scalars=[row])

        if _is_watchlist_plain_select(statement):
            row = self._watchlist_row_for_select(statement)
            return _FakeResult(scalars=[row] if row is not None else [])

        if _is_item_delete(statement):
            self.item_delete_count += 1
            keys = _where_equalities(statement)
            item_id = keys.get("id")
            watchlist_id = keys.get("watchlist_id")
            if item_id is None or watchlist_id is None:
                return _FakeResult(rowcount=0)
            row = self.items.get(item_id)
            if row is None or row.watchlist_id != watchlist_id:
                return _FakeResult(rowcount=0)
            del self.items[item_id]
            return _FakeResult(rowcount=1)

        msg = f"unexpected statement: {statement!r}"
        raise AssertionError(msg)

    async def flush(self) -> None:
        """The service commits, so the parent lock stays."""

    async def commit(self) -> None:
        self.commits += 1
        for lock in self._parent_locks.values():
            if lock.locked():
                lock.release()

    async def rollback(self) -> None:
        self.rollbacks += 1
        for lock in self._parent_locks.values():
            if lock.locked():
                lock.release()


@pytest.mark.anyio
async def test_remove_waits_for_parent_lock_before_deleting_item() -> None:
    user_id = uuid.uuid4()
    watchlist_id = uuid.uuid4()
    item_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    session = CoordinatedWatchlistSession()
    session.on_parent_locked = asyncio.Event()
    session.seed_watchlist(
        user_id=user_id,
        watchlist_id=watchlist_id,
        item_id=item_id,
        movie_id=movie_id,
    )
    repo = WatchlistRepository(session)  # type: ignore[arg-type]
    release_reorder = asyncio.Event()

    async def hold_parent_like_reorder() -> None:
        locked = await repo._lock_watchlist(user_id=user_id, watchlist_id=watchlist_id)
        assert locked is not None
        await release_reorder.wait()
        await session.commit()

    holder = asyncio.create_task(hold_parent_like_reorder())
    await session.on_parent_locked.wait()
    assert session.item_delete_count == 0
    assert item_id in session.items

    remove_task = asyncio.create_task(
        repo.remove_item(user_id=user_id, watchlist_id=watchlist_id, item_id=item_id)
    )
    await asyncio.sleep(0.05)
    assert session.item_delete_count == 0
    assert item_id in session.items

    release_reorder.set()
    removed = await remove_task
    await holder
    assert session.commits == 1

    assert removed is True
    assert session.item_delete_count == 1
    assert item_id not in session.items
    assert session.watchlists[watchlist_id].updated_at > SEEDED_PARENT_UPDATED_AT


@pytest.mark.anyio
async def test_remove_wrong_owner_returns_false_without_deleting() -> None:
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()
    watchlist_id = uuid.uuid4()
    item_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    session = CoordinatedWatchlistSession()
    session.seed_watchlist(
        user_id=owner_id,
        watchlist_id=watchlist_id,
        item_id=item_id,
        movie_id=movie_id,
    )
    repo = WatchlistRepository(session)  # type: ignore[arg-type]

    removed = await repo.remove_item(
        user_id=other_id,
        watchlist_id=watchlist_id,
        item_id=item_id,
    )

    assert removed is False
    assert session.item_delete_count == 0
    assert item_id in session.items
    assert session.commits == 0


@pytest.mark.anyio
async def test_remove_missing_child_rolls_back_and_returns_false() -> None:
    user_id = uuid.uuid4()
    watchlist_id = uuid.uuid4()
    item_id = uuid.uuid4()
    movie_id = uuid.uuid4()
    session = CoordinatedWatchlistSession()
    session.seed_watchlist(
        user_id=user_id,
        watchlist_id=watchlist_id,
        item_id=item_id,
        movie_id=movie_id,
    )
    repo = WatchlistRepository(session)  # type: ignore[arg-type]

    removed = await repo.remove_item(
        user_id=user_id,
        watchlist_id=watchlist_id,
        item_id=uuid.uuid4(),
    )

    assert removed is False
    assert session.rollbacks == 1
    assert item_id in session.items
