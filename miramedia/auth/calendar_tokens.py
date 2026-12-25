"""Secrets of private calendar links.

Calendar apps poll a URL and cannot log in, so the URL has the secret. A secret
with the prefix ``mmcal_`` opens only the calendar feed: no authentication
backend knows it, and it never becomes a session. Only its hash is stored.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, String, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.auth.api_tokens import (
    _LAST_USED_WRITE_INTERVAL_S,
    TOKEN_BYTES,
    hash_token,
)
from miramedia.auth.db import User
from miramedia.database import Base
from miramedia.exceptions import ConflictError, NotFoundError

CALENDAR_TOKEN_PREFIX = "mmcal_"  # noqa: S105 -- public prefix, not a secret
MAX_LINKS_PER_USER = 20


class CalendarFeedToken(Base):
    __tablename__ = "calendar_feed_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(length=120))
    token_hash: Mapped[str] = mapped_column(String(length=64), unique=True)
    preview: Mapped[str] = mapped_column(String(length=16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def _new_secret() -> str:
    return f"{CALENDAR_TOKEN_PREFIX}{secrets.token_urlsafe(TOKEN_BYTES)}"


async def list_calendar_links(
    db: AsyncSession, user_id: uuid.UUID
) -> Sequence[CalendarFeedToken]:
    rows = await db.scalars(
        select(CalendarFeedToken)
        .where(CalendarFeedToken.user_id == user_id)
        .order_by(CalendarFeedToken.created_at.desc(), CalendarFeedToken.id)
    )
    return rows.all()


async def create_calendar_link(
    db: AsyncSession, user_id: uuid.UUID, name: str, expires_at: datetime | None
) -> tuple[CalendarFeedToken, str]:
    """The new row and its secret. Nobody can read the secret again."""
    # The lock on the user row makes parallel requests keep the limit.
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    count = await db.scalar(
        select(func.count())
        .select_from(CalendarFeedToken)
        .where(CalendarFeedToken.user_id == user_id)
    )
    if (count or 0) >= MAX_LINKS_PER_USER:
        msg = f"You can have at most {MAX_LINKS_PER_USER} calendar links"
        raise ConflictError(msg)
    secret = _new_secret()
    row = CalendarFeedToken(
        user_id=user_id,
        name=name,
        token_hash=hash_token(secret),
        preview=secret[-4:],
        expires_at=expires_at,
    )
    db.add(row)
    await db.flush()
    return row, secret


async def _own_link(
    db: AsyncSession, user_id: uuid.UUID, link_id: uuid.UUID
) -> CalendarFeedToken:
    row = await db.scalar(
        select(CalendarFeedToken)
        .where(CalendarFeedToken.id == link_id, CalendarFeedToken.user_id == user_id)
        .with_for_update()
    )
    if row is None:
        msg = "Calendar link not found"
        raise NotFoundError(msg)
    return row


async def rotate_calendar_link(
    db: AsyncSession, user_id: uuid.UUID, link_id: uuid.UUID
) -> tuple[CalendarFeedToken, str]:
    """Give the link a new secret. The old address stops at once."""
    row = await _own_link(db, user_id, link_id)
    secret = _new_secret()
    row.token_hash = hash_token(secret)
    row.preview = secret[-4:]
    row.last_used_at = None
    await db.flush()
    return row, secret


async def delete_calendar_link(
    db: AsyncSession, user_id: uuid.UUID, link_id: uuid.UUID
) -> None:
    await db.delete(await _own_link(db, user_id, link_id))


async def find_calendar_link(
    db: AsyncSession, secret: str
) -> tuple[uuid.UUID, User] | None:
    """The id and the user of a link that can open the feed now, else ``None``."""
    if not secret.startswith(CALENDAR_TOKEN_PREFIX):
        return None
    now = datetime.now(UTC)
    row = (
        await db.execute(
            select(CalendarFeedToken.id, CalendarFeedToken.last_used_at, User)
            .join(User, CalendarFeedToken.user_id == User.id)
            .where(
                CalendarFeedToken.token_hash == hash_token(secret),
                or_(
                    CalendarFeedToken.expires_at.is_(None),
                    CalendarFeedToken.expires_at > now,
                ),
                User.is_active.is_(True),
                User.is_verified.is_(True),
            )
        )
    ).first()
    if row is None:
        return None
    link_id, last_used_at, user = row
    if (
        last_used_at is None
        or (now - last_used_at).total_seconds() >= _LAST_USED_WRITE_INTERVAL_S
    ):
        await db.execute(
            update(CalendarFeedToken)
            .where(CalendarFeedToken.id == link_id)
            .values(last_used_at=now)
        )
    return link_id, user
