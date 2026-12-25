"""Routes for the second login factor and for the list of active sessions."""

import logging
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from miramedia.auth import second_factor
from miramedia.auth.db import User, UserDatabase
from miramedia.auth.errors import ErrorCode
from miramedia.auth.passwords import password_hasher, verify_and_update_password
from miramedia.auth.token_scopes import TOKEN_SCOPE_SESSION, token_scope
from miramedia.auth.users import (
    CurrentInteractiveUserDep,
    bearer_transport,
    cookie_transport,
    current_superuser,
    invalidate_auth_cache,
    session_token_hash,
)
from miramedia.core.schemas import ResponseModel
from miramedia.database import DbSessionDependency, release_session_before_external_io
from miramedia.exceptions import NotFoundError

log = logging.getLogger(__name__)

router = APIRouter(tags=["users"])

Code = Annotated[
    str, Field(min_length=1, max_length=second_factor.CODE_MAX_LENGTH, repr=False)
]
CurrentPassword = Annotated[str, Field(min_length=1, max_length=1024, repr=False)]


class SecondFactorStatus(ResponseModel):
    enabled: bool
    confirmed_at: datetime | None
    recovery_codes_left: int


class SecondFactorSetupRequest(BaseModel):
    current_password: CurrentPassword


class SecondFactorSetup(ResponseModel):
    secret: str
    uri: str


class SecondFactorCode(BaseModel):
    code: Code


class SecondFactorChange(BaseModel):
    """The password and a code of the app, or a recovery code."""

    current_password: CurrentPassword
    code: Code


class RecoveryCodes(ResponseModel):
    recovery_codes: list[str]


class SessionRead(ResponseModel):
    id: uuid.UUID
    user_agent: str | None
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    current: bool


class EndedSessions(ResponseModel):
    ended: int


async def _status(db: DbSessionDependency, user_id: uuid.UUID) -> SecondFactorStatus:
    factor = await second_factor.get_factor(db, user_id)
    return SecondFactorStatus(
        enabled=factor is not None,
        confirmed_at=factor.confirmed_at if factor else None,
        recovery_codes_left=len(factor.recovery_codes) if factor else 0,
    )


async def _require_password(db: DbSessionDependency, user: User, password: str) -> None:
    await release_session_before_external_io(db)
    verified, _ = await verify_and_update_password(
        password_hasher, password, user.hashed_password
    )
    if not verified:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail=ErrorCode.UPDATE_USER_INVALID_CURRENT_PASSWORD,
        )


async def _require_password_and_code(
    db: DbSessionDependency, user: User, body: SecondFactorChange
) -> None:
    second_factor.attempt_limiter.check(str(user.id))
    await _require_password(db, user, body.current_password)
    if not await second_factor.use_code(db, user.id, body.code):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail=ErrorCode.SECOND_FACTOR_INVALID_CODE
        )


@router.get("/users/me/second-factor")
@token_scope(TOKEN_SCOPE_SESSION)
async def get_my_second_factor(
    db: DbSessionDependency, user: CurrentInteractiveUserDep
) -> SecondFactorStatus:
    return await _status(db, user.id)


@router.post("/users/me/second-factor")
@token_scope(TOKEN_SCOPE_SESSION)
async def start_my_second_factor(
    body: SecondFactorSetupRequest,
    db: DbSessionDependency,
    user: CurrentInteractiveUserDep,
) -> SecondFactorSetup:
    """Make a new secret. The login asks for a code only after the confirmation."""
    second_factor.attempt_limiter.check(str(user.id))
    await _require_password(db, user, body.current_password)
    secret = await second_factor.begin_setup(db, user.id)
    return SecondFactorSetup(
        secret=secret, uri=second_factor.setup_uri(secret, user.email)
    )


@router.post("/users/me/second-factor/confirm")
@token_scope(TOKEN_SCOPE_SESSION)
async def confirm_my_second_factor(
    body: SecondFactorCode,
    db: DbSessionDependency,
    user: CurrentInteractiveUserDep,
) -> RecoveryCodes:
    """Turn the second factor on. The answer shows the recovery codes one time."""
    second_factor.attempt_limiter.check(str(user.id))
    codes = await second_factor.confirm_setup(db, user.id, body.code)
    if codes is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail=ErrorCode.SECOND_FACTOR_INVALID_CODE
        )
    log.info("User %s turned on two-factor authentication", user.id)
    return RecoveryCodes(recovery_codes=codes)


@router.post("/users/me/second-factor/recovery-codes")
@token_scope(TOKEN_SCOPE_SESSION)
async def replace_my_recovery_codes(
    body: SecondFactorChange,
    db: DbSessionDependency,
    user: CurrentInteractiveUserDep,
) -> RecoveryCodes:
    """Make new recovery codes. The old codes stop."""
    await _require_password_and_code(db, user, body)
    return RecoveryCodes(
        recovery_codes=await second_factor.replace_recovery_codes(db, user.id)
    )


@router.post("/users/me/second-factor/disable", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(TOKEN_SCOPE_SESSION)
async def disable_my_second_factor(
    body: SecondFactorChange,
    db: DbSessionDependency,
    user: CurrentInteractiveUserDep,
) -> None:
    await _require_password_and_code(db, user, body)
    await second_factor.remove_factor(db, user.id)
    log.info("User %s turned off two-factor authentication", user.id)


@router.get("/users/{user_id}/second-factor", dependencies=[Depends(current_superuser)])
@token_scope(TOKEN_SCOPE_SESSION)
async def get_user_second_factor(
    user_id: uuid.UUID, db: DbSessionDependency
) -> SecondFactorStatus:
    return await _status(db, user_id)


@router.delete(
    "/users/{user_id}/second-factor",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(current_superuser)],
)
@token_scope(TOKEN_SCOPE_SESSION)
async def remove_user_second_factor(
    user_id: uuid.UUID, db: DbSessionDependency
) -> None:
    """For a user who lost the authenticator app and the recovery codes."""
    await second_factor.remove_factor(db, user_id)
    log.info("An administrator turned off the second factor of user %s", user_id)


def _current_token_hashes(
    bearer_token: Annotated[str | None, Depends(bearer_transport.scheme)],
    cookie_token: Annotated[str | None, Depends(cookie_transport.scheme)],
) -> set[str]:
    return {session_token_hash(t) for t in (bearer_token, cookie_token) if t}


CurrentTokenHashesDep = Annotated[set[str], Depends(_current_token_hashes)]


@router.get("/users/me/sessions")
@token_scope(TOKEN_SCOPE_SESSION)
async def list_my_sessions(
    db: DbSessionDependency,
    user: CurrentInteractiveUserDep,
    current: CurrentTokenHashesDep,
) -> list[SessionRead]:
    return [
        SessionRead(
            id=row.id,
            user_agent=row.user_agent,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
            expires_at=row.expires_at,
            current=row.token_hash in current,
        )
        for row in await UserDatabase(db).list_sessions(user.id)
    ]


@router.delete(
    "/users/me/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT
)
@token_scope(TOKEN_SCOPE_SESSION)
async def end_my_session(
    session_id: uuid.UUID, db: DbSessionDependency, user: CurrentInteractiveUserDep
) -> None:
    users = UserDatabase(db)
    for row in await users.list_sessions(user.id):
        if row.id == session_id:
            await users.revoke_session(row.token_hash, row.expires_at)
            invalidate_auth_cache(user.id)
            return
    msg = "Session not found"
    raise NotFoundError(msg)


@router.post("/users/me/sessions/end-others")
@token_scope(TOKEN_SCOPE_SESSION)
async def end_my_other_sessions(
    db: DbSessionDependency,
    user: CurrentInteractiveUserDep,
    current: CurrentTokenHashesDep,
) -> EndedSessions:
    """End each session of the user, except the session of this request."""
    users = UserDatabase(db)
    others = [
        (row.token_hash, row.expires_at)
        for row in await users.list_sessions(user.id)
        if row.token_hash not in current
    ]
    for token_hash, expires_at in others:
        await users.revoke_session(token_hash, expires_at)
    invalidate_auth_cache(user.id)
    return EndedSessions(ended=len(others))
