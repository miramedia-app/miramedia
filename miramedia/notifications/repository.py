import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Select, delete, exists, func, insert, literal, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.auth.db import User
from miramedia.exceptions import NotFoundError
from miramedia.notifications.models import (
    Notification,
    NotificationMute,
    NotificationReceipt,
)
from miramedia.notifications.schemas import (
    Notification as NotificationSchema,
)
from miramedia.notifications.schemas import (
    NotificationCategory,
    NotificationId,
)

# A failure that repeats gives one inbox row in this time.
REPEAT_WINDOW = timedelta(minutes=15)


class NotificationRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    @staticmethod
    def _visible_to(user: User) -> Select:
        """The receipts of the user. A message for administrators needs the role."""
        stmt = (
            select(Notification, NotificationReceipt.read)
            .join(
                NotificationReceipt,
                NotificationReceipt.notification_id == Notification.id,
            )
            .where(NotificationReceipt.user_id == user.id)
        )
        if user.is_superuser:
            return stmt
        return stmt.where(Notification.user_id == user.id)

    async def list_notifications(
        self, user: User, *, unread_only: bool, limit: int, offset: int
    ) -> tuple[list[NotificationSchema], int]:
        stmt = self._visible_to(user)
        if unread_only:
            stmt = stmt.where(NotificationReceipt.read.is_(False))
        total = await self.db.scalar(
            stmt.with_only_columns(func.count(), maintain_column_froms=True)
        )
        rows = await self.db.execute(
            stmt.order_by(Notification.timestamp.desc(), Notification.id)
            .offset(offset)
            .limit(limit)
        )
        return [_to_schema(row, read) for row, read in rows], total or 0

    async def count_unread(self, user: User) -> int:
        stmt = self._visible_to(user).where(NotificationReceipt.read.is_(False))
        return (
            await self.db.scalar(
                stmt.with_only_columns(func.count(), maintain_column_froms=True)
            )
            or 0
        )

    async def get_notification(
        self, nid: NotificationId, user: User
    ) -> NotificationSchema:
        row = (
            await self.db.execute(self._visible_to(user).where(Notification.id == nid))
        ).first()
        if row is None:
            raise _not_found(nid)
        return _to_schema(*row)

    async def set_read(self, nid: NotificationId, user: User, *, read: bool) -> None:
        await self.get_notification(nid, user)
        await self.db.execute(
            update(NotificationReceipt)
            .where(
                NotificationReceipt.user_id == user.id,
                NotificationReceipt.notification_id == nid,
            )
            .values(read=read)
        )
        await self.db.commit()

    async def mark_all_read(self, user: User) -> None:
        await self.db.execute(
            update(NotificationReceipt)
            .where(
                NotificationReceipt.user_id == user.id,
                NotificationReceipt.read.is_(False),
            )
            .values(read=True)
        )
        await self.db.commit()

    async def delete_notification(self, nid: NotificationId, user: User) -> None:
        """Remove the message from the inbox of the user only."""
        await self.get_notification(nid, user)
        await self.db.execute(
            delete(NotificationReceipt).where(
                NotificationReceipt.user_id == user.id,
                NotificationReceipt.notification_id == nid,
            )
        )
        await self.db.commit()

    async def save(
        self,
        message: str,
        *,
        category: NotificationCategory,
        user_id: UUID | None = None,
        event_key: str | None = None,
        inbox: bool = True,
    ) -> bool:
        """Store a message for its readers. Return False when ``event_key`` exists.

        Without ``user_id``, the readers are the active administrators.
        """
        now = datetime.now(UTC)
        if event_key is None:
            if not inbox:
                return True
            repeated = await self.db.scalar(
                select(
                    exists().where(
                        Notification.message == message,
                        Notification.user_id.is_not_distinct_from(user_id),
                        Notification.timestamp > now - REPEAT_WINDOW,
                    )
                )
            )
            if repeated:
                return True
        nid = await self.db.scalar(
            postgresql.insert(Notification)
            .values(
                id=uuid.uuid4(),
                message=message,
                timestamp=now,
                category=category,
                user_id=user_id,
                event_key=event_key,
            )
            .on_conflict_do_nothing(index_elements=[Notification.event_key])
            .returning(Notification.id)
        )
        if nid is None:
            await self.db.commit()
            return False
        if inbox:
            readers = select(User.id, literal(nid, Notification.id.type)).where(
                User.is_active.is_(True),
                User.id == user_id if user_id else User.is_superuser.is_(True),
                ~exists().where(
                    NotificationMute.user_id == User.id,
                    NotificationMute.category == category,
                ),
            )
            await self.db.execute(
                insert(NotificationReceipt).from_select(
                    ["user_id", "notification_id"], readers
                )
            )
        await self.db.commit()
        return True

    async def get_muted(self, user_id: UUID) -> list[NotificationCategory]:
        rows = await self.db.scalars(
            select(NotificationMute.category)
            .where(NotificationMute.user_id == user_id)
            .order_by(NotificationMute.category)
        )
        return [NotificationCategory(value) for value in rows]

    async def set_muted(self, user_id: UUID, muted: set[NotificationCategory]) -> None:
        await self.db.execute(
            delete(NotificationMute).where(NotificationMute.user_id == user_id)
        )
        if muted:
            await self.db.execute(
                postgresql.insert(NotificationMute)
                .values([{"user_id": user_id, "category": value} for value in muted])
                .on_conflict_do_nothing()
            )
        await self.db.commit()

    async def delete_read_older_than(self, cutoff: datetime) -> int:
        """Delete old messages that no reader has as unread. Return the number."""
        result = await self.db.execute(
            delete(Notification).where(
                Notification.timestamp < cutoff,
                ~exists().where(
                    NotificationReceipt.notification_id == Notification.id,
                    NotificationReceipt.read.is_(False),
                ),
            )
        )
        await self.db.commit()
        return int(result.rowcount or 0)


def _to_schema(row: Notification, read: bool) -> NotificationSchema:
    return NotificationSchema(
        id=NotificationId(row.id),
        read=read,
        message=row.message,
        timestamp=row.timestamp,
        category=NotificationCategory(row.category),
    )


def _not_found(nid: NotificationId) -> NotFoundError:
    return NotFoundError(f"Notification with id {nid} not found.")
