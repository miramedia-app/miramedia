from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from miramedia.auth.token_scopes import SCOPE_LIBRARY_WRITE, SCOPE_OPS_READ, token_scope
from miramedia.auth.users import SuperuserDep, current_superuser
from miramedia.encode.dependencies import encode_preview_service_dep, encode_service_dep
from miramedia.encode.preview_schemas import (
    EncodePreviewCreate,
    EncodePreviewHeader,
    EncodePreviewItemsPage,
    EncodePreviewList,
)
from miramedia.encode.schemas import EncodeJobList, EncodeJobRead, EncodeStatus
from miramedia.encode.service import publish_encode_update

router = APIRouter(
    prefix="/encode", tags=["encode"], dependencies=[Depends(current_superuser)]
)

_ENCODE_STATUSES = frozenset({"pending", "running", "completed", "failed", "cancelled"})
_ENCODE_GROUPS: dict[Literal["active", "history"], tuple[str, ...]] = {
    "active": ("pending", "running"),
    "history": ("completed", "failed", "cancelled"),
}


@router.get("/jobs", response_model=EncodeJobList)
@token_scope(SCOPE_OPS_READ)
async def list_encode_jobs(
    service: encode_service_dep,
    state: Annotated[str | None, Query(alias="status")] = None,
    group: Annotated[Literal["active", "history"] | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(gt=0, le=200)] = 50,
) -> EncodeJobList:
    if state and state not in _ENCODE_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid encode status")
    if state and group is not None:
        raise HTTPException(status_code=422, detail="Specify status or group, not both")
    rows, total = await service.list_jobs(
        status=None if group is not None else state,
        statuses=_ENCODE_GROUPS[group] if group is not None else None,
        offset=offset,
        limit=limit,
    )
    titles = await service.job_titles(rows)
    return EncodeJobList(
        items=[
            EncodeJobRead.model_validate(row).model_copy(
                update={"title": titles.get((row.kind, row.file_id))}
            )
            for row in rows
        ],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/jobs/{job_id}", response_model=EncodeJobRead)
@token_scope(SCOPE_OPS_READ)
async def get_encode_job(job_id: UUID, service: encode_service_dep) -> EncodeJobRead:
    row = await service.get_job(job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Encode job not found")
    return EncodeJobRead.model_validate(row)


@router.get("/status", response_model=EncodeStatus)
@token_scope(SCOPE_OPS_READ)
async def get_encode_status(service: encode_service_dep) -> EncodeStatus:
    return await service.status()


@router.post("/scan", status_code=status.HTTP_202_ACCEPTED)
@token_scope(SCOPE_LIBRARY_WRITE)
async def scan_encode_library(service: encode_service_dep) -> dict[str, str]:  # noqa: ARG001
    # Queue the scan asynchronously on the worker loop's scheduler lane.
    from miramedia.scheduler import scan_encode_queue_task

    await scan_encode_queue_task.enqueue()
    return {"status": "accepted"}


@router.post("/queue/pause", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_LIBRARY_WRITE)
async def pause_encode_queue(service: encode_service_dep) -> Response:
    await service.set_paused(True)
    await service.commit()
    publish_encode_update(None)
    return Response(status_code=204)


@router.post("/queue/resume", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_LIBRARY_WRITE)
async def resume_encode_queue(service: encode_service_dep) -> Response:
    await service.set_paused(False)
    await service.commit()
    publish_encode_update(None)
    return Response(status_code=204)


@router.post("/jobs/{job_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_LIBRARY_WRITE)
async def cancel_encode_job(job_id: UUID, service: encode_service_dep) -> Response:
    if not await service.cancel(job_id):
        raise HTTPException(status_code=404, detail="Active encode job not found")
    await service.commit()
    publish_encode_update(job_id)
    return Response(status_code=204)


@router.post(
    "/previews",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=EncodePreviewHeader,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def create_encode_preview(
    body: EncodePreviewCreate,
    user: SuperuserDep,
    service: encode_preview_service_dep,
) -> EncodePreviewHeader:
    return await service.create(user.id, body)


@router.get("/previews", response_model=EncodePreviewList)
@token_scope(SCOPE_OPS_READ)
async def list_encode_previews(
    user: SuperuserDep,
    service: encode_preview_service_dep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
) -> EncodePreviewList:
    return await service.list_headers(user.id, offset=offset, limit=limit)


@router.get("/previews/{preview_id}", response_model=EncodePreviewHeader)
@token_scope(SCOPE_OPS_READ)
async def get_encode_preview(
    preview_id: UUID,
    user: SuperuserDep,
    service: encode_preview_service_dep,
) -> EncodePreviewHeader:
    return await service.get_header(user.id, preview_id)


@router.get("/previews/{preview_id}/items", response_model=EncodePreviewItemsPage)
@token_scope(SCOPE_OPS_READ)
async def list_encode_preview_items(
    preview_id: UUID,
    user: SuperuserDep,
    service: encode_preview_service_dep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> EncodePreviewItemsPage:
    return await service.list_items(user.id, preview_id, offset=offset, limit=limit)


@router.get("/previews/{preview_id}/export", response_class=Response)
@token_scope(SCOPE_OPS_READ)
async def export_encode_preview(
    preview_id: UUID,
    user: SuperuserDep,
    service: encode_preview_service_dep,
) -> Response:
    """The report as CSV. It has stored facts only, and no path."""
    content = await service.export_csv(user.id, preview_id)
    name = f"miramedia-encode-preview-{preview_id}.csv"
    return Response(
        content,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.post(
    "/previews/{preview_id}/cancel",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=EncodePreviewHeader,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def cancel_encode_preview(
    preview_id: UUID,
    user: SuperuserDep,
    service: encode_preview_service_dep,
) -> EncodePreviewHeader:
    return await service.cancel(user.id, preview_id)


@router.post("/jobs/{job_id}/retry", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_LIBRARY_WRITE)
async def retry_encode_job(job_id: UUID, service: encode_service_dep) -> Response:
    if not await service.retry(job_id):
        row = await service.get_job(job_id)
        if row is not None and row.status in {"pending", "running"}:
            raise HTTPException(
                status_code=409, detail="File already has an active encode"
            )
        if row is not None and await service.has_active_file(
            row.kind, row.file_id, exclude_job_id=row.id
        ):
            raise HTTPException(
                status_code=409, detail="File already has an active encode"
            )
        raise HTTPException(
            status_code=404, detail="Failed or cancelled encode job not found"
        )
    await service.commit()
    publish_encode_update(job_id)
    return Response(status_code=204)
