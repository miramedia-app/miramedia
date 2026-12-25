"""Tell a user what happened to an own request."""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.notifications.repository import NotificationRepository
from miramedia.notifications.service import NotificationService
from miramedia.requests.schemas import MediaRequest, RequestStatus

log = logging.getLogger(__name__)

_TEXT = {
    RequestStatus.approved: ("Request approved", "{title} was approved."),
    RequestStatus.rejected: ("Request rejected", "{title} was rejected."),
    RequestStatus.downloaded: ("Request complete", "{title} is ready to watch."),
}


async def tell_requester(db: AsyncSession, request: MediaRequest) -> None:
    """Write the status of the request to the inbox of its owner.

    A request from Seerr can have no owner in MiraMedia.
    """
    text = _TEXT.get(request.status)
    if text is None or request.requested_by_id is None:
        return
    title, message = text
    try:
        await NotificationService(NotificationRepository(db)).notify_user(
            request.requested_by_id, title, message.format(title=request.title)
        )
    except Exception:
        # The change of the request is saved and must not fail now.
        log.exception("Could not tell the owner of request %s", request.id)
