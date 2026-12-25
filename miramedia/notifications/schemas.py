import typing
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field

from miramedia.core.schemas import ResponseModel

NotificationId = typing.NewType("NotificationId", UUID)


class NotificationCategory(StrEnum):
    library = "library"
    requests = "requests"
    system = "system"


class Notification(ResponseModel):
    id: NotificationId
    read: bool = Field(description="Whether the caller has read the notification")
    message: str
    timestamp: datetime
    category: NotificationCategory


class UnreadCount(ResponseModel):
    unread: int


class NotificationPreferences(BaseModel):
    muted: list[NotificationCategory] = Field(
        description="The categories that do not go to the inbox of the caller"
    )


class MessageNotification(BaseModel):
    """A message for the external providers."""

    message: str
    title: str
