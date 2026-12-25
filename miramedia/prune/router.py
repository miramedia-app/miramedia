from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia import database
from miramedia.auth.token_scopes import SCOPE_LIBRARY_WRITE, SCOPE_OPS_READ, token_scope
from miramedia.auth.users import current_superuser
from miramedia.config import MiraMediaConfig
from miramedia.core.schemas import ResponseModel
from miramedia.database import DbSessionDependency
from miramedia.prune import replaced
from miramedia.prune.dependencies import prune_service_dep
from miramedia.prune.repository import PruneRepository
from miramedia.prune.schemas import (
    DeleteReplacedRequest,
    DeleteReplacedResult,
    PrunePreview,
    PrunePreviewItem,
    PruneRunRead,
    RecycledTitle,
    ReplacedFileRead,
)

router = APIRouter(
    prefix="/prune", tags=["prune"], dependencies=[Depends(current_superuser)]
)


def _sessionmaker() -> async_sessionmaker[AsyncSession]:
    factory = database.SessionLocalBackground
    if factory is None:
        msg = "Background database session is not initialized"
        raise RuntimeError(msg)
    return factory


class QueuedResponse(ResponseModel):
    queued: bool


@router.get("/preview")
@token_scope(SCOPE_OPS_READ)
async def preview_prune(
    service: prune_service_dep,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> PrunePreview:
    plan, _candidates, free = await service.preview()
    selected = [
        PrunePreviewItem(
            kind=item.kind,
            media_id=item.media_id,
            title=item.title,
            size_bytes=item.size_bytes,
            reason=plan.reasons.get(item.media_id, "eligible"),
        )
        for item in plan.selected[:limit]
    ]
    return PrunePreview(
        eligible_count=len(plan.eligible),
        selected=selected,
        volumes=[
            {"path": path, "free_bytes": bytes_free}
            for path, bytes_free in free.items()
        ],
    )


@router.get("/runs")
@token_scope(SCOPE_OPS_READ)
async def list_prune_runs(
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> list[PruneRunRead]:
    async with _sessionmaker()() as db:
        rows = await PruneRepository(db).list_runs(limit)
        return [PruneRunRead.model_validate(row) for row in rows]


@router.get("/recycle-bin")
@token_scope(SCOPE_OPS_READ)
async def list_recycled_titles(service: prune_service_dep) -> list[RecycledTitle]:
    return [
        RecycledTitle(size_bytes=size, **entry.model_dump(exclude={"folder", "rows"}))
        for entry, size in await service.list_recycled()
    ]


@router.post("/recycle-bin/{entry_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_LIBRARY_WRITE)
async def restore_recycled_title(
    entry_id: UUID, service: prune_service_dep, db: DbSessionDependency
) -> None:
    """Put the files of a deleted title back into the library."""
    await service.restore_recycled(db, entry_id)


@router.delete("/recycle-bin/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_LIBRARY_WRITE)
async def delete_recycled_title(entry_id: UUID, service: prune_service_dep) -> None:
    """Delete the files of one entry now."""
    await service.delete_recycled(entry_id)


@router.get("/replaced")
@token_scope(SCOPE_OPS_READ)
async def list_replaced_files() -> list[ReplacedFileRead]:
    """List the files that stay although a better file of the title exists."""
    return [
        ReplacedFileRead.model_validate(file)
        for file in await replaced.list_replaced(MiraMediaConfig())
    ]


@router.post("/replaced/delete")
@token_scope(SCOPE_LIBRARY_WRITE)
async def delete_replaced_files(body: DeleteReplacedRequest) -> DeleteReplacedResult:
    """Delete the selected replaced files, or move them to the recycle bin."""
    config = MiraMediaConfig()
    wanted = set(body.file_ids)
    files = [
        file for file in await replaced.list_replaced(config) if file.file_id in wanted
    ]
    deleted, freed, failed = await replaced.delete_replaced(files, config)
    failed |= dict.fromkeys(
        wanted - {file.file_id for file in files},
        "no better file replaces this file now",
    )
    return DeleteReplacedResult(deleted_count=deleted, freed_bytes=freed, failed=failed)


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
@token_scope(SCOPE_LIBRARY_WRITE)
async def enqueue_prune() -> QueuedResponse:
    from miramedia.scheduler import prune_task

    await prune_task.enqueue(trigger="manual")
    return QueuedResponse(queued=True)
