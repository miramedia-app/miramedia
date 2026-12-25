"""Results and controls of viewing sync, for administrators."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from miramedia.auth.token_scopes import SCOPE_LIBRARY_WRITE, SCOPE_OPS_READ, token_scope
from miramedia.auth.users import current_superuser
from miramedia.config import MiraMediaConfig
from miramedia.core.schemas import ResponseModel
from miramedia.database import DbSessionDependency
from miramedia.viewing_sync.config import JellyfinViewingSyncConfig
from miramedia.viewing_sync.jellyfin.client import (
    JellyfinClient,
    JellyfinError,
    JellyfinUser,
)
from miramedia.viewing_sync.redact import redact_secret_text
from miramedia.viewing_sync.repository import ViewingSyncRepository
from miramedia.viewing_sync.schemas import (
    ProposalAction,
    QuarantineReason,
    ViewingProposalRead,
    ViewingQuarantineRead,
    ViewingSyncRunRead,
)

router = APIRouter(
    prefix="/viewing-sync",
    tags=["viewing-sync"],
    dependencies=[Depends(current_superuser)],
)

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


class QueuedResponse(ResponseModel):
    queued: bool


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
    with JellyfinClient(
        url=cfg.url,
        api_key=cfg.api_key,
        timeout_seconds=cfg.timeout_seconds,
        allow_private_network=cfg.allow_private_network,
        allow_insecure_transport=cfg.allow_insecure_transport,
    ) as client:
        return client.list_users()


@router.get("/jellyfin-users")
@token_scope(SCOPE_OPS_READ)
async def list_jellyfin_users() -> list[ExternalUserRead]:
    """Ask the configured Jellyfin server for its users."""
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
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Viewing sync is off.")
    from miramedia.scheduler import jellyfin_viewing_state_dry_run_task

    await jellyfin_viewing_state_dry_run_task.enqueue()
    return QueuedResponse(queued=True)
