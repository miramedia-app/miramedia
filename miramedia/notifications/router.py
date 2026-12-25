"""The inbox of the caller. Each user sees and changes the own receipts only."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status

from miramedia.auth.token_scopes import (
    SCOPE_LIBRARY_READ,
    SCOPE_LIBRARY_WRITE,
    token_scope,
)
from miramedia.auth.users import CurrentUserDep, current_active_user
from miramedia.notifications.dependencies import notification_service_dep
from miramedia.notifications.schemas import (
    Notification,
    NotificationId,
    NotificationPreferences,
    UnreadCount,
)

router = APIRouter(
    prefix="/notifications",
    tags=["notifications"],
    dependencies=[Depends(current_active_user)],
)

_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"description": "Notification not found"}
}


@router.get("")
@token_scope(SCOPE_LIBRARY_READ)
async def get_all_notifications(
    notification_service: notification_service_dep,
    user: CurrentUserDep,
    response: Response,
    unread: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Notification]:
    """List the notifications, newest first. ``X-Total-Count`` has the total."""
    rows, total = await notification_service.list_notifications(
        user, unread_only=unread, limit=limit, offset=offset
    )
    response.headers["X-Total-Count"] = str(total)
    return rows


@router.get("/unread-count")
@token_scope(SCOPE_LIBRARY_READ)
async def get_unread_count(
    notification_service: notification_service_dep, user: CurrentUserDep
) -> UnreadCount:
    return UnreadCount(unread=await notification_service.count_unread(user))


@router.get("/preferences")
@token_scope(SCOPE_LIBRARY_READ)
async def get_notification_preferences(
    notification_service: notification_service_dep, user: CurrentUserDep
) -> NotificationPreferences:
    return await notification_service.get_preferences(user)


@router.put("/preferences")
@token_scope(SCOPE_LIBRARY_WRITE)
async def set_notification_preferences(
    preferences: NotificationPreferences,
    notification_service: notification_service_dep,
    user: CurrentUserDep,
) -> NotificationPreferences:
    """Select the categories that do not go to the inbox of the caller."""
    return await notification_service.set_preferences(user, preferences)


@router.post("/read-all", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_LIBRARY_WRITE)
async def mark_all_notifications_as_read(
    notification_service: notification_service_dep, user: CurrentUserDep
) -> None:
    await notification_service.mark_all_read(user)


@router.get("/{notification_id}", responses=_NOT_FOUND)
@token_scope(SCOPE_LIBRARY_READ)
async def get_notification(
    notification_id: NotificationId,
    notification_service: notification_service_dep,
    user: CurrentUserDep,
) -> Notification:
    return await notification_service.get_notification(notification_id, user)


@router.patch(
    "/{notification_id}/read",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_NOT_FOUND,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def mark_notification_as_read(
    notification_id: NotificationId,
    notification_service: notification_service_dep,
    user: CurrentUserDep,
) -> None:
    await notification_service.set_read(notification_id, user, read=True)


@router.patch(
    "/{notification_id}/unread",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_NOT_FOUND,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def mark_notification_as_unread(
    notification_id: NotificationId,
    notification_service: notification_service_dep,
    user: CurrentUserDep,
) -> None:
    await notification_service.set_read(notification_id, user, read=False)


@router.delete(
    "/{notification_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_NOT_FOUND,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def delete_notification(
    notification_id: NotificationId,
    notification_service: notification_service_dep,
    user: CurrentUserDep,
) -> None:
    """Remove a notification from the inbox of the caller."""
    await notification_service.delete_notification(notification_id, user)
