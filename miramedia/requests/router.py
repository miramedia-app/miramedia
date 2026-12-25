import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from miramedia.auth.token_scopes import (
    SCOPE_LIBRARY_READ,
    SCOPE_LIBRARY_WRITE,
    token_scope,
)
from miramedia.auth.users import (
    CurrentUserDep,
    SuperuserDep,
    User,
    current_active_user,
)
from miramedia.requests.dependencies import (
    request_service_dep,
    require_requests_enabled,
)
from miramedia.requests.schemas import (
    MediaRequest,
    MediaRequestCount,
    MediaRequestCreate,
    MediaRequestId,
    MediaRequestUpdate,
    MediaType,
    RequestStatus,
)
from miramedia.requests.service import RequestService

log = logging.getLogger(__name__)

router = APIRouter(
    prefix="/requests",
    tags=["requests"],
    dependencies=[
        Depends(require_requests_enabled),
        Depends(current_active_user),
    ],
)


# --------------------------------
# LIST / COUNT
# --------------------------------


@router.get(
    "",
    responses={
        200: {
            "headers": {
                "X-Total-Count": {
                    "description": (
                        "Count of requests that match the owner, status, and "
                        "media type filters, before pagination."
                    ),
                    "schema": {"type": "integer", "minimum": 0},
                }
            }
        }
    },
)
@token_scope(SCOPE_LIBRARY_READ)
async def list_requests(
    request_service: request_service_dep,
    user: CurrentUserDep,
    response: Response,
    request_status: Annotated[RequestStatus | None, Query(alias="status")] = None,
    media_type: Annotated[MediaType | None, Query()] = None,
    mine: Annotated[bool, Query()] = False,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[MediaRequest]:
    """List one page of requests.

    The body stays a JSON array. ``limit`` defaults to 100 (min 1, max 500)
    and ``offset`` defaults to 0. ``X-Total-Count`` is the filtered total
    before that page, not the global pending count. ``q`` matches a part of the
    title.
    """
    if user.is_superuser and not mine:
        requested_by = None
    else:
        requested_by = UUID(str(user.id))
    rows = await request_service.list_requests(
        status=request_status,
        media_type=media_type,
        requested_by_id=requested_by,
        search=q,
        limit=limit,
        offset=offset,
    )
    total = await request_service.count_requests(
        status=request_status,
        media_type=media_type,
        requested_by_id=requested_by,
        search=q,
    )
    response.headers["X-Total-Count"] = str(total)
    return rows


@router.get("/count")
@token_scope(SCOPE_LIBRARY_READ)
async def get_pending_count(
    request_service: request_service_dep,
    user: CurrentUserDep,
) -> MediaRequestCount:
    pending = await request_service.count_requests(
        status=RequestStatus.pending,
        requested_by_id=None if user.is_superuser else UUID(str(user.id)),
    )
    return MediaRequestCount(pending=pending)


# --------------------------------
# CRUD
# --------------------------------


async def _start_fulfillment() -> None:
    try:
        from miramedia.scheduler import fulfill_approved_requests_task

        await fulfill_approved_requests_task.enqueue()
    except Exception:
        log.warning("Could not trigger immediate request fulfillment task")


@router.post("", status_code=status.HTTP_201_CREATED)
@token_scope(SCOPE_LIBRARY_WRITE)
async def create_request(
    data: MediaRequestCreate,
    request_service: request_service_dep,
    user: CurrentUserDep,
) -> MediaRequest:
    result = await request_service.create_request(
        data=data,
        requested_by_id=UUID(str(user.id)),
        is_superuser=user.is_superuser,
    )
    if result.status == RequestStatus.approved:
        await _start_fulfillment()
    return result


async def _authorize_owner(
    request_service: RequestService, request_id: MediaRequestId, user: User
) -> MediaRequest:
    """Load a request and enforce owner-or-superuser access.

    Non-owners get 404 (not 403) so they can't enumerate other users'
    request IDs. Without this, any authenticated user could read, edit, or
    delete another user's request by guessing its UUID — the router only
    gated on ``current_active_user``, and the native provider ignored the
    ``user_id`` threaded into update.
    """
    req = await request_service.get_request(request_id)
    if not user.is_superuser and req.requested_by_id != UUID(str(user.id)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Request not found"
        )
    return req


@router.get("/{request_id}")
@token_scope(SCOPE_LIBRARY_READ)
async def get_request(
    request_id: MediaRequestId,
    request_service: request_service_dep,
    user: CurrentUserDep,
) -> MediaRequest:
    return await _authorize_owner(request_service, request_id, user)


@router.put("/{request_id}")
@token_scope(SCOPE_LIBRARY_WRITE)
async def update_request(
    request_id: MediaRequestId,
    data: MediaRequestUpdate,
    request_service: request_service_dep,
    user: CurrentUserDep,
) -> MediaRequest:
    await _authorize_owner(request_service, request_id, user)
    return await request_service.update_request(request_id, data, UUID(str(user.id)))


@router.delete(
    "/{request_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def delete_request(
    request_id: MediaRequestId,
    request_service: request_service_dep,
    user: CurrentUserDep,
) -> None:
    await _authorize_owner(request_service, request_id, user)
    await request_service.delete_request(request_id)


# --------------------------------
# APPROVE / REJECT (superuser only)
# --------------------------------


@router.patch("/{request_id}/approve")
@token_scope(SCOPE_LIBRARY_WRITE)
async def approve_request(
    request_id: MediaRequestId,
    request_service: request_service_dep,
    user: SuperuserDep,
) -> MediaRequest:
    result = await request_service.approve_request(request_id, UUID(str(user.id)))
    await _start_fulfillment()
    return result


@router.patch("/{request_id}/reject")
@token_scope(SCOPE_LIBRARY_WRITE)
async def reject_request(
    request_id: MediaRequestId,
    request_service: request_service_dep,
    user: SuperuserDep,
) -> MediaRequest:
    return await request_service.reject_request(request_id, UUID(str(user.id)))
