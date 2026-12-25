import asyncio
import logging
from uuid import UUID

from miramedia.auth.db import User
from miramedia.config import MiraMediaConfig
from miramedia.events.bus import Event, get_event_bus
from miramedia.notifications.delivery_health import delivery_health_loop
from miramedia.notifications.manager import notification_manager
from miramedia.notifications.repository import NotificationRepository
from miramedia.notifications.schemas import (
    Notification,
    NotificationCategory,
    NotificationId,
    NotificationPreferences,
)

log = logging.getLogger(__name__)


def _publish_inbox_change() -> None:
    # Each client reads its own inbox again, so the event has no content.
    get_event_bus().publish(Event(type="notification.updated"))


class NotificationService:
    def __init__(self, notification_repository: NotificationRepository) -> None:
        self.notification_repository = notification_repository
        self.notification_manager = notification_manager

    async def list_notifications(
        self, user: User, *, unread_only: bool = False, limit: int, offset: int
    ) -> tuple[list[Notification], int]:
        return await self.notification_repository.list_notifications(
            user, unread_only=unread_only, limit=limit, offset=offset
        )

    async def count_unread(self, user: User) -> int:
        return await self.notification_repository.count_unread(user)

    async def get_notification(self, nid: NotificationId, user: User) -> Notification:
        return await self.notification_repository.get_notification(nid, user)

    async def set_read(self, nid: NotificationId, user: User, *, read: bool) -> None:
        await self.notification_repository.set_read(nid, user, read=read)
        _publish_inbox_change()

    async def mark_all_read(self, user: User) -> None:
        await self.notification_repository.mark_all_read(user)
        _publish_inbox_change()

    async def delete_notification(self, nid: NotificationId, user: User) -> None:
        await self.notification_repository.delete_notification(nid, user)
        _publish_inbox_change()

    async def get_preferences(self, user: User) -> NotificationPreferences:
        return NotificationPreferences(
            muted=await self.notification_repository.get_muted(user.id)
        )

    async def set_preferences(
        self, user: User, preferences: NotificationPreferences
    ) -> NotificationPreferences:
        await self.notification_repository.set_muted(user.id, set(preferences.muted))
        return await self.get_preferences(user)

    async def notify_user(
        self,
        user_id: UUID,
        title: str,
        message: str,
        *,
        category: NotificationCategory = NotificationCategory.requests,
    ) -> None:
        """Write to the inbox of one user.

        The external providers belong to the administrator, so they get nothing.
        """
        if not MiraMediaConfig().notifications.native.enabled:
            return
        await self.notification_repository.save(
            f"{title}: {message}", category=category, user_id=user_id
        )
        _publish_inbox_change()

    async def send_notification_to_all_providers(
        self,
        title: str,
        message: str,
        *,
        category: NotificationCategory = NotificationCategory.library,
        event_key: str | None = None,
    ) -> None:
        """Tell the administrators: in the inbox, then through each provider.

        A message with an ``event_key`` that was sent before is not sent again.
        """
        from miramedia.database import release_session_before_external_io

        inbox = MiraMediaConfig().notifications.native.enabled
        new = await self.notification_repository.save(
            f"{title}: {message}", category=category, event_key=event_key, inbox=inbox
        )
        if not new:
            return
        if inbox:
            _publish_inbox_change()
        # A slow provider must not hold the database connection.
        await release_session_before_external_io(self.notification_repository.db)
        await asyncio.to_thread(
            self.notification_manager.send_notification, title, message
        )


async def notify_administrators(
    title: str,
    message: str,
    *,
    category: NotificationCategory = NotificationCategory.system,
    event_key: str | None = None,
) -> None:
    """Send a message from a job. A failure goes to the log only.

    Without a database, the external providers get the message all the same.
    """
    from miramedia.database import background_session

    try:
        async with background_session() as db:
            await NotificationService(
                NotificationRepository(db)
            ).send_notification_to_all_providers(
                title, message, category=category, event_key=event_key
            )
    except Exception as exc:  # noqa: BLE001
        # The text of the error can contain an address with a secret.
        log.warning(
            "The notification %r is not in the inbox: %s", title, type(exc).__name__
        )
        try:
            await asyncio.to_thread(
                notification_manager.send_notification, title, message
            )
        except Exception as send_exc:  # noqa: BLE001
            log.warning(
                "The notification %r could not be sent: %s",
                title,
                type(send_exc).__name__,
            )


def notify_administrators_from_thread(title: str, message: str) -> None:
    """Send a system message from code that is not async. Do not wait for it."""
    loop = delivery_health_loop()
    if loop is None:
        notification_manager.send_notification(title, message)
        return
    asyncio.run_coroutine_threadsafe(notify_administrators(title, message), loop)
