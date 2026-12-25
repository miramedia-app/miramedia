"""Trakt accounts that users connected."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Text, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.auth.db import User
from miramedia.database import Base
from miramedia.viewing_sync.trakt.client import (
    TraktAccountLostError,
    TraktClient,
    TraktTokens,
)

log = logging.getLogger(__name__)
_REFRESH_BEFORE = timedelta(days=1)
_RESERVED_FOR = timedelta(minutes=10)


class TraktAccount(Base):
    __tablename__ = "trakt_account"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    # Trakt needs the real tokens, so a hash is not possible. After Trakt ended
    # the connection, both are empty and the user must connect again.
    access_token: Mapped[str] = mapped_column(Text)
    refresh_token: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    connected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


async def save_account(db: AsyncSession, user_id: UUID, tokens: TraktTokens) -> None:
    values = {
        "access_token": tokens.access_token,
        "refresh_token": tokens.refresh_token,
        "expires_at": tokens.expires_at,
        "connected_at": datetime.now(UTC),
    }
    await db.execute(
        insert(TraktAccount)
        .values(user_id=user_id, **values)
        .on_conflict_do_update(index_elements=[TraktAccount.user_id], set_=values)
    )


async def _refresh(db: AsyncSession, user_id: UUID, client_id: str) -> None:
    now = datetime.now(UTC)
    # Each refresh token works one time. The later expiry date reserves it for this
    # run, also after a crash, and no transaction is open during the request.
    refresh_token = await db.scalar(
        update(TraktAccount)
        .where(
            TraktAccount.user_id == user_id,
            TraktAccount.refresh_token != "",
            TraktAccount.expires_at <= now + _REFRESH_BEFORE,
        )
        .values(expires_at=now + _REFRESH_BEFORE + _RESERVED_FOR)
        .returning(TraktAccount.refresh_token)
    )
    await db.commit()
    if refresh_token is None:
        return

    def refresh() -> TraktTokens:
        with TraktClient(client_id) as client:
            return client.refresh(refresh_token)

    try:
        tokens = await asyncio.to_thread(refresh)
    except TraktAccountLostError:
        tokens = TraktTokens(access_token="", refresh_token="", expires_at=now)
    # The user can connect a different account at the same time.
    await db.execute(
        update(TraktAccount)
        .where(
            TraktAccount.user_id == user_id,
            TraktAccount.refresh_token == refresh_token,
        )
        .values(
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            expires_at=tokens.expires_at,
        )
    )
    await db.commit()


async def usable_tokens(db: AsyncSession, client_id: str) -> dict[UUID, str]:
    """Return the access token of each connected user, after a refresh."""
    due = datetime.now(UTC) + _REFRESH_BEFORE
    old = await db.scalars(
        select(TraktAccount.user_id).where(
            TraktAccount.expires_at <= due, TraktAccount.refresh_token != ""
        )
    )
    for user_id in old.all():
        try:
            await _refresh(db, user_id, client_id)
        except Exception as exc:  # noqa: BLE001
            # The next run tries again. The text has no token.
            await db.rollback()
            log.warning("A Trakt connection was not refreshed (%s)", type(exc).__name__)
    rows = await db.execute(
        select(TraktAccount.user_id, TraktAccount.access_token)
        .join(User, User.id == TraktAccount.user_id)
        .where(TraktAccount.access_token != "", User.is_active.is_(True))
        .order_by(TraktAccount.user_id)
    )
    return dict(rows.all())


async def end_connection(db: AsyncSession, access_token: str) -> None:
    """Trakt refused this token. The user must connect again."""
    await db.execute(
        update(TraktAccount)
        .where(TraktAccount.access_token == access_token)
        .values(access_token="", refresh_token="")
    )
