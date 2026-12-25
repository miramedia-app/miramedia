"""User and OAuth account tables plus the async user database.

The column names, types, defaults and index names match the schema that
``fastapi-users-db-sqlalchemy`` created, so this module owns the same tables
without a migration.
"""

import uuid
from collections.abc import AsyncGenerator
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Select,
    String,
    func,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from miramedia.database import Base, get_session

# Held while the first account is created. Unique among the advisory lock keys;
# miramedia/encode/preview_repository.py lists the others.
_FIRST_USER_LOCK_ID = 4871260045


class OAuthAccount(Base):
    __tablename__ = "oauth_account"
    __table_args__ = (
        Index("ix_oauth_account_user_id", "user_id"),
        Index(
            "uq_oauth_account_oauth_name_account_id",
            "oauth_name",
            "account_id",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="cascade"), nullable=False
    )
    oauth_name: Mapped[str] = mapped_column(
        String(length=100), index=True, nullable=False
    )
    access_token: Mapped[str] = mapped_column(String(length=4096), nullable=False)
    expires_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    refresh_token: Mapped[str | None] = mapped_column(
        String(length=4096), nullable=True
    )
    account_id: Mapped[str] = mapped_column(
        String(length=320), index=True, nullable=False
    )
    account_email: Mapped[str] = mapped_column(String(length=320), nullable=False)


class User(Base):
    __tablename__ = "user"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(
        String(length=320), unique=True, index=True, nullable=False
    )
    hashed_password: Mapped[str] = mapped_column(String(length=1024), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    oauth_accounts: Mapped[list[OAuthAccount]] = relationship(
        "OAuthAccount",
        lazy="joined",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    credentials_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class UserDatabase:
    """Async SQLAlchemy access to users and their OAuth accounts.

    Every write commits, as the user manager expects.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: uuid.UUID) -> User | None:
        return await self._get_user(select(User).where(User.id == user_id))

    async def get_by_email(self, email: str) -> User | None:
        return await self._get_user(
            select(User).where(func.lower(User.email) == func.lower(email))
        )

    async def active_superuser_emails(self) -> list[str]:
        """Email addresses of the active administrators."""
        result = await self.session.execute(
            select(User.email)
            .where(User.is_superuser.is_(True), User.is_active.is_(True))
            .order_by(User.email)
        )
        return list(result.scalars())

    async def get_by_oauth_account(self, oauth: str, account_id: str) -> User | None:
        return await self._get_user(
            select(User)
            .join(OAuthAccount)
            .where(OAuthAccount.oauth_name == oauth)
            .where(OAuthAccount.account_id == account_id)
        )

    async def is_empty(self) -> bool:
        return await self.session.scalar(select(User.id).limit(1)) is None

    async def create_first(self, create_dict: dict[str, Any]) -> User | None:
        """Create a user only while the table is empty; else return ``None``.

        The lock lasts until the commit. A request that waited for it then reads
        with a new snapshot (READ COMMITTED), so it sees the committed user.
        """
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"),
            {"lock_id": _FIRST_USER_LOCK_ID},
        )
        if not await self.is_empty():
            await self.session.rollback()
            return None
        return await self.create(create_dict)

    async def create(self, create_dict: dict[str, Any]) -> User:
        user = User(**create_dict)
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def update(self, user: User, update_dict: dict[str, Any]) -> User:
        for key, value in update_dict.items():
            setattr(user, key, value)
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def delete(self, user: User) -> None:
        await self.session.delete(user)
        await self.session.commit()

    async def add_oauth_account(self, user: User, create_dict: dict[str, Any]) -> User:
        await self.session.refresh(user)
        oauth_account = OAuthAccount(**create_dict)
        self.session.add(oauth_account)
        user.oauth_accounts.append(oauth_account)
        self.session.add(user)
        await self.session.commit()
        return user

    async def update_oauth_account(
        self,
        user: User,
        oauth_account: OAuthAccount,
        update_dict: dict[str, Any],
    ) -> User:
        for key, value in update_dict.items():
            setattr(oauth_account, key, value)
        self.session.add(oauth_account)
        await self.session.commit()
        return user

    async def _get_user(self, statement: Select) -> User | None:
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()


async def get_user_db(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AsyncGenerator[UserDatabase]:
    yield UserDatabase(session)
