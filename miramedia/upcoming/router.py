"""Private calendar links: their management and the feed that they open."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import AwareDatetime, BaseModel, StringConstraints

from miramedia.auth.calendar_tokens import (
    CalendarFeedToken,
    create_calendar_link,
    delete_calendar_link,
    find_calendar_link,
    list_calendar_links,
    rotate_calendar_link,
)
from miramedia.auth.token_scopes import (
    TOKEN_SCOPE_PUBLIC,
    TOKEN_SCOPE_SESSION,
    token_scope,
)
from miramedia.auth.users import CurrentInteractiveUserDep, CurrentUserDep
from miramedia.core.schemas import ResponseModel
from miramedia.database import DbSessionDependency
from miramedia.exceptions import BadRequestError, UnauthorizedError
from miramedia.library_access import limit_session
from miramedia.rate_limit import SlidingWindowLimiter, effective_budget
from miramedia.upcoming.dependencies import upcoming_service_dep
from miramedia.upcoming.ics import calendar_etag, render_calendar
from miramedia.watchlists.dependencies import require_upcoming_enabled

router = APIRouter(tags=["calendar"])

_address_limiter = SlidingWindowLimiter(effective_budget(60), 60.0)
_link_limiter = SlidingWindowLimiter(effective_budget(30), 60.0)


class CalendarLinkRead(ResponseModel):
    id: uuid.UUID
    name: str
    preview: str  # the last 4 characters of the secret
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None


class CalendarLinkCreate(BaseModel):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    expires_at: AwareDatetime | None = None


class CalendarLinkCreated(CalendarLinkRead):
    """The only answer with the secret: the path of the feed."""

    feed_path: str


def _created(
    request: Request, row: CalendarFeedToken, secret: str
) -> CalendarLinkCreated:
    # The browser adds its own origin, because it knows the address that works.
    path = request.url_for("get_calendar_feed", token=secret).path
    read = CalendarLinkRead.model_validate(row, from_attributes=True)
    return CalendarLinkCreated(**read.model_dump(), feed_path=path)


@router.get("/users/me/calendar-feed-tokens")
@token_scope(TOKEN_SCOPE_SESSION)
async def list_my_calendar_links(
    db: DbSessionDependency, user: CurrentUserDep
) -> list[CalendarLinkRead]:
    rows = await list_calendar_links(db, user.id)
    return [CalendarLinkRead.model_validate(row, from_attributes=True) for row in rows]


@router.post(
    "/users/me/calendar-feed-tokens",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_upcoming_enabled)],
)
@token_scope(TOKEN_SCOPE_SESSION)
async def create_my_calendar_link(
    data: CalendarLinkCreate,
    request: Request,
    db: DbSessionDependency,
    user: CurrentInteractiveUserDep,
) -> CalendarLinkCreated:
    if data.expires_at is not None and data.expires_at <= datetime.now(UTC):
        msg = "expires_at must be in the future"
        raise BadRequestError(msg)
    row, secret = await create_calendar_link(db, user.id, data.name, data.expires_at)
    return _created(request, row, secret)


@router.post("/users/me/calendar-feed-tokens/{link_id}/rotate")
@token_scope(TOKEN_SCOPE_SESSION)
async def rotate_my_calendar_link(
    link_id: uuid.UUID,
    request: Request,
    db: DbSessionDependency,
    user: CurrentInteractiveUserDep,
) -> CalendarLinkCreated:
    row, secret = await rotate_calendar_link(db, user.id, link_id)
    return _created(request, row, secret)


@router.delete(
    "/users/me/calendar-feed-tokens/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@token_scope(TOKEN_SCOPE_SESSION)
async def delete_my_calendar_link(
    link_id: uuid.UUID, db: DbSessionDependency, user: CurrentInteractiveUserDep
) -> None:
    await delete_calendar_link(db, user.id, link_id)


def _limit_address(request: Request) -> None:
    _address_limiter.check(request.client.host if request.client else "unknown")


@router.get(
    "/calendar/feed/{token}.ics",
    response_class=Response,
    dependencies=[Depends(_limit_address), Depends(require_upcoming_enabled)],
)
@token_scope(TOKEN_SCOPE_PUBLIC)
async def get_calendar_feed(
    token: str, request: Request, db: DbSessionDependency, service: upcoming_service_dep
) -> Response:
    """The upcoming list as an iCalendar file. The secret in the path opens it."""
    found = await find_calendar_link(db, token)
    if found is None:
        # One answer for each reason, so nobody learns which secrets existed.
        msg = "This calendar link does not work"
        raise UnauthorizedError(msg)
    link_id, user = found
    _link_limiter.check(str(link_id))
    limit_session(db, user)
    items = (await service.get_upcoming()).items
    etag = calendar_etag(items)
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    known = request.headers.get("If-None-Match", "")
    if etag in (value.strip() for value in known.split(",")):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(
        render_calendar(items, now=datetime.now(UTC)),
        media_type="text/calendar; charset=utf-8",
        headers=headers,
    )
