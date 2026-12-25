"""In-memory user store that drives the real user manager without a database."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from miramedia.auth.db import OAuthAccount, User

STORED_LOCAL_HASH = "stored-local-hash"


class MemoryUserDatabase:
    """In-memory user store for the real user-manager decision path.

    Defaults match the mapped user columns applied on insert: active, not a
    superuser, and unverified unless the create payload sets a value.
    """

    def __init__(self) -> None:
        self.users: dict[uuid.UUID, User] = {}
        self.revoked_sessions: set[str] = set()
        self.sessions: dict[str, datetime] = {}
        # The real UserDatabase exposes its AsyncSession; nothing reads it here.
        self.session: object = None

    async def get(self, user_id: uuid.UUID) -> User | None:
        return self.users.get(user_id)

    async def get_by_email(self, email: str) -> User | None:
        needle = email.lower()
        for user in self.users.values():
            if user.email.lower() == needle:
                return user
        return None

    async def active_superuser_emails(self) -> list[str]:
        return sorted(
            u.email for u in self.users.values() if u.is_superuser and u.is_active
        )

    async def has_other_active_superuser(self, user_ids: Collection[uuid.UUID]) -> bool:
        return any(
            u.is_superuser and u.is_active and u.id not in user_ids
            for u in self.users.values()
        )

    async def is_session_revoked(self, token_hash: str) -> bool:
        return token_hash in self.revoked_sessions

    async def revoke_session(self, token_hash: str, expires_at: datetime) -> None:  # noqa: ARG002
        self.revoked_sessions.add(token_hash)
        self.sessions.pop(token_hash, None)

    async def record_session(
        self,
        user_id: uuid.UUID,  # noqa: ARG002
        token_hash: str,
        **_: object,
    ) -> None:
        self.sessions[token_hash] = datetime.now(UTC)

    async def has_second_factor(self, user_id: uuid.UUID) -> bool:  # noqa: ARG002
        return False

    async def session_last_used_at(self, token_hash: str) -> datetime | None:
        return self.sessions.get(token_hash)

    async def get_by_oauth_account(self, oauth: str, account_id: str) -> User | None:
        for user in self.users.values():
            for account in user.oauth_accounts:
                if account.oauth_name == oauth and account.account_id == account_id:
                    return user
        return None

    async def is_empty(self) -> bool:
        return not self.users

    async def create_first(self, create_dict: dict[str, Any]) -> User | None:
        return None if self.users else await self.create(create_dict)

    async def create_later(self, create_dict: dict[str, Any]) -> User | None:
        return await self.create(create_dict) if self.users else None

    async def create(self, create_dict: dict[str, Any]) -> User:
        user = User()
        user.id = uuid.uuid4()
        user.is_active = True
        user.is_superuser = False
        user.is_verified = False
        user.oauth_accounts = []
        for key, value in create_dict.items():
            setattr(user, key, value)
        self.users[user.id] = user
        return user

    async def update(self, user: User, update_dict: dict[str, Any]) -> User:
        for key, value in update_dict.items():
            setattr(user, key, value)
        return user

    async def add_oauth_account(self, user: User, create_dict: dict[str, Any]) -> User:
        account = OAuthAccount()
        account.id = uuid.uuid4()
        account.user_id = user.id
        for key, value in create_dict.items():
            setattr(account, key, value)
        user.oauth_accounts.append(account)
        return user

    async def update_oauth_account(
        self,
        user: User,
        oauth_account: OAuthAccount,
        update_dict: dict[str, Any],
    ) -> User:
        for key, value in update_dict.items():
            setattr(oauth_account, key, value)
        return user

    def add_local_user(
        self,
        *,
        email: str,
        hashed_password: str = STORED_LOCAL_HASH,
        is_verified: bool = False,
        is_superuser: bool = False,
        is_active: bool = True,
    ) -> User:
        user = User()
        user.id = uuid.uuid4()
        user.email = email
        user.hashed_password = hashed_password
        user.is_verified = is_verified
        user.is_superuser = is_superuser
        user.is_active = is_active
        user.oauth_accounts = []
        user.last_login_at = None
        user.credentials_changed_at = None
        self.users[user.id] = user
        return user

    def attach_oauth_account(
        self,
        user: User,
        *,
        oauth_name: str,
        account_id: str,
        account_email: str,
    ) -> OAuthAccount:
        account = OAuthAccount()
        account.id = uuid.uuid4()
        account.user_id = user.id
        account.oauth_name = oauth_name
        account.account_id = account_id
        account.account_email = account_email
        user.oauth_accounts.append(account)
        return account
