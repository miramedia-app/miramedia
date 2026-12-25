from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.database import Base


class Notification(Base):
    """One message. Each reader has an own receipt."""

    __tablename__ = "notification"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    message: Mapped[str]
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    category: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="library"
    )
    # Null: the message is for administrators.
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE")
    )
    # Set when the message must be sent one time only.
    event_key: Mapped[str | None] = mapped_column(String(200), unique=True)

    __table_args__ = (Index("ix_notification_timestamp", text("timestamp DESC")),)


class NotificationReceipt(Base):
    """The state of one message for one reader. A deleted message has no receipt."""

    __tablename__ = "notification_receipt"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    notification_id: Mapped[UUID] = mapped_column(
        ForeignKey("notification.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    read: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class NotificationMute(Base):
    """A category that a user does not want in the inbox."""

    __tablename__ = "notification_mute"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    category: Mapped[str] = mapped_column(String(16), primary_key=True)
