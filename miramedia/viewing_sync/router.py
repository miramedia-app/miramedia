"""Results and controls of viewing sync, and the message that starts a run."""

import asyncio
import hmac
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)

from miramedia.auth.token_scopes import (
    SCOPE_LIBRARY_WRITE,
    SCOPE_OPS_READ,
    TOKEN_SCOPE_PUBLIC,
    token_scope,
)
from miramedia.auth.users import current_superuser
from miramedia.config import MiraMediaConfig
from miramedia.core.schemas import QueuedResponse, ResponseModel
from miramedia.database import DbSessionDependency
from miramedia.exceptions import ConflictError, NotFoundError, UnauthorizedError
from miramedia.rate_limit import SlidingWindowLimiter, effective_budget
from miramedia.viewing_sync.config import JellyfinViewingSyncConfig
from miramedia.viewing_sync.jellyfin.client import JellyfinError, JellyfinUser
from miramedia.viewing_sync.redact import redact_secret_text
from miramedia.viewing_sync.repository import ViewingSyncRepository
from miramedia.viewing_sync.schemas import (
    ProposalAction,
    QuarantineReason,
    ViewingProposalRead,
    ViewingQuarantineRead,
    ViewingSyncRunRead,
)
from miramedia.viewing_sync.service import open_client

router = APIRouter(
    prefix="/viewing-sync",
    tags=["viewing-sync"],
    dependencies=[Depends(current_superuser)],
)

# The media server has no account, so this route is not for administrators only.
webhook_router = APIRouter(prefix="/viewing-sync", tags=["viewing-sync"])

_webhook_limiter = SlidingWindowLimiter(effective_budget(120), 60.0)
# A server sends many messages for one play. One run reads all their changes.
_WEBHOOK_DELAY_SECONDS = 30

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


class ExternalUserRead(ResponseModel):
    id: str
    name: str


@router.get("/runs")
@token_scope(SCOPE_OPS_READ)
async def list_viewing_sync_runs(
    db: DbSessionDependency, limit: Annotated[int, Query(ge=1, le=100)] = 10
) -> list[ViewingSyncRunRead]:
    rows = await ViewingSyncRepository(db).list_runs(limit)
    return [ViewingSyncRunRead.model_validate(row) for row in rows]


@router.get("/proposals")
@token_scope(SCOPE_OPS_READ)
async def list_viewing_sync_proposals(
    db: DbSessionDependency,
    response: Response,
    action: ProposalAction | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> list[ViewingProposalRead]:
    """List the stored proposals, newest first. ``X-Total-Count`` has the total."""
    rows, total = await ViewingSyncRepository(db).list_proposals(
        action=action, limit=limit, offset=offset
    )
    response.headers["X-Total-Count"] = str(total)
    return rows


@router.get("/quarantine")
@token_scope(SCOPE_OPS_READ)
async def list_viewing_sync_quarantine(
    db: DbSessionDependency,
    response: Response,
    reason: QuarantineReason | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> list[ViewingQuarantineRead]:
    """List the items without a match, newest first. ``X-Total-Count`` has the total."""
    rows, total = await ViewingSyncRepository(db).list_quarantine(
        reason=reason, limit=limit, offset=offset
    )
    response.headers["X-Total-Count"] = str(total)
    return [ViewingQuarantineRead.model_validate(row) for row in rows]


def _read_users(cfg: JellyfinViewingSyncConfig) -> list[JellyfinUser]:
    with open_client(cfg) as client:
        return client.list_users()


@router.get("/jellyfin-users")
@token_scope(SCOPE_OPS_READ)
async def list_jellyfin_users() -> list[ExternalUserRead]:
    """Ask the configured Jellyfin or Emby server for its users."""
    cfg = MiraMediaConfig().viewing_sync.jellyfin
    try:
        users = await asyncio.to_thread(_read_users, cfg)
    except JellyfinError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            detail=redact_secret_text(str(exc), api_key=cfg.api_key),
        ) from None
    return [ExternalUserRead(id=user.id, name=user.name) for user in users]


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
@token_scope(SCOPE_LIBRARY_WRITE)
async def enqueue_viewing_sync() -> QueuedResponse:
    if not MiraMediaConfig().viewing_sync.enabled:
        msg = "Viewing sync is off."
        raise ConflictError(msg)
    from miramedia.scheduler import jellyfin_viewing_state_dry_run_task

    await jellyfin_viewing_state_dry_run_task.enqueue()
    return QueuedResponse(queued=True)


@webhook_router.post("/webhook", status_code=status.HTTP_202_ACCEPTED)
@token_scope(TOKEN_SCOPE_PUBLIC)
async def receive_viewing_sync_webhook(
    request: Request,
    header: Annotated[str, Header(alias="X-MiraMedia-Secret")] = "",
    secret: Annotated[str, Query(max_length=200)] = "",
) -> QueuedResponse:
    """Read the external server soon. The content of the message is not used.

    Emby cannot send a header, so the secret can also be in the address. The logs
    leave out the query of an address.
    """
    _webhook_limiter.check(request.client.host if request.client else "unknown")
    cfg = MiraMediaConfig().viewing_sync
    expected = cfg.jellyfin.webhook_secret
    if not cfg.enabled or not expected:
        msg = "The viewing sync webhook is off."
        raise NotFoundError(msg)
    if not hmac.compare_digest((header or secret).encode(), expected.encode()):
        msg = "The secret is wrong."
        raise UnauthorizedError(msg)
    from miramedia.scheduler import jellyfin_viewing_state_dry_run_task

    await jellyfin_viewing_state_dry_run_task.enqueue_once(_WEBHOOK_DELAY_SECONDS)
    return QueuedResponse(queued=True)
