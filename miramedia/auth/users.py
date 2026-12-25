import asyncio
import contextlib
import hashlib
import logging
import os
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import UTC, datetime
from html import escape as html_escape
from typing import Annotated, Any, Protocol

import jwt
from cachetools import TTLCache
from fastapi import Depends, HTTPException
from fastapi.responses import RedirectResponse, Response
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import update as sa_update
from sqlalchemy.orm import make_transient
from starlette import status

import miramedia.notifications.utils
from miramedia.auth import second_factor
from miramedia.auth.db import (
    SESSION_TOUCH_INTERVAL,
    USER_AGENT_MAX_LENGTH,
    OAuthAccount,
    User,
    UserDatabase,
    get_user_db,
)
from miramedia.auth.errors import ErrorCode
from miramedia.auth.exceptions import (
    InvalidCurrentPasswordError,
    InvalidPasswordError,
    InvalidResetPasswordTokenError,
    InvalidUserIdError,
    InvalidVerifyTokenError,
    LastSuperuserError,
    SetupCompleteError,
    SetupRequiredError,
    UserAlreadyExistsError,
    UserAlreadyVerifiedError,
    UserInactiveError,
    UserNotFoundError,
)
from miramedia.auth.passwords import (
    PasswordHasher,
    hash_password,
    password_hasher,
    verify_and_update_password,
)
from miramedia.auth.runtime import (
    current_oauth_runtime_generation,
    get_live_auth_config,
    join_frontend_path,
)
from miramedia.auth.schemas import OwnUserUpdate, UserCreate, UserUpdate
from miramedia.auth.tokens import (
    RESET_PASSWORD_TOKEN_AUDIENCE,
    SESSION_AUDIENCE,
    VERIFY_USER_TOKEN_AUDIENCE,
    decode_jwt,
    encode_jwt,
)
from miramedia.auth.transports import (
    AuthenticationBackend,
    BearerTransport,
    CookieTransport,
)
from miramedia.config import MiraMediaConfig
from miramedia.database import get_session, release_session_before_external_io
from miramedia.events.bus import Event, get_event_bus
from miramedia.library_access import library_access, limit_session

log = logging.getLogger(__name__)

# Restart-only: token signing secrets are captured at process start.
SECRET = MiraMediaConfig().auth.token_secret


# At most one approval-request email per pending user per hour (per process):
# POST /auth/request-verify-token needs no login.
APPROVAL_REQUEST_INTERVAL_SECONDS = 60 * 60
_approval_requests_sent: TTLCache[uuid.UUID, bool] = TTLCache(
    maxsize=10_000, ttl=APPROVAL_REQUEST_INTERVAL_SECONDS
)


class UserManager:
    """User accounts: create, authenticate, update, verify and reset passwords.

    Writes go through ``user_db``, which commits each change. The ``on_after_*``
    methods are the side effects (emails, revocation, logging) of each action.
    Reset and verify tokens keep the claims and audiences that fastapi-users
    used, so links that were sent before the change still work.
    """

    reset_password_token_secret: str = SECRET
    reset_password_token_lifetime_seconds: int = 3600
    reset_password_token_audience: str = RESET_PASSWORD_TOKEN_AUDIENCE
    verification_token_secret: str = SECRET
    verification_token_lifetime_seconds: int = 3600
    verification_token_audience: str = VERIFY_USER_TOKEN_AUDIENCE
    password_reset_email_sent: bool = False

    def __init__(
        self,
        user_db: UserDatabase,
        password_helper: PasswordHasher | None = None,
    ) -> None:
        self.user_db = user_db
        self.password_helper = password_helper or password_hasher

    # --- Lookups ----------------------------------------------------------

    def parse_id(self, value: object) -> uuid.UUID:
        if isinstance(value, uuid.UUID):
            return value
        try:
            return uuid.UUID(str(value))
        except ValueError as exc:
            raise InvalidUserIdError from exc

    async def get(self, user_id: uuid.UUID) -> User:
        user = await self.user_db.get(user_id)
        if user is None:
            raise UserNotFoundError
        return user

    async def get_by_email(self, user_email: str) -> User:
        user = await self.user_db.get_by_email(user_email)
        if user is None:
            raise UserNotFoundError
        return user

    async def get_by_oauth_account(self, oauth: str, account_id: str) -> User:
        user = await self.user_db.get_by_oauth_account(oauth, account_id)
        if user is None:
            raise UserNotFoundError
        return user

    # --- Account lifecycle ------------------------------------------------

    async def create(
        self,
        user_create: UserCreate,
        safe: bool = False,
    ) -> User:
        """Create a user. ``safe`` drops privileged fields (self-registration)."""
        if safe and await self.user_db.is_empty():
            raise SetupRequiredError
        await self.validate_password(user_create.password, user_create)
        if await self.user_db.get_by_email(user_create.email) is not None:
            raise UserAlreadyExistsError
        user_dict = (
            user_create.create_update_dict()
            if safe
            else user_create.create_update_dict_superuser()
        )
        password = user_dict.pop("password")
        user_dict["hashed_password"] = await hash_password(
            self.password_helper, password
        )
        if safe:
            created_user = await self.user_db.create_later(user_dict)
            if created_user is None:
                raise SetupRequiredError
        else:
            created_user = await self.user_db.create(user_dict)
        # ``safe`` is the self-registration path; admin-created users are not.
        await self.on_after_register(created_user, self_service=safe)
        return created_user

    async def create_first_admin(self, email: str, password: str) -> User:
        """Create the administrator of a new install (the first-visit setup)."""
        # Answer before the hash work; the create below decides.
        if not await self.user_db.is_empty():
            raise SetupCompleteError
        await self.validate_password(
            password, UserCreate(email=email, password=password)
        )
        user = await self._create_first_admin(email, password)
        if user is None:
            raise SetupCompleteError
        return user

    async def _create_first_admin(
        self, email: str, password: str, **columns: object
    ) -> User | None:
        await release_session_before_external_io(self.user_db.session)
        hashed_password = await hash_password(self.password_helper, password)
        user = await self.user_db.create_first(
            {
                "email": email,
                "hashed_password": hashed_password,
                "is_active": True,
                "is_superuser": True,
                "is_verified": True,
                **columns,
            }
        )
        if user is not None:
            await self.on_after_register(user)
        return user

    async def oauth_callback(
        self,
        oauth_name: str,
        account_id: str,
        account_email: str,
        *,
        associate_by_email: bool = False,
        is_verified_by_default: bool = False,
        is_admin: bool = False,
    ) -> User:
        """Return the user for a provider account; link or create it if new.

        A new provider account whose email matches a local user raises
        ``UserAlreadyExistsError`` unless ``associate_by_email`` is set.

        While no user exists, only a member of an admin group (``is_admin``)
        gets an account, as the administrator. Another account would end the
        first-visit setup and leave the install without an administrator.
        """
        oauth_account_dict = {
            "oauth_name": oauth_name,
            "account_id": account_id,
            "account_email": account_email,
        }
        user = await self.user_db.get_by_oauth_account(oauth_name, account_id)
        if user is not None:
            for existing in user.oauth_accounts:
                if (
                    existing.account_id == account_id
                    and existing.oauth_name == oauth_name
                ):
                    user = await self.user_db.update_oauth_account(
                        user, existing, oauth_account_dict
                    )
            return user
        if await self.user_db.is_empty():
            if not is_admin:
                raise SetupRequiredError
            user = await self._create_first_admin(
                account_email,
                self.password_helper.generate(),
                oauth_accounts=[OAuthAccount(**oauth_account_dict)],
            )
            if user is not None:
                return user
            # Another request created the first account: continue as usual.
        user = await self.user_db.get_by_email(account_email)
        if user is not None:
            if not associate_by_email:
                raise UserAlreadyExistsError
            return await self.user_db.add_oauth_account(user, oauth_account_dict)
        user = await self.user_db.create(
            {
                "email": account_email,
                "hashed_password": await hash_password(
                    self.password_helper, self.password_helper.generate()
                ),
                "is_verified": is_verified_by_default,
            }
        )
        user = await self.user_db.add_oauth_account(user, oauth_account_dict)
        await self.on_after_register(user, self_service=True)
        return user

    async def update(
        self,
        user_update: UserUpdate,
        user: User,
        safe: bool = False,
    ) -> User:
        """Apply an update. ``safe`` drops privileged fields (self-service)."""
        updated_user_data = (
            user_update.create_update_dict()
            if safe
            else user_update.create_update_dict_superuser()
        )
        updated_user = await self._update(user, updated_user_data)
        await self.on_after_update(updated_user, updated_user_data)
        return updated_user

    async def update_own(self, user_update: OwnUserUpdate, user: User) -> User:
        """Apply a self-service update. An open session alone cannot take the account."""
        new_email = user_update.email is not None and user_update.email != user.email
        if new_email or user_update.password is not None:
            verified, _ = await verify_and_update_password(
                self.password_helper,
                user_update.current_password or "",
                user.hashed_password,
            )
            if not verified:
                raise InvalidCurrentPasswordError
        return await self.update(user_update, user, safe=True)

    async def _require_other_superuser(self, user: User) -> None:
        if not (user.is_superuser and user.is_active):
            return
        if not await self.user_db.has_other_active_superuser({user.id}):
            raise LastSuperuserError

    async def delete(self, user: User) -> None:
        await self._require_other_superuser(user)
        user_id = user.id
        await self.user_db.delete(user)
        invalidate_auth_cache(user_id)

    async def _update(self, user: User, update_dict: dict[str, Any]) -> User:
        validated: dict[str, Any] = {}
        for field, value in update_dict.items():
            # For a library limit, None means each library.
            if value is None and field not in {"movie_libraries", "show_libraries"}:
                continue
            if field == "email" and value != user.email:
                owner = await self.user_db.get_by_email(value)
                if owner is not None and owner.id != user.id:
                    raise UserAlreadyExistsError
                validated["email"] = value
                if owner is None:
                    # A new address is not proven yet.
                    validated["is_verified"] = False
            elif field == "password":
                email = update_dict.get("email") or user.email
                validated |= await self._new_password_columns(value, user, email)
            else:
                validated[field] = value
        if False in (validated.get("is_superuser"), validated.get("is_active")):
            await self._require_other_superuser(user)
        return await self.user_db.update(user, validated)

    async def _new_password_columns(
        self, password: str, user: User, email: str
    ) -> dict[str, Any]:
        """Validate and hash ``password``; stamp the change that ends old sessions."""
        await self.validate_password(password, user, email=email)
        return {
            "hashed_password": await hash_password(self.password_helper, password),
            "credentials_changed_at": datetime.now(UTC),
        }

    # --- Credentials ------------------------------------------------------

    async def authenticate(self, credentials: OAuth2PasswordRequestForm) -> User | None:
        """Return the user for an email and password, or ``None``."""
        user = await self.user_db.get_by_email(credentials.username)
        if user is None:
            # Hash anyway, so the response time does not reveal unknown emails.
            await hash_password(self.password_helper, credentials.password)
            return None
        verified, updated_hash = await verify_and_update_password(
            self.password_helper,
            credentials.password,
            user.hashed_password,
        )
        if not verified:
            return None
        if updated_hash is not None:
            await self.user_db.update(user, {"hashed_password": updated_hash})
        return user

    async def second_factor_error(self, user: User, code: str) -> ErrorCode | None:
        """Why the login must stop at the second factor, or ``None``.

        Only for a user who typed the correct password: the answer shows that the
        second factor is on.
        """
        db = self.user_db.session
        if not await self.user_db.has_second_factor(user.id):
            return None
        if not code.strip():
            return ErrorCode.LOGIN_SECOND_FACTOR_REQUIRED
        second_factor.attempt_limiter.check(str(user.id))
        accepted = await second_factor.use_code(db, user.id, code)
        await db.commit()
        if accepted:
            return None
        log.warning("Wrong second factor code for user %s", user.id)
        return ErrorCode.LOGIN_SECOND_FACTOR_INVALID

    async def forgot_password(self, user: User) -> None:
        if not user.is_active:
            raise UserInactiveError
        await release_session_before_external_io(self.user_db.session)
        claims = {
            "sub": str(user.id),
            # Binds the token to the current hash, so it works only once.
            "password_fgpt": await hash_password(
                self.password_helper, user.hashed_password
            ),
            "aud": self.reset_password_token_audience,
        }
        token = encode_jwt(
            claims,
            self.reset_password_token_secret,
            self.reset_password_token_lifetime_seconds,
        )
        await self.on_after_forgot_password(user, token)

    async def reset_password(self, token: str, password: str) -> User:
        try:
            claims = decode_jwt(
                token,
                self.reset_password_token_secret,
                [self.reset_password_token_audience],
            )
            user_id = self.parse_id(claims["sub"])
            fingerprint = claims["password_fgpt"]
        except (jwt.PyJWTError, KeyError, InvalidUserIdError) as exc:
            raise InvalidResetPasswordTokenError from exc
        user = await self.get(user_id)
        old_hash = user.hashed_password
        valid, _ = await verify_and_update_password(
            self.password_helper,
            old_hash,
            fingerprint,
        )
        if not valid:
            raise InvalidResetPasswordTokenError
        if not user.is_active:
            raise UserInactiveError
        columns = await self._new_password_columns(password, user, user.email)
        # Two requests can pass the check above with one token; only the first
        # still finds the old hash.
        claimed_id = await self.user_db.session.scalar(
            sa_update(User)
            .where(User.id == user.id, User.hashed_password == old_hash)
            .values(**columns)
            .returning(User.id)
        )
        if claimed_id is None:
            raise InvalidResetPasswordTokenError
        updated_user = await self.user_db.update(user, columns)  # commits
        await self.on_after_reset_password(user)
        return updated_user

    async def request_verify(self, user: User) -> None:
        if not user.is_active:
            raise UserInactiveError
        if user.is_verified:
            raise UserAlreadyVerifiedError
        claims = {
            "sub": str(user.id),
            "email": user.email,
            "aud": self.verification_token_audience,
        }
        token = encode_jwt(
            claims,
            self.verification_token_secret,
            self.verification_token_lifetime_seconds,
        )
        await self.on_after_request_verify(user, token)

    async def verify(self, token: str) -> User:
        try:
            claims = decode_jwt(
                token,
                self.verification_token_secret,
                [self.verification_token_audience],
            )
            user_id = self.parse_id(claims["sub"])
            email = claims["email"]
        except (jwt.PyJWTError, KeyError, InvalidUserIdError) as exc:
            raise InvalidVerifyTokenError from exc
        user = await self.user_db.get_by_email(email)
        # The token must name the address the user has now.
        if user is None or user.id != user_id:
            raise InvalidVerifyTokenError
        if user.is_verified:
            raise UserAlreadyVerifiedError
        verified_user = await self._update(user, {"is_verified": True})
        invalidate_auth_cache(verified_user.id)
        await self.on_after_verify(verified_user)
        return verified_user

    # --- Hooks ------------------------------------------------------------

    async def validate_password(
        self, password: str, user: User | UserCreate, *, email: str | None = None
    ) -> None:
        """Check the password rules; ``email`` replaces the current ``user.email``."""
        if len(password) < 8:
            raise InvalidPasswordError(reason="Password must be at least 8 characters")
        email = email or getattr(user, "email", None)
        if email and password.lower() == str(email).lower():
            raise InvalidPasswordError(
                reason="Password must not be the same as the email address"
            )

    async def on_after_update(
        self,
        user: User,
        update_dict: dict[str, Any],
    ) -> None:
        log.info("User %s has been updated.", user.id)
        if update_dict.get("is_superuser"):
            log.info("User %s has been granted superuser privileges.", user.id)
        # Drop cached auth state so role/active/email changes take effect on the
        # next request instead of waiting out the TTL window.
        invalidate_auth_cache(user.id)
        if update_dict.get("password") is not None:
            await self._revoke_api_tokens(user, reason="has changed their password")
        # An email edit is not proof of ownership. _update clears is_verified
        # when the address changes. Only a privileged update may set it.

    async def _revoke_api_tokens(self, user: User, *, reason: str) -> None:
        """Delete the API tokens and calendar links after a password change or reset.

        ``credentials_changed_at``, written with the password, already ends every
        session, including the user's own: the user must log in again. The list of
        sessions thus becomes empty.
        """
        from sqlalchemy import delete as sa_delete
        from sqlalchemy import insert as sa_insert
        from sqlalchemy import select as sa_select

        from miramedia.auth.api_tokens import UserApiToken
        from miramedia.auth.calendar_tokens import CalendarFeedToken
        from miramedia.auth.db import RevokedSession, UserSession

        session = self.user_db.session
        # The time in a token has whole seconds, so the comparison with the time
        # of the change does not refuse a token of the same second.
        await session.execute(
            sa_insert(RevokedSession).from_select(
                ["token_hash", "expires_at"],
                sa_select(UserSession.token_hash, UserSession.expires_at).where(
                    UserSession.user_id == user.id,
                    UserSession.token_hash.not_in(sa_select(RevokedSession.token_hash)),
                ),
            )
        )
        for model in (UserApiToken, CalendarFeedToken, UserSession):
            await session.execute(sa_delete(model).where(model.user_id == user.id))
        await session.commit()
        invalidate_auth_cache(user.id)
        log.info(
            "User %s %s; sessions, API tokens and calendar links revoked.",
            user.id,
            reason,
        )

    async def on_after_register(
        self, user: User, *, self_service: bool = False
    ) -> None:
        """Ask the admins to approve a self-signup.

        ``self_service`` is true for the signup form and new OIDC accounts, not
        for users an administrator created or invited.
        """
        log.info("User %s has registered.", user.id)
        if self_service and not user.is_verified:
            await self._ask_admins_to_approve(user)

    async def on_after_forgot_password(self, user: User, token: str) -> None:
        self.password_reset_email_sent = False
        log.info("User %s requested a password reset.", user.id)

        if not get_live_auth_config().email_password_resets:
            log.warning(
                "Email password resets are disabled; no reset email was sent for user %s",
                user.id,
            )
            return

        link = html_escape(
            join_frontend_path(
                str(MiraMediaConfig().misc.frontend_url),
                f"login/reset-password?token={token}",
            )
        )
        subject = "MiraMedia - Password Reset Request"
        html = f"""\
        <html>
          <body>
            <p>Hi {html_escape(user.email)},
            <br>
            <br>
            if you forgot your password, <a href=\"{link}\">reset your password here</a>.<br>
            If you did not request a password reset, you can ignore this email.</p>
            <br>
            <br>
            If the link does not work, copy the following link into your browser: {link}<br>
          </body>
        </html>
        """
        try:
            await asyncio.to_thread(
                miramedia.notifications.utils.send_email,
                subject=subject,
                html=html,
                addressee=user.email,
            )
        except Exception as exc:  # noqa: BLE001
            # Callers read password_reset_email_sent. SMTP errors quote the
            # address, so log the type only.
            log.error(  # noqa: TRY400
                "Could not send the password reset email for user %s: %s",
                user.id,
                type(exc).__name__,
            )
            return
        self.password_reset_email_sent = True
        log.info("Sent the password reset email for user %s", user.id)

    async def on_after_reset_password(self, user: User) -> None:
        await self._revoke_api_tokens(user, reason="has reset their password")

    async def on_after_request_verify(
        self,
        user: User,
        token: str,  # noqa: ARG002 -- approval is by an administrator, not by token
    ) -> None:
        await self._ask_admins_to_approve(user)

    async def _ask_admins_to_approve(self, user: User) -> None:
        """Email the administrators that ``user`` waits for approval.

        "Verified" means approved by an administrator (unverified users can only
        read their own profile), so the user never gets a self-verify link.
        Sent after a self-signup and on POST /auth/request-verify-token. That
        endpoint needs no login, so each pending user triggers at most one email
        per ``APPROVAL_REQUEST_INTERVAL_SECONDS`` (per process).
        """
        log.info("User %s asked for account approval.", user.id)
        if user.id in _approval_requests_sent:
            log.info("Approval request for user %s already sent recently.", user.id)
            return
        if not MiraMediaConfig().notifications.smtp_config.smtp_host:
            log.warning(
                "SMTP is not configured; no approval request was emailed for user %s",
                user.id,
            )
            return
        admins = await self.user_db.active_superuser_emails()
        if not admins:
            log.warning(
                "No active administrator to ask for approval of user %s", user.id
            )
            return
        _approval_requests_sent[user.id] = True
        link = join_frontend_path(
            str(MiraMediaConfig().misc.frontend_url), "dashboard/system/users"
        )
        email = html_escape(user.email)
        # A slow mail server must not hold the transaction open.
        await release_session_before_external_io(self.user_db.session)
        subject = "MiraMedia - Account waiting for approval"
        html = f"""\
        <html>
          <body>
            <p>The account <b>{email}</b> waits for approval.</p>
            <p><a href="{link}">Approve it in System &rarr; Users</a> by marking it verified.</p>
            <p>If the link does not work, copy this address into your browser: {link}</p>
          </body>
        </html>
        """
        for admin in admins:
            try:
                await asyncio.to_thread(
                    miramedia.notifications.utils.send_email,
                    subject=subject,
                    html=html,
                    addressee=admin,
                )
            except Exception:
                log.exception(
                    "Could not email the approval request to an administrator"
                )

    async def on_after_verify(self, user: User) -> None:
        log.info("User %s has been verified", user.id)

    async def on_after_login(self, user: User) -> None:
        user_id = user.id  # A failed write expires the attributes of ``user``.
        try:
            await self.user_db.update(user, {"last_login_at": datetime.now(UTC)})
        except Exception:
            log.exception("Failed to update last_login_at for user %s", user_id)

    async def record_login_session(
        self, user_id: uuid.UUID, token: str, user_agent: str | None
    ) -> None:
        """Add the new session to the list of the user.

        A failure must not stop the login: the first request adds the session.
        """
        try:
            await self.user_db.record_session(
                user_id,
                session_token_hash(token),
                created_at=datetime.now(UTC),
                expires_at=_token_expiry(token),
                user_agent=user_agent[:USER_AGENT_MAX_LENGTH] if user_agent else None,
            )
        except Exception:
            log.exception("Failed to record the session of user %s", user_id)


async def get_user_manager(
    user_db: Annotated[UserDatabase, Depends(get_user_db, scope="function")],
) -> AsyncGenerator[UserManager]:
    yield UserManager(user_db)


UserManagerDep = Annotated[UserManager, Depends(get_user_manager, scope="function")]


get_async_session_context = contextlib.asynccontextmanager(get_session)
get_user_db_context = contextlib.asynccontextmanager(get_user_db)
get_user_manager_context = contextlib.asynccontextmanager(get_user_manager)


async def migrate_admin_emails_to_superuser_flag() -> None:
    """One-shot promotion for users matching deprecated ``auth.admin_emails``.

    ``admin_emails`` is deprecated as a long-lived superuser source; the canonical
    superuser flag lives on the user row. The first startup with a non-empty list
    promotes matching verified users and records a durable completion marker, also
    when no user matches. Later startups warn about stale configuration without granting
    privileges, so demotions survive restart and new accounts get no rights.
    """
    from miramedia.auth.startup_migrations import (
        acquire_admin_emails_promotion_lock,
        is_admin_emails_promotion_complete,
        log_admin_emails_deprecation_warning,
        log_stale_admin_emails_warning,
        normalized_admin_emails,
        promote_users_for_admin_emails,
        record_admin_emails_promotion_complete,
    )
    from miramedia.database import SessionLocal

    cfg = MiraMediaConfig().auth
    emails = normalized_admin_emails(cfg.admin_emails)

    if SessionLocal is None:
        msg = "Session factory not initialized. Call init_engine(...) first."
        raise RuntimeError(msg)
    async with SessionLocal() as db:
        async with db.begin():
            await acquire_admin_emails_promotion_lock(db)

            if await is_admin_emails_promotion_complete(db):
                if emails:
                    log_stale_admin_emails_warning()
                return

            if not emails:
                return

            result = await promote_users_for_admin_emails(db, emails)
            promoted = result.promoted
            await record_admin_emails_promotion_complete(db)

        if promoted:
            log.info(
                "Promoted %d user(s) to superuser via deprecated admin_emails",
                len(promoted),
            )

    log_admin_emails_deprecation_warning(matched=bool(result.matched_emails))


# ---------------------------------------------------------------------------
# Cached JWT strategy
#
# Auth is on the hot path of *every* authenticated request: the existing
# ``current_active_user`` chain decodes the JWT, then runs a DB ``user.get(id)``
# round-trip. On a small NAS deployment this was the dominant per-request cost
# (Round-3 load test saw the app saturate well under available CPU). We cache
# the decoded user by ``sha256(token)`` for a short TTL so subsequent calls
# within a burst skip both the decode work and the DB hit. Revocation latency
# is bounded by the TTL (default 30s) and explicit invalidation via
# ``invalidate_auth_cache`` on role/active changes.
#
# This wraps the JWT strategy only — opaque API tokens (``mm_*``) go through
# ``DatabaseTokenStrategy``, which already does its own minimal lookup and runs
# a write to update ``last_used_at``, so caching there would hide audit signal.
# ---------------------------------------------------------------------------
_AUTH_CACHE_TTL_S = int(os.getenv("MIRAMEDIA_AUTH_CACHE_TTL_SECONDS", "30"))
_AUTH_CACHE_MAX = int(os.getenv("MIRAMEDIA_AUTH_CACHE_MAXSIZE", "2048"))
_AUTH_CACHE_EVENT = "auth.cache"
_AuthCacheEntry = tuple[User, float | None, float | None]
_user_cache: TTLCache[bytes, _AuthCacheEntry] = TTLCache(
    maxsize=_AUTH_CACHE_MAX, ttl=_AUTH_CACHE_TTL_S
)


def _token_cache_key(token: str | None) -> bytes | None:
    if not token:
        return None
    return hashlib.sha256(token.encode("utf-8", "ignore")).digest()


def _token_exp_epoch(token: str) -> float | None:
    """Return the JWT ``exp`` claim without verifying the signature.

    Only call on tokens that ``CachedJWTStrategy`` has already verified on a
    cache miss; the cache key is the full token hash so forged tokens cannot
    seed entries.
    """
    try:
        payload = jwt.decode(
            token,
            options={"verify_signature": False},
            algorithms=["HS256"],
        )
    except jwt.PyJWTError:
        return None
    exp = payload.get("exp")
    return float(exp) if exp is not None else None


def session_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "ignore")).hexdigest()


def _token_expiry(token: str) -> datetime:
    exp = _token_exp_epoch(token)
    if exp is None:
        return datetime.max.replace(tzinfo=UTC)
    return datetime.fromtimestamp(exp, UTC)


def _token_iat_epoch(token: str) -> float | None:
    """Return the JWT ``iat`` claim without verifying the signature."""
    try:
        payload = jwt.decode(
            token,
            options={"verify_signature": False},
            algorithms=["HS256"],
        )
    except jwt.PyJWTError:
        return None
    iat = payload.get("iat")
    return float(iat) if iat is not None else None


def _issued_before_credentials_change(iat_epoch: float | None, user: User) -> bool:
    changed_at = getattr(user, "credentials_changed_at", None)
    if changed_at is None:
        return False
    if iat_epoch is None:
        return True
    # ``iat`` has whole seconds, so compare with the second of the change.
    return iat_epoch < int(changed_at.timestamp())


def _detached_user_copy(user: User) -> User:
    """Return a session-independent copy of ``user`` that is safe to cache.

    The instance returned by the user manager stays bound to the request's DB
    session. Once that session commits, rolls back (the error path in
    ``get_session``), or closes, the live instance detaches and its column
    attributes may be expired. Reading e.g. ``is_active`` on a later cache hit
    then triggers a lazy refresh against a dead session, raising
    ``DetachedInstanceError``. We copy the already-loaded column values (and the
    eager ``oauth_accounts`` rows) into fresh transient instances that belong to
    no session and can never lazy-load.
    """
    snapshot = User()
    for col in sa_inspect(User).columns.keys():  # noqa: SIM118 — a collection of columns, not a dict
        setattr(snapshot, col, getattr(user, col))
    accounts: list[OAuthAccount] = []
    for account in user.oauth_accounts:
        copy = OAuthAccount()
        for col in sa_inspect(OAuthAccount).columns.keys():  # noqa: SIM118
            setattr(copy, col, getattr(account, col))
        make_transient(copy)
        accounts.append(copy)
    snapshot.oauth_accounts = accounts
    make_transient(snapshot)
    return snapshot


def invalidate_auth_cache(user_id: uuid.UUID | None = None) -> None:
    """Clear cached user lookups for one user (or everyone).

    Call after any change that should propagate immediately: role flips,
    deactivation, deletion, password reset. The TTL itself bounds staleness to
    ~30s; this helper exists for changes that must be visible right away. It also
    tells the other web processes, so call it after the commit.
    """
    _drop_cached_users(user_id)
    data = {"user_id": str(user_id)} if user_id is not None else {}
    get_event_bus().publish_internal(Event(_AUTH_CACHE_EVENT, data))


def _on_remote_auth_change(data: dict[str, Any]) -> None:
    """Another process changed a user, or messages can have been lost (no data)."""
    user_id = data.get("user_id")
    _drop_cached_users(uuid.UUID(user_id) if user_id else None)


get_event_bus().on_internal(_AUTH_CACHE_EVENT, _on_remote_auth_change)


def _drop_cached_users(user_id: uuid.UUID | None) -> None:
    if user_id is None:
        _user_cache.clear()
        return
    for k, (cached_user, _exp, _iat) in list(_user_cache.items()):
        if getattr(cached_user, "id", None) == user_id:
            _user_cache.pop(k, None)


class CachedJWTStrategy:
    """Session JWT strategy with a small TTL cache keyed by token hash.

    On a cache hit we skip both the JWT decode and the ``user_manager.get(id)``
    round-trip, but still reject entries whose stored ``exp`` has passed. On a
    miss we verify the token and store the resulting user. ``None`` results are
    intentionally not cached so a momentary DB failure doesn't poison auth for
    the TTL window.
    """

    def __init__(self, secret: str, lifetime_seconds: int | None) -> None:
        self.secret = secret
        self.lifetime_seconds = lifetime_seconds

    async def write_token(self, user: User) -> str:
        claims = {
            "sub": str(user.id),
            "aud": SESSION_AUDIENCE,
            "iat": int(time.time()),
            # Two logins in one second must give two sessions, so that the
            # logout of one does not end the other.
            "jti": uuid.uuid4().hex,
        }
        return encode_jwt(claims, self.secret, self.lifetime_seconds)

    async def destroy_token(self, token: str, user_manager: "UserManager") -> None:
        """End the session of ``token``, also for a copy of the token."""
        key = hashlib.sha256(token.encode("utf-8", "ignore")).digest()
        cached = _user_cache.get(key)
        await user_manager.user_db.revoke_session(key.hex(), _token_expiry(token))
        invalidate_auth_cache(cached[0].id if cached is not None else None)

    async def read_token(
        self,
        token: str | None,
        user_manager: "UserManager",
    ) -> User | None:
        key = _token_cache_key(token)
        if key is not None:
            cached = _user_cache.get(key)
            if cached is not None:
                cached_user, exp_epoch, iat_epoch = cached
                if (
                    exp_epoch is not None and time.time() >= exp_epoch
                ) or _issued_before_credentials_change(iat_epoch, cached_user):
                    _user_cache.pop(key, None)
                else:
                    return cached_user
        user = await self._read_uncached(token, user_manager)
        if user is not None and key is not None and token is not None:
            iat = _token_iat_epoch(token)
            if _issued_before_credentials_change(iat, user):
                return None
            if await user_manager.user_db.is_session_revoked(key.hex()):
                return None
            await self._touch(user_manager, user.id, key.hex(), token, iat)
            _user_cache[key] = (
                _detached_user_copy(user),
                _token_exp_epoch(token),
                iat,
            )
        return user

    @staticmethod
    async def _touch(
        user_manager: "UserManager",
        user_id: uuid.UUID,
        token_hash: str,
        token: str,
        iat: float | None,
    ) -> None:
        """Write that the session is in use. Add a session that has no row yet."""
        now = datetime.now(UTC)
        last_used_at = await user_manager.user_db.session_last_used_at(token_hash)
        if last_used_at is not None and now - last_used_at < SESSION_TOUCH_INTERVAL:
            return
        await user_manager.user_db.record_session(
            user_id,
            token_hash,
            created_at=datetime.fromtimestamp(iat, UTC) if iat is not None else now,
            expires_at=_token_expiry(token),
        )

    async def _read_uncached(
        self,
        token: str | None,
        user_manager: "UserManager",
    ) -> User | None:
        if token is None:
            return None
        try:
            claims = decode_jwt(token, self.secret, SESSION_AUDIENCE)
        except jwt.PyJWTError:
            return None
        subject = claims.get("sub")
        if not isinstance(subject, str):
            return None
        try:
            user_id = uuid.UUID(subject)
        except ValueError:
            return None
        try:
            return await user_manager.get(user_id)
        except UserNotFoundError:
            return None


def get_jwt_strategy() -> CachedJWTStrategy:
    return CachedJWTStrategy(
        secret=SECRET,
        lifetime_seconds=MiraMediaConfig().auth.session_lifetime,
    )


def get_openid_jwt_strategy() -> CachedJWTStrategy:
    generation = current_oauth_runtime_generation()
    return CachedJWTStrategy(
        secret=SECRET,
        lifetime_seconds=generation.session_lifetime,
    )


class _LiveLifetimeCookieTransport(CookieTransport):
    """CookieTransport that reads ``cookie_max_age`` fresh from the config singleton on every login.

    Lets ``auth.session_lifetime`` updates take effect without a process restart.
    """

    @property
    def cookie_max_age(self) -> int:  # type: ignore[override]
        return MiraMediaConfig().auth.session_lifetime

    @cookie_max_age.setter
    def cookie_max_age(self, _value: int | None) -> None:
        # Ignore writes from base __init__; value is sourced live from config.
        pass


# needed because the default CookieTransport does not redirect after login,
# thus the user would be stuck on the OAuth Providers "redirecting" page
class GenerationScopedRedirectingCookieTransport(CookieTransport):
    """OAuth login transport reading cookie policy from the request generation."""

    def __init__(self) -> None:
        super().__init__(cookie_samesite="lax", cookie_secure=False)

    def _set_login_cookie(self, response: Response, token: str) -> Response:
        generation = current_oauth_runtime_generation()
        response.set_cookie(
            self.cookie_name,
            token,
            max_age=generation.session_lifetime,
            path=self.cookie_path,
            domain=self.cookie_domain,
            secure=generation.cookie_secure,
            httponly=self.cookie_httponly,
            samesite=self.cookie_samesite,
        )
        return response

    async def get_login_response(self, token: str) -> Response:
        generation = current_oauth_runtime_generation()
        redirect = join_frontend_path(generation.frontend_url, "dashboard")
        response = RedirectResponse(redirect, status_code=status.HTTP_302_FOUND)
        return self._set_login_cookie(response, token)


def _cookie_secure(config: MiraMediaConfig | None = None) -> bool:
    cfg = config if config is not None else MiraMediaConfig()
    if cfg.auth.cookie_secure is not None:
        return cfg.auth.cookie_secure
    return str(cfg.misc.frontend_url).startswith("https://")


bearer_transport = BearerTransport(
    token_url="auth/jwt/login",  # noqa: S106 -- URL, not a secret
    name="LoginToken",
)
cookie_transport = _LiveLifetimeCookieTransport(
    cookie_samesite="lax", cookie_secure=_cookie_secure()
)
openid_cookie_transport = GenerationScopedRedirectingCookieTransport()


def apply_mutable_transport_settings() -> None:
    """Refresh cookie transport flags from the live config singleton."""
    secure = _cookie_secure()
    restore_mutable_transport_settings(secure)


def restore_mutable_transport_settings(secure: bool) -> None:
    cookie_transport.cookie_secure = secure


bearer_auth_backend = AuthenticationBackend(
    name="jwt",
    transport=bearer_transport,
    get_strategy=get_jwt_strategy,
)
cookie_auth_backend = AuthenticationBackend(
    name="cookie",
    transport=cookie_transport,
    get_strategy=get_jwt_strategy,
)
openid_cookie_auth_backend = AuthenticationBackend(
    name="cookie",
    transport=openid_cookie_transport,
    get_strategy=get_openid_jwt_strategy,
)


# Personal API tokens — stored hashed in the DB and authenticated via the same
# ``Authorization: Bearer ...`` header. ``current_active_user`` and
# ``current_superuser`` accept them; ``current_interactive_user`` does not. No login
# route exists for them (tokens are minted via the ``/users/me/tokens`` endpoint).
def get_api_token_strategy() -> Any:  # noqa: ANN401 -- avoids circular import on the strategy class
    # Imported lazily to avoid a circular import (api_tokens references the User model
    # which lives alongside this module).
    from miramedia.auth.api_tokens import DatabaseTokenStrategy

    return DatabaseTokenStrategy()


api_token_bearer_transport = BearerTransport(
    token_url="users/me/tokens",  # noqa: S106 -- URL, not a secret
    name="ApiToken",
)


class _TokenStrategy(Protocol):
    async def read_token(
        self, token: str | None, user_manager: UserManager
    ) -> User | None: ...


def _apply_library_limit(user_manager: UserManager, user: User) -> None:
    # The user manager has the database session of the request.
    if library_access(user) is not None:
        limit_session(user_manager.user_db.session, user)


async def _interactive_login_user(
    user_manager: UserManagerDep,
    strategy: Annotated[CachedJWTStrategy, Depends(get_jwt_strategy)],
    jwt_token: Annotated[str | None, Depends(bearer_transport.scheme)],
    cookie_token: Annotated[str | None, Depends(cookie_transport.scheme)],
) -> User | None:
    """The user of a login token or of the session cookie, or None."""
    for token in (jwt_token, cookie_token):
        if token is not None:
            user = await strategy.read_token(token, user_manager)
            if user is not None:
                _apply_library_limit(user_manager, user)
                return user
    return None


async def _login_user(
    user: Annotated[User | None, Depends(_interactive_login_user)],
    user_manager: UserManagerDep,
    strategy: Annotated[_TokenStrategy, Depends(get_api_token_strategy)],
    api_token: Annotated[str | None, Depends(api_token_bearer_transport.scheme)],
) -> User | None:
    """The user of a login or of a personal API token, or None."""
    if user is None and api_token is not None:
        user = await strategy.read_token(api_token, user_manager)
        if user is not None:
            _apply_library_limit(user_manager, user)
    return user


def _current_user_dependency(
    *, superuser: bool = False, interactive: bool = False, verified: bool = True
) -> Callable[..., Awaitable[User]]:
    """Build a dependency that returns the active (and verified) user or raises.

    Status codes: 401 when no backend yields a user or the user is inactive; 403
    when ``verified`` is set and the user is unverified, or for ``superuser``,
    when the user is not a superuser.

    ``interactive`` skips personal API tokens, so credential-management routes
    cannot be reached with a stolen API token.
    """
    login_user = _interactive_login_user if interactive else _login_user

    async def dependency(
        user: User | None = Depends(login_user),
    ) -> User:
        if user is None or not user.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
        if (verified and not user.is_verified) or (superuser and not user.is_superuser):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
        return user

    return dependency


current_active_user = _current_user_dependency()
current_superuser = _current_user_dependency(superuser=True)
# Interactive session auth (JWT bearer + cookie) — excludes personal API tokens.
# Credential-management routes must depend on ``current_interactive_user`` so a
# stolen API token cannot mint replacements or revoke other credentials. Ordinary
# API routes keep ``current_active_user``, which accepts all backends.
current_interactive_user = _current_user_dependency(interactive=True)
# The account routes (``/users/me``, ``/users/{id}``, logout) accept unverified
# users, so the UI can show a "verify your email" prompt.
current_user_allow_unverified = _current_user_dependency(verified=False)
current_superuser_allow_unverified = _current_user_dependency(
    superuser=True, verified=False
)


async def require_metrics_access(
    user: Annotated[User | None, Depends(_login_user)],
) -> None:
    """Let only superusers read the metrics, unless ``misc.metrics_public`` is on.

    A superuser can change the setting at any time, so each request reads it.
    """
    if MiraMediaConfig().misc.metrics_public:
        return
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
    if not (user.is_verified and user.is_superuser):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)


CurrentUserDep = Annotated[User, Depends(current_active_user)]
CurrentInteractiveUserDep = Annotated[User, Depends(current_interactive_user)]
SuperuserDep = Annotated[User, Depends(current_superuser)]


async def require_can_add_media(user: CurrentUserDep) -> User:
    """Allow direct media add only when it can't bypass approval.

    With the request/approval system enabled, non-superusers must submit a
    request (which an admin approves) rather than adding + auto-downloading
    media directly. Superusers always may; when requests are disabled the
    app is in all-users-add mode so anyone active may.
    """
    if user.is_superuser:
        return user
    from fastapi import HTTPException, status

    from miramedia.config import MiraMediaConfig

    if MiraMediaConfig().requests.enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Direct add is disabled; submit a request for approval.",
        )
    if library_access(user) is not None:
        # A new title goes into the default library, and the answer for a title
        # in a hidden library would show that it exists.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account cannot add titles.",
        )
    return user


CanAddMediaDep = Annotated[User, Depends(require_can_add_media)]
