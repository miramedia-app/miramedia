"""User and OAuth account tables plus the async user database.

Provider access and refresh tokens are not stored: no code needs them after the
login.
"""

import uuid
from collections.abc import AsyncGenerator, Collection
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, cast

from fastapi import Depends
from sqlalchemy import (
    JSON,
    Boolean,
    CursorResult,
    DateTime,
    ForeignKey,
    Index,
    Select,
    String,
    delete,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from miramedia.advisory_locks import FIRST_USER_LOCK_KEY
from miramedia.auth.exceptions import UserAlreadyExistsError
from miramedia.auth.second_factor import get_factor
from miramedia.database import Base, get_session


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
    account_id: Mapped[str] = mapped_column(
        String(length=320), index=True, nullable=False
    )
    account_email: Mapped[str] = mapped_column(String(length=320), nullable=False)


class RevokedSession(Base):
    """A session that a logout ended before its expiry time."""

    __tablename__ = "revoked_session"

    token_hash: Mapped[str] = mapped_column(String(length=64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )


# A used session writes ``last_used_at`` at most once in this time.
SESSION_TOUCH_INTERVAL = timedelta(minutes=5)
USER_AGENT_MAX_LENGTH = 300


class UserSession(Base):
    """A login that the user can see and end. The token itself is not stored."""

    __tablename__ = "user_session"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(length=64), unique=True)
    # NULL for a session that started before this table existed.
    user_agent: Mapped[str | None] = mapped_column(String(USER_AGENT_MAX_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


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
    # The libraries that this user can see. NULL means each library.
    movie_libraries: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True))
    show_libraries: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True))


# Two spellings of one address are one account, as the lookups read them.
Index("uq_user_email_lower", func.lower(User.email), unique=True)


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

    async def list_all(self) -> list[User]:
        result = await self.session.execute(select(User))
        return list(result.scalars().unique())

    async def set_active(self, user_ids: Collection[uuid.UUID], active: bool) -> int:
        """Activate or deactivate many users. Return the number of changed rows."""
        result = await self.session.execute(
            update(User).where(User.id.in_(user_ids)).values(is_active=active)
        )
        await self.session.commit()
        return cast(CursorResult[Any], result).rowcount or 0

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
        await self._lock_empty_state()
        if not await self.is_empty():
            await self.session.rollback()
            return None
        return await self.create(create_dict)

    async def create_later(self, create_dict: dict[str, Any]) -> User | None:
        """Create a user only while the table has one; else return ``None``.

        A sign-up in parallel with the deletion of the last user would else close
        the setup with an account that is not an administrator.
        """
        await self._lock_empty_state()
        if await self.is_empty():
            await self.session.rollback()
            return None
        return await self.create(create_dict)

    async def _lock_empty_state(self) -> None:
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"),
            {"lock_id": FIRST_USER_LOCK_KEY},
        )

    async def has_other_active_superuser(self, user_ids: Collection[uuid.UUID]) -> bool:
        """Return whether an active administrator exists outside ``user_ids``.

        The row locks last until the end of the transaction. Two requests thus
        cannot each remove the administrator that the other one counted.
        """
        remaining = await self.session.scalars(
            select(User.id)
            .where(User.is_superuser.is_(True), User.is_active.is_(True))
            .order_by(User.id)
            .with_for_update()
        )
        return any(user_id not in user_ids for user_id in remaining)

    async def is_session_revoked(self, token_hash: str) -> bool:
        return (
            await self.session.scalar(
                select(RevokedSession.token_hash).where(
                    RevokedSession.token_hash == token_hash
                )
            )
            is not None
        )

    async def revoke_session(self, token_hash: str, expires_at: datetime) -> None:
        """Refuse a session from now on; also drop the entries that expired."""
        await self.session.execute(
            delete(RevokedSession).where(RevokedSession.expires_at < func.now())
        )
        await self.session.execute(
            pg_insert(RevokedSession)
            .values(token_hash=token_hash, expires_at=expires_at)
            .on_conflict_do_nothing()
        )
        await self.session.execute(
            delete(UserSession).where(
                or_(
                    UserSession.token_hash == token_hash,
                    UserSession.expires_at < func.now(),
                )
            )
        )
        await self.session.commit()

    async def record_session(
        self,
        user_id: uuid.UUID,
        token_hash: str,
        *,
        created_at: datetime,
        expires_at: datetime,
        user_agent: str | None = None,
    ) -> None:
        """Add the session, or write that it was used now."""
        now = datetime.now(UTC)
        await self.session.execute(
            pg_insert(UserSession)
            .values(
                user_id=user_id,
                token_hash=token_hash,
                user_agent=user_agent,
                created_at=created_at,
                last_used_at=now,
                expires_at=expires_at,
            )
            .on_conflict_do_update(
                index_elements=[UserSession.token_hash], set_={"last_used_at": now}
            )
        )
        await self.session.commit()

    async def session_last_used_at(self, token_hash: str) -> datetime | None:
        return await self.session.scalar(
            select(UserSession.last_used_at).where(UserSession.token_hash == token_hash)
        )

    async def has_second_factor(self, user_id: uuid.UUID) -> bool:
        return await get_factor(self.session, user_id) is not None

    async def list_sessions(self, user_id: uuid.UUID) -> list[UserSession]:
        """The sessions of the user that can still be used, the last used first."""
        rows = await self.session.scalars(
            select(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.expires_at > func.now(),
                UserSession.token_hash.not_in(select(RevokedSession.token_hash)),
            )
            .order_by(UserSession.last_used_at.desc(), UserSession.id)
        )
        return list(rows)

    async def _commit(self) -> None:
        """Commit; a unique email or provider account that is taken is a user error."""
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise UserAlreadyExistsError from exc

    async def create(self, create_dict: dict[str, Any]) -> User:
        user = User(**create_dict)
        self.session.add(user)
        await self._commit()
        await self.session.refresh(user)
        return user

    async def update(self, user: User, update_dict: dict[str, Any]) -> User:
        for key, value in update_dict.items():
            setattr(user, key, value)
        self.session.add(user)
        await self._commit()
        await self.session.refresh(user)
        return user

    async def delete(self, user: User) -> None:
        await self._lock_empty_state()
        await self.session.delete(user)
        await self.session.commit()

    async def add_oauth_account(self, user: User, create_dict: dict[str, Any]) -> User:
        await self.session.refresh(user)
        oauth_account = OAuthAccount(**create_dict)
        self.session.add(oauth_account)
        user.oauth_accounts.append(oauth_account)
        self.session.add(user)
        await self._commit()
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
