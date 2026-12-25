"""PostgreSQL checks for the notification inbox of each user."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import func, select, update

from miramedia.auth.db import User
from miramedia.exceptions import NotFoundError
from miramedia.notifications.models import Notification, NotificationReceipt
from miramedia.notifications.repository import REPEAT_WINDOW, NotificationRepository
from miramedia.notifications.schemas import NotificationCategory
from miramedia.requests.notices import tell_requester
from miramedia.requests.schemas import RequestStatus

pytestmark = pytest.mark.integration

LIBRARY = NotificationCategory.library
REQUESTS = NotificationCategory.requests


async def _user(db, *, superuser: bool = False, active: bool = True) -> User:
    user_id = uuid.uuid4()
    user = User(
        id=user_id,
        email=f"{user_id.hex}@test.local",
        hashed_password="x",
        is_active=active,
        is_superuser=superuser,
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    return user


async def _messages(repo: NotificationRepository, user: User) -> list[str]:
    rows, total = await repo.list_notifications(
        user, unread_only=False, limit=100, offset=0
    )
    assert total == len(rows)
    return [row.message for row in rows]


def test_each_user_has_an_own_inbox(make_session, run_async) -> None:
    async def run() -> None:
        db = make_session()
        repo = NotificationRepository(db)
        admin_a = await _user(db, superuser=True)
        admin_b = await _user(db, superuser=True)
        await _user(db, superuser=True, active=False)
        viewer = await _user(db)
        other = await _user(db)

        await repo.save("for administrators", category=LIBRARY)
        await repo.save("for the viewer", category=REQUESTS, user_id=viewer.id)

        assert await _messages(repo, admin_a) == ["for administrators"]
        assert await _messages(repo, viewer) == ["for the viewer"]
        assert await _messages(repo, other) == []
        assert await db.scalar(select(func.count(NotificationReceipt.user_id))) == 3

        # The state of one administrator does not change the inbox of another.
        rows, _ = await repo.list_notifications(
            admin_a, unread_only=False, limit=1, offset=0
        )
        nid = rows[0].id
        await repo.set_read(nid, admin_a, read=True)
        assert await repo.count_unread(admin_a) == 0
        assert await repo.count_unread(admin_b) == 1
        await repo.delete_notification(nid, admin_a)
        assert await _messages(repo, admin_a) == []
        assert await _messages(repo, admin_b) == ["for administrators"]

        for call in (
            repo.get_notification(nid, viewer),
            repo.set_read(nid, viewer, read=True),
            repo.delete_notification(nid, viewer),
        ):
            with pytest.raises(NotFoundError):
                await call

        # Without the role, the messages for administrators are not visible.
        admin_b.is_superuser = False
        await db.commit()
        assert await _messages(repo, admin_b) == []
        assert await repo.count_unread(admin_b) == 0

    run_async(run())


def test_muted_repeated_and_single_messages(make_session, run_async) -> None:
    async def run() -> None:
        db = make_session()
        repo = NotificationRepository(db)
        admin = await _user(db, superuser=True)
        await repo.set_muted(admin.id, {LIBRARY})
        assert await repo.get_muted(admin.id) == [LIBRARY]
        await repo.save("muted", category=LIBRARY)
        assert await _messages(repo, admin) == []
        await repo.set_muted(admin.id, set())

        for _ in range(3):
            assert await repo.save("again", category=LIBRARY) is True
        assert await _messages(repo, admin) == ["again"]
        await db.execute(
            update(Notification).values(
                timestamp=datetime.now(UTC) - REPEAT_WINDOW - timedelta(minutes=1)
            )
        )
        await db.commit()
        await repo.save("again", category=LIBRARY)
        assert await _messages(repo, admin) == ["again", "again"]

        key = "update:9.9.9"
        # The key is also stored when the inbox is off.
        assert await repo.save("u", category=LIBRARY, event_key=key, inbox=False)
        assert not await repo.save("u2", category=LIBRARY, event_key=key)
        assert await _messages(repo, admin) == ["again", "again"]

        await repo.mark_all_read(admin)
        assert await repo.count_unread(admin) == 0

    run_async(run())


def test_retention_keeps_a_message_that_someone_has_unread(
    make_session, run_async
) -> None:
    async def run() -> None:
        db = make_session()
        repo = NotificationRepository(db)
        reader = await _user(db, superuser=True)
        late = await _user(db, superuser=True)
        await repo.save("old", category=LIBRARY)
        await repo.mark_all_read(reader)
        future = datetime.now(UTC) + timedelta(days=1)
        assert await repo.delete_read_older_than(future) == 0
        await repo.mark_all_read(late)
        assert await repo.delete_read_older_than(future) == 1
        assert await _messages(repo, reader) == []

    run_async(run())


def test_the_owner_of_a_request_gets_the_decision(make_session, run_async) -> None:
    async def run() -> None:
        db = make_session()
        repo = NotificationRepository(db)
        viewer = await _user(db)
        await _user(db, superuser=True)
        request = MagicMock(
            title="Metropolis", status=RequestStatus.rejected, requested_by_id=viewer.id
        )
        await tell_requester(db, request)
        request.requested_by_id = None
        await tell_requester(db, request)
        assert await _messages(repo, viewer) == [
            "Request rejected: Metropolis was rejected."
        ]
        assert await db.scalar(select(func.count(Notification.id))) == 1

    run_async(run())
