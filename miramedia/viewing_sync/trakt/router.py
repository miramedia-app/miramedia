"""Connection of the own Trakt account."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from miramedia.auth.token_scopes import TOKEN_SCOPE_SESSION, token_scope
from miramedia.auth.users import CurrentInteractiveUserDep, CurrentUserDep
from miramedia.config import MiraMediaConfig
from miramedia.core.schemas import ResponseModel
from miramedia.database import DbSessionDependency, release_session_before_external_io
from miramedia.exceptions import (
    BadRequestError,
    ConflictError,
    ServiceUnavailableError,
)
from miramedia.rate_limit import SlidingWindowLimiter, effective_budget
from miramedia.viewing_sync.trakt.accounts import TraktAccount, save_account
from miramedia.viewing_sync.trakt.client import (
    TraktClient,
    TraktCodeRejectedError,
    TraktError,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/users/me/trakt", tags=["trakt"])
# The check runs each 5 seconds.
_limiter = SlidingWindowLimiter(effective_budget(30), 60.0)

TraktStatus = Literal["none", "connected", "lost"]


class TraktAccountRead(ResponseModel):
    status: TraktStatus
    connected_at: datetime | None


class TraktCodeRead(ResponseModel):
    device_code: str
    user_code: str
    verification_url: str
    expires_in: int
    interval: int


class TraktCodeCheck(BaseModel):
    device_code: Annotated[str, Field(min_length=1, max_length=200)]


def _client_id() -> str:
    cfg = MiraMediaConfig().viewing_sync
    if not cfg.enabled or not cfg.trakt.client_id:
        msg = "Trakt is off."
        raise ConflictError(msg)
    return cfg.trakt.client_id


async def _ask_trakt[T](client_id: str, ask: Callable[[TraktClient], T]) -> T:
    def run() -> T:
        with TraktClient(client_id) as client:
            return ask(client)

    try:
        return await asyncio.to_thread(run)
    except TraktCodeRejectedError as exc:
        raise BadRequestError(str(exc)) from None
    except TraktError as exc:
        raise ServiceUnavailableError(str(exc)) from None


def _read(account: TraktAccount | None) -> TraktAccountRead:
    if account is None:
        return TraktAccountRead(status="none", connected_at=None)
    return TraktAccountRead(
        status="connected" if account.access_token else "lost",
        connected_at=account.connected_at,
    )


@router.get("")
@token_scope(TOKEN_SCOPE_SESSION)
async def get_my_trakt_account(
    db: DbSessionDependency, user: CurrentUserDep
) -> TraktAccountRead:
    return _read(await db.get(TraktAccount, user.id))


@router.post("/code")
@token_scope(TOKEN_SCOPE_SESSION)
async def start_my_trakt_connection(
    db: DbSessionDependency, user: CurrentInteractiveUserDep
) -> TraktCodeRead:
    """Get a code. The user enters it on the Trakt website."""
    client_id = _client_id()
    _limiter.check(str(user.id))
    await release_session_before_external_io(db)
    code = await _ask_trakt(client_id, TraktClient.start_device)
    if not code.verification_url.startswith("https://"):
        msg = "Trakt sent an address that is not safe."
        raise ServiceUnavailableError(msg)
    return TraktCodeRead.model_validate(code, from_attributes=True)


@router.post("/check")
@token_scope(TOKEN_SCOPE_SESSION)
async def check_my_trakt_connection(
    data: TraktCodeCheck, db: DbSessionDependency, user: CurrentInteractiveUserDep
) -> TraktAccountRead:
    """Ask Trakt whether the user entered the code. If yes, save the connection."""
    client_id = _client_id()
    user_id = user.id
    _limiter.check(str(user_id))
    await release_session_before_external_io(db)
    tokens = await _ask_trakt(
        client_id, lambda client: client.poll_device(data.device_code)
    )
    if tokens is None:
        return TraktAccountRead(status="none", connected_at=None)
    await save_account(db, user_id, tokens)
    return _read(await db.get(TraktAccount, user_id))


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(TOKEN_SCOPE_SESSION)
async def delete_my_trakt_connection(
    db: DbSessionDependency, user: CurrentInteractiveUserDep
) -> None:
    """Remove the connection. The imported plays stay."""
    account = await db.get(TraktAccount, user.id)
    if account is None:
        return
    access_token = account.access_token
    await db.delete(account)
    await db.commit()
    client_id = MiraMediaConfig().viewing_sync.trakt.client_id
    if access_token and client_id:
        try:
            await _ask_trakt(client_id, lambda client: client.revoke(access_token))
        except ServiceUnavailableError:
            log.info("Trakt did not confirm the end of a connection")
