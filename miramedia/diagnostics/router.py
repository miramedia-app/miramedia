"""Superuser-only diagnostics routes."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from starlette import status

from miramedia.auth.token_scopes import (
    SCOPE_LIBRARY_WRITE,
    SCOPE_OPS_READ,
    token_scope,
)
from miramedia.auth.users import SuperuserDep, current_superuser
from miramedia.core.schemas import QueuedResponse
from miramedia.database import DbSessionDependency
from miramedia.diagnostics.database import get_database_diagnostics
from miramedia.diagnostics.notifications import (
    SessionFactory,
    background_session_factory,
    get_notification_delivery_diagnostics,
)
from miramedia.diagnostics.recovery import get_recovery_report
from miramedia.diagnostics.scheduler import get_scheduler_diagnostics
from miramedia.diagnostics.schemas import (
    DiagnosticsDatabase,
    DiagnosticsNotificationDelivery,
    DiagnosticsScheduler,
    RecoveryReport,
)
from miramedia.encode.schemas import EncodeStatus
from miramedia.encode.service import EncodeService
from miramedia.exceptions import NotFoundError
from miramedia.storage.dependencies import (
    storage_health_service_dep,
    storage_repair_service_dep,
)
from miramedia.storage.schemas import (
    PaginatedStorageHealthFiles,
    StorageHealthFile,
    StorageHealthSummary,
    StorageRepairRequest,
)
from miramedia.storage.states import ListFilterState
from miramedia.torrents.integrity import (
    INTEGRITY_MISMATCH_DEFAULT_LIMIT,
    INTEGRITY_MISMATCH_MAX_LIMIT,
)

router = APIRouter(
    prefix="/diagnostics",
    tags=["diagnostics"],
    dependencies=[Depends(current_superuser)],
)


@router.get("/storage", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_OPS_READ)
async def get_diagnostics_storage(
    service: storage_health_service_dep,
) -> StorageHealthSummary:
    return await service.get_summary()


@router.get("/storage/files", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_OPS_READ)
async def list_diagnostics_storage_files(
    service: storage_health_service_dep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[
        int, Query(gt=0, le=INTEGRITY_MISMATCH_MAX_LIMIT)
    ] = INTEGRITY_MISMATCH_DEFAULT_LIMIT,
    state: Annotated[ListFilterState | None, Query()] = None,
    media_type: Annotated[Literal["show", "movie"] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200, pattern=r"^[^\x00]*$")] = None,
) -> PaginatedStorageHealthFiles:
    return await service.list_files(
        offset=offset,
        limit=limit,
        state=state,
        media_type=media_type,
        q=q,
    )


@router.get(
    "/storage/files/{media_type}/{file_id}",
    status_code=status.HTTP_200_OK,
)
@token_scope(SCOPE_OPS_READ)
async def get_diagnostics_storage_file(
    media_type: Literal["show", "movie"],
    file_id: UUID,
    service: storage_health_service_dep,
) -> StorageHealthFile:
    try:
        return await service.get_file(media_type=media_type, file_id=file_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


@router.post("/storage/check", status_code=status.HTTP_202_ACCEPTED)
@token_scope(SCOPE_LIBRARY_WRITE)
async def check_diagnostics_storage() -> QueuedResponse:
    """Look for missing files now, not at the next daily check."""
    from miramedia.scheduler import check_missing_files_task

    await check_missing_files_task.enqueue()
    return QueuedResponse(queued=True)


@router.post(
    "/storage/files/{media_type}/{file_id}/repair",
    status_code=status.HTTP_204_NO_CONTENT,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def repair_diagnostics_storage_file(
    media_type: Literal["show", "movie"],
    file_id: UUID,
    body: StorageRepairRequest,
    user: SuperuserDep,
    service: storage_repair_service_dep,
) -> None:
    """Repair one record. A repair never deletes a file."""
    await service.repair(
        media_type=media_type, file_id=file_id, action=body.action, user_id=user.id
    )


@router.get("/database", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_OPS_READ)
async def get_diagnostics_database(
    db: DbSessionDependency,
) -> DiagnosticsDatabase:
    return await get_database_diagnostics(db)


@router.get("/scheduler", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_OPS_READ)
async def get_diagnostics_scheduler(
    db: DbSessionDependency,
) -> DiagnosticsScheduler:
    return await get_scheduler_diagnostics(db)


@router.get("/notifications", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_OPS_READ)
async def get_diagnostics_notifications(
    factory: Annotated[SessionFactory | None, Depends(background_session_factory)],
) -> DiagnosticsNotificationDelivery:
    return await get_notification_delivery_diagnostics(factory)


@router.get("/recovery", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_OPS_READ)
async def get_diagnostics_recovery(db: DbSessionDependency) -> RecoveryReport:
    """What a backup needs, and which versions fit together. It makes no backup."""
    return await get_recovery_report(db)


@router.get("/encode", status_code=status.HTTP_200_OK)
@token_scope(SCOPE_OPS_READ)
async def get_diagnostics_encode(db: DbSessionDependency) -> EncodeStatus:
    return await EncodeService(db).status()
