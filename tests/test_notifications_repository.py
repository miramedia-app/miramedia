"""DB-free tests for the inbox repository and the sending service.

The queries have PostgreSQL tests in ``integration/test_notification_inbox.py``.
"""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from miramedia.exceptions import NotFoundError
from miramedia.notifications.repository import NotificationRepository
from miramedia.notifications.schemas import NotificationId
from miramedia.notifications.service import NotificationService, notify_administrators


@pytest.mark.parametrize("change", ["read", "unread", "delete"])
def test_a_message_that_is_not_visible_does_not_change(change: str) -> None:
    nid = NotificationId(uuid.uuid4())
    db = AsyncMock()
    db.execute.return_value = MagicMock(first=MagicMock(return_value=None))
    repo = NotificationRepository(db)
    user = MagicMock(id=uuid.uuid4(), is_superuser=True)
    call = (
        repo.delete_notification(nid, user)
        if change == "delete"
        else repo.set_read(nid, user, read=change == "read")
    )
    with pytest.raises(NotFoundError, match=str(nid)):
        asyncio.run(call)
    db.execute.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("new", [True, False])
def test_a_message_with_a_known_key_is_not_sent_again(new: bool) -> None:
    service = NotificationService(MagicMock(save=AsyncMock(return_value=new)))
    service.notification_manager = MagicMock()
    with patch(
        "miramedia.database.release_session_before_external_io", new=AsyncMock()
    ):
        asyncio.run(
            service.send_notification_to_all_providers("t", "m", event_key="update:1")
        )
    assert service.notification_manager.send_notification.called is new


def test_a_message_goes_to_the_providers_without_a_database() -> None:
    with (
        patch("miramedia.database.SessionLocalBackground", None),
        patch(
            "miramedia.notifications.manager.notification_manager.send_notification"
        ) as send,
    ):
        asyncio.run(notify_administrators("Disk full", "No space"))
    send.assert_called_once_with("Disk full", "No space")
