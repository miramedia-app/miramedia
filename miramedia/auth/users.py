import asyncio
import contextlib
import hashlib
import logging
import os
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from html import escape as html_escape
from typing import Annotated, Any, Protocol

import jwt
from cachetools import TTLCache
from fastapi import Depends, HTTPException
from fastapi.responses import RedirectResponse, Response
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import make_transient
from starlette import status

import miramedia.notifications.utils
from miramedia.auth.db import OAuthAccount, User, UserDatabase, get_user_db
from miramedia.auth.exceptions import (
    InvalidPasswordError,
    InvalidResetPasswordTokenError,
    InvalidUserIdError,
    InvalidVerifyTokenError,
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
from miramedia.auth.schemas import UserCreate, UserUpdate
from miramedia.auth.startup_migrations import should_grant_admin_emails_superuser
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
from miramedia.database import get_session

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
        created_user = await self.user_db.create(user_dict)
        # ``safe`` is the self-registration path; admin-created users are not.
        await self.on_after_register(created_user, self_service=safe)
        return created_user

    async def oauth_callback(
        self,
        oauth_name: str,
        access_token: str,
        account_id: str,
        account_email: str,
        expires_at: int | None = None,
        refresh_token: str | None = None,
        *,
        associate_by_email: bool = False,
        is_verified_by_default: bool = False,
    ) -> User:
        """Return the user for a provider account; link or create it if new.

        A new provider account whose email matches a local user raises
        ``UserAlreadyExistsError`` unless ``associate_by_email`` is set.
        """
        oauth_account_dict = {
            "oauth_name": oauth_name,
            "access_token": access_token,
            "account_id": account_id,
            "account_email": account_email,
            "expires_at": expires_at,
            "refresh_token": refresh_token,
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

    async def delete(self, user: User) -> None:
        user_id = user.id
        await self.user_db.delete(user)
        invalidate_auth_cache(user_id)

    async def _update(self, user: User, update_dict: dict[str, Any]) -> User:
        validated: dict[str, Any] = {}
        for field, value in update_dict.items():
            if field == "email" and value != user.email:
                if await self.user_db.get_by_email(value) is not None:
                    raise UserAlreadyExistsError
                validated["email"] = value
                # A new address is not proven yet.
                validated["is_verified"] = False
            elif field == "password" and value is not None:
                await self.validate_password(value, user)
                validated["hashed_password"] = await hash_password(
                    self.password_helper, value
                )
            else:
                validated[field] = value
        return await self.user_db.update(user, validated)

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

    async def forgot_password(self, user: User) -> None:
        if not user.is_active:
            raise UserInactiveError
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
        valid, _ = await verify_and_update_password(
            self.password_helper,
            user.hashed_password,
            fingerprint,
        )
        if not valid:
            raise InvalidResetPasswordTokenError
        if not user.is_active:
            raise UserInactiveError
        updated_user = await self._update(user, {"password": password})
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
        await self.on_after_verify(verified_user)
        return verified_user

    # --- Hooks ------------------------------------------------------------

    async def validate_password(self, password: str, user: User | UserCreate) -> None:
        if len(password) < 8:
            raise InvalidPasswordError(reason="Password must be at least 8 characters")
        email = getattr(user, "email", None)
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
        if "password" in update_dict:
            await self._revoke_credentials(user, reason="has changed their password")
        # An email edit is not proof of ownership. _update clears is_verified
        # when the address changes. Only a privileged update may set it.

    async def _revoke_credentials(self, user: User, *, reason: str) -> None:
        """Stamp ``credentials_changed_at`` and delete all personal API tokens.

        Invalidates every JWT minted more than ``_IAT_LEEWAY_S`` before now
        (via ``_issued_before_credentials_change``) — including the user's own
        current session, which is intentional: after a password change/reset
        the user must log in again.
        """
        from datetime import UTC
        from datetime import datetime as _dt

        from sqlalchemy import delete as sa_delete

        from miramedia.auth.api_tokens import UserApiToken

        now = _dt.now(UTC)
        await self.user_db.update(user, {"credentials_changed_at": now})
        session = self.user_db.session
        await session.execute(
            sa_delete(UserApiToken).where(UserApiToken.user_id == user.id)
        )
        await session.commit()
        invalidate_auth_cache(user.id)
        log.info("User %s %s; sessions and API tokens revoked.", user.id, reason)

    async def on_after_register(
        self, user: User, *, self_service: bool = False
    ) -> None:
        """Promote configured admin emails; ask the admins to approve a self-signup.

        ``self_service`` is true for the signup form and new OIDC accounts, not
        for users an administrator created or invited.
        """
        log.info("User %s has registered.", user.id)
        cfg = get_live_auth_config()
        admin_emails = [
            e.strip().lower() for e in (cfg.admin_emails or []) if e and e.strip()
        ]
        if (
            admin_emails
            and user.email.strip().lower() in admin_emails
            and await should_grant_admin_emails_superuser(self.user_db.session)
        ):
            updated_user = UserUpdate(is_superuser=True, is_verified=True)
            user = await self.update(user=user, user_update=updated_user)
        if self_service and not user.is_verified:
            await self._ask_admins_to_approve(user)

    async def on_after_forgot_password(self, user: User, token: str) -> None:
        self.password_reset_email_sent = False
        link = f"{MiraMediaConfig().misc.frontend_url}web/login/reset-password?token={token}"
        log.info("User %s requested a password reset.", user.id)

        if not get_live_auth_config().email_password_resets:
            log.warning(
                "Email password resets are disabled; no reset email was sent for user %s",
                user.id,
            )
            return

        subject = "MiraMedia - Password Reset Request"
        html = f"""\
        <html>
          <body>
            <p>Hi {user.email},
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
        addressee = user.email
        await asyncio.to_thread(
            miramedia.notifications.utils.send_email,
            subject=subject,
            html=html,
            addressee=addressee,
        )
        self.password_reset_email_sent = True
        log.info("Sent password reset email to %s", addressee)

    async def on_after_reset_password(self, user: User) -> None:
        await self._revoke_credentials(user, reason="has reset their password")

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
            str(MiraMediaConfig().misc.frontend_url), "web/dashboard/system/users"
        )
        email = html_escape(user.email)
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
        from datetime import UTC
        from datetime import datetime as _dt

        try:
            await self.user_db.update(user, {"last_login_at": _dt.now(UTC)})
        except Exception:
            log.exception("Failed to update last_login_at for user %s", user.id)


async def get_user_manager(
    user_db: Annotated[UserDatabase, Depends(get_user_db)],
) -> AsyncGenerator[UserManager]:
    yield UserManager(user_db)


get_async_session_context = contextlib.asynccontextmanager(get_session)
get_user_db_context = contextlib.asynccontextmanager(get_user_db)
get_user_manager_context = contextlib.asynccontextmanager(get_user_manager)


async def migrate_admin_emails_to_superuser_flag() -> None:
    """One-shot promotion for users matching deprecated ``auth.admin_emails``.

    ``admin_emails`` is deprecated as a long-lived superuser source; the canonical
    superuser flag lives on the user row. The first startup with a non-empty list
    promotes matching users and records a durable completion marker. Later startups
    warn about stale configuration without re-granting privileges, so deliberate
    demotions survive restart.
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

    promoted: list[str] = []
    recorded_completion = False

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
            if result.matched_emails:
                await record_admin_emails_promotion_complete(db)
                recorded_completion = True
            else:
                log.info(
                    "No registered users match auth.admin_emails; one-shot promotion "
                    "is deferred until a matching user registers."
                )

        if promoted:
            log.info(
                "Promoted %d user(s) to superuser via deprecated admin_emails: %s",
                len(promoted),
                ", ".join(promoted),
            )

    if recorded_completion:
        log_admin_emails_deprecation_warning()


# First-login password of the bootstrap admin. It must pass validate_password
# (8+ characters); "admin" did not, so fresh installs got no admin.
DEFAULT_ADMIN_PASSWORD = "miramedia"  # noqa: S105


async def create_default_admin_user() -> None:
    """Create a default admin user if no users exist in the database"""
    try:
        async with get_async_session_context() as session:
            async with get_user_db_context(session) as user_db:
                async with get_user_manager_context(user_db) as user_manager:
                    # Check if any users exist
                    stmt = select(func.count(User.id))
                    result = await session.execute(stmt)
                    user_count = result.scalar()
                    config = MiraMediaConfig()
                    if user_count == 0:
                        log.info(
                            "No users found in database. Creating default admin user..."
                        )

                        # Use the first admin email from config, or default
                        admin_email = (
                            config.auth.admin_emails[0]
                            if config.auth.admin_emails
                            else "admin@example.com"
                        )
                        default_password = DEFAULT_ADMIN_PASSWORD

                        user_create = UserCreate(
                            email=admin_email,
                            password=default_password,
                            is_superuser=True,
                            is_verified=True,
                        )

                        user = await user_manager.create(user_create)
                        log.info("=" * 60)
                        log.info("DEFAULT ADMIN USER CREATED!")
                        log.info("    Email: %s", admin_email)
                        log.info("    Password: %s", default_password)
                        log.info("    User ID: %s", user.id)
                        log.info("IMPORTANT: Change this password after login.")
                        log.info("=" * 60)

                    else:
                        log.info(
                            "Found %s existing users. Skipping default user creation.",
                            user_count,
                        )
    except Exception:
        log.exception("Failed to create default admin user")
        log.info(
            "You can create an admin user manually by registering with an email from the admin_emails list in your config."
        )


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
_IAT_LEEWAY_S = 60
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
    threshold = changed_at.timestamp() - _IAT_LEEWAY_S
    if iat_epoch is None:
        return True
    return iat_epoch < threshold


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
    for col in sa_inspect(User).columns.keys():
        setattr(snapshot, col, getattr(user, col))
    accounts: list[OAuthAccount] = []
    for account in user.oauth_accounts:
        copy = OAuthAccount()
        for col in sa_inspect(OAuthAccount).columns.keys():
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
    ~30s; this helper exists for changes that must be visible right away.
    """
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
        claims = {"sub": str(user.id), "aud": SESSION_AUDIENCE, "iat": int(time.time())}
        return encode_jwt(claims, self.secret, self.lifetime_seconds)

    async def destroy_token(self, token: str, user: User) -> None:
        """A JWT stays valid until it expires; logout only drops the cookie."""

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
                if exp_epoch is not None and time.time() >= exp_epoch:
                    _user_cache.pop(key, None)
                elif _issued_before_credentials_change(iat_epoch, cached_user):
                    _user_cache.pop(key, None)
                else:
                    return cached_user
        user = await self._read_uncached(token, user_manager)
        if user is not None and key is not None and token is not None:
            iat = _token_iat_epoch(token)
            if _issued_before_credentials_change(iat, user):
                return None
            _user_cache[key] = (
                _detached_user_copy(user),
                _token_exp_epoch(token),
                iat,
            )
        return user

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
        redirect = join_frontend_path(generation.frontend_url, "web/dashboard")
        response = RedirectResponse(redirect, status_code=status.HTTP_302_FOUND)
        return self._set_login_cookie(response, token)


def _cookie_secure(config: MiraMediaConfig | None = None) -> bool:
    cfg = config if config is not None else MiraMediaConfig()
    if cfg.auth.cookie_secure is not None:
        return cfg.auth.cookie_secure
    return str(cfg.misc.frontend_url).startswith("https://")


bearer_transport = BearerTransport(token_url="auth/jwt/login")  # noqa: S106 -- URL, not a secret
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


api_token_bearer_transport = BearerTransport(token_url="users/me/tokens")  # noqa: S106 -- URL, not a secret


class _TokenStrategy(Protocol):
    async def read_token(
        self, token: str | None, user_manager: UserManager
    ) -> User | None: ...


def _current_user_dependency(
    *, superuser: bool = False, interactive: bool = False, verified: bool = True
) -> Callable[..., Awaitable[User]]:
    """Build a dependency that returns the active (and verified) user or raises.

    Backends are tried in order: JWT bearer, session cookie, personal API
    token. The first one that yields a user wins. Every scheme is declared,
    also for interactive routes, so each route documents the same security
    schemes. Status codes: 401 when no backend yields a user or the user is
    inactive; 403 when ``verified`` is set and the user is unverified, or for
    ``superuser``, when the user is not a superuser.

    ``interactive`` skips personal API tokens, so credential-management routes
    cannot be reached with a stolen API token.
    """

    async def dependency(
        user_manager: Annotated[UserManager, Depends(get_user_manager)],
        jwt_token: Annotated[str | None, Depends(bearer_transport.scheme)],
        jwt_strategy: Annotated[CachedJWTStrategy, Depends(get_jwt_strategy)],
        cookie_token: Annotated[str | None, Depends(cookie_transport.scheme)],
        cookie_strategy: Annotated[CachedJWTStrategy, Depends(get_jwt_strategy)],
        api_token: Annotated[str | None, Depends(api_token_bearer_transport.scheme)],
        api_token_strategy: Annotated[_TokenStrategy, Depends(get_api_token_strategy)],
    ) -> User:
        candidates: list[tuple[str | None, _TokenStrategy]] = [
            (jwt_token, jwt_strategy),
            (cookie_token, cookie_strategy),
        ]
        if not interactive:
            candidates.append((api_token, api_token_strategy))
        user: User | None = None
        for token, strategy in candidates:
            if token is not None:
                user = await strategy.read_token(token, user_manager)
                if user is not None:
                    break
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
    return user


CanAddMediaDep = Annotated[User, Depends(require_can_add_media)]
