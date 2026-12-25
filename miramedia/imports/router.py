"""HTTP routes for the unified imports view.

Mounted at ``/api/v1/imports``. Wraps existing torrent-import + library-scan
internals; does not duplicate their persistence logic.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from miramedia.auth.token_scopes import (
    SCOPE_DOWNLOADS_WRITE,
    SCOPE_LIBRARY_READ,
    token_scope,
)
from miramedia.auth.users import (
    CurrentUserDep,
    current_active_user,
    current_superuser,
)
from miramedia.imports.dependencies import imports_repository_dep, imports_service_dep
from miramedia.imports.repository import ScanClaimResult
from miramedia.imports.scan_resolve import (
    validate_scan_resolve_request,
    validate_scan_resolve_target,
)
from miramedia.imports.schemas import (
    IgnoredImportPathRead,
    IgnoreRequest,
    ImportCounts,
    ImportTab,
    PaginatedImports,
    ResolveImportTaskPayload,
    ResolveRequest,
    ResolveResult,
    ScanRunStatus,
    ScanTriggerResult,
)

router = APIRouter(prefix="/imports", tags=["imports"])


@router.get(
    "",
    status_code=status.HTTP_200_OK,
    # The rows contain server folder paths.
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_READ)
async def list_imports(
    service: imports_service_dep,
    tab: Annotated[ImportTab, Query()] = ImportTab.review,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(gt=0, le=200)] = 50,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> PaginatedImports:
    """One page of the tab. ``q`` keeps rows whose name, release title or path
    contains it as a lowercased substring; blank ``q`` lists the whole tab."""
    return await service.list_imports(
        tab=tab,
        offset=offset,
        limit=limit,
        include_integrity=True,
        q=q,
    )


@router.get(
    "/counts",
    status_code=status.HTTP_200_OK,
)
@token_scope(SCOPE_LIBRARY_READ)
async def get_counts(
    service: imports_service_dep, user: CurrentUserDep
) -> ImportCounts:
    return await service.get_counts(include_integrity=user.is_superuser)


@router.post(
    "/resolve",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def resolve_item(
    body: ResolveRequest,
    repository: imports_repository_dep,
) -> ResolveResult:
    """Queue an import resolution. Returns immediately; the worker performs
    the create + link work in the background so the user can keep
    interacting with the imports page while imports run."""
    from miramedia.imports.tasks import resolve_import_task

    if body.kind == "scan":
        if body.media_type is None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "media_type required for scan resolve",
            )
        validate_scan_resolve_target(body)
        cache_key = await validate_scan_resolve_request(repository, body)
        claim = await repository.claim_scan_cache_row(
            cache_key, media_type=body.media_type.value
        )
        if claim.result is ScanClaimResult.not_found:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "scan entry not found")
        if claim.result is ScanClaimResult.not_eligible:
            raise HTTPException(status.HTTP_409_CONFLICT, "scan entry not eligible")
        if claim.claim_token is None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "failed to queue import",
            )
        dispatch_body = body.model_copy(update={"id": cache_key})
        task_payload = ResolveImportTaskPayload(
            body=dispatch_body,
            scan_claim_token=claim.claim_token,
        )
        try:
            await resolve_import_task.enqueue(task_payload.model_dump(mode="json"))
        except Exception as exc:
            await repository.compensate_scan_cache_claim(
                cache_key,
                claim_token=claim.claim_token,
                error="Failed to queue import task. Press Import to retry.",
            )
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "failed to queue import",
            ) from exc
        return ResolveResult(ok=True, detail="queued")

    task_payload = ResolveImportTaskPayload(body=body)
    await resolve_import_task.enqueue(task_payload.model_dump(mode="json"))
    return ResolveResult(ok=True, detail="queued")


@router.post(
    "/ignore",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def ignore_item(
    body: IgnoreRequest, service: imports_service_dep
) -> ResolveResult:
    return await service.ignore(body)


@router.get(
    "/ignored",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_READ)
async def list_ignored_paths(
    repository: imports_repository_dep,
) -> list[IgnoredImportPathRead]:
    return [
        IgnoredImportPathRead.model_validate(row)
        for row in await repository.list_ignored_path_rows()
    ]


@router.delete(
    "/ignored/{ignored_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def unignore_path(
    ignored_id: uuid.UUID,
    repository: imports_repository_dep,
) -> None:
    """Allow the folder to reappear after the next library scan.

    This call does not import the folder automatically.
    """
    await repository.remove_ignored_path(ignored_id)


@router.post(
    "/scan",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def trigger_scan(service: imports_service_dep) -> ScanTriggerResult:
    return await service.trigger_scan()


@router.get(
    "/scan/status",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_active_user)],
)
@token_scope(SCOPE_LIBRARY_READ)
async def get_scan_status(service: imports_service_dep) -> ScanRunStatus:
    return await service.get_scan_status()


@router.delete(
    "/scan/cache",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_DOWNLOADS_WRITE)
async def clear_scan_cache(repository: imports_repository_dep) -> ResolveResult:
    """Wipe the persisted ``scan_result_cache`` table.

    Lets the user recover from a poisoned cache (e.g. terminal ``imported``
    rows left behind by a prior bad auto-import sweep) without dropping into
    psql. After clearing, the next library scan rebuilds the cache from
    scratch and any previously-stuck Pending / Imported entries re-evaluate
    against the current matching logic.
    """
    await repository.replace_scan_cache([])
    return ResolveResult(ok=True, detail="cleared")
