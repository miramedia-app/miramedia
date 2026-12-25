from uuid import UUID

from miramedia.requests.backends.abstract_request_provider import (
    AbstractRequestProvider,
)
from miramedia.requests.repository import RequestRepository
from miramedia.requests.schemas import (
    MediaRequest,
    MediaRequestCreate,
    MediaRequestId,
    MediaRequestUpdate,
    MediaType,
    RequestStatus,
)


class NativeRequestProvider(AbstractRequestProvider):
    def __init__(self, repository: RequestRepository) -> None:
        self.repository = repository

    async def create_request(
        self,
        data: MediaRequestCreate,
        requested_by_id: UUID,
        auto_approve: bool,
        *,
        max_open: int | None = None,
    ) -> MediaRequest:
        request = MediaRequest(
            media_type=data.media_type,
            title=data.title,
            external_id=data.external_id,
            imdb_id=data.imdb_id,
            metadata_provider=data.metadata_provider,
            movie_id=data.movie_id,
            show_id=data.show_id,
            season_numbers=data.season_numbers,
            wanted_quality=data.wanted_quality,
            note=data.note,
            requested_by_id=requested_by_id,
            status=RequestStatus.approved if auto_approve else RequestStatus.pending,
        )
        return await self.repository.create_request(request, max_open=max_open)

    async def list_requests(
        self,
        status: RequestStatus | None = None,
        media_type: MediaType | None = None,
        requested_by_id: UUID | None = None,
        search: str | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[MediaRequest]:
        return await self.repository.get_requests(
            status=status,
            media_type=media_type,
            requested_by_id=requested_by_id,
            search=search,
            limit=limit,
            offset=offset,
        )

    async def count_requests(
        self,
        status: RequestStatus | None = None,
        media_type: MediaType | None = None,
        requested_by_id: UUID | None = None,
        search: str | None = None,
    ) -> int:
        return await self.repository.count_requests(
            status=status,
            media_type=media_type,
            requested_by_id=requested_by_id,
            search=search,
        )

    async def get_request(self, request_id: MediaRequestId) -> MediaRequest:
        return await self.repository.get_request(request_id)

    async def update_request(
        self,
        request_id: MediaRequestId,
        data: MediaRequestUpdate,
        user_id: UUID,  # noqa: ARG002 — required by AbstractRequestProvider interface
    ) -> MediaRequest:
        kwargs: dict = {}
        if "wanted_quality" in data.model_fields_set:
            kwargs["wanted_quality"] = data.wanted_quality
        if "note" in data.model_fields_set:
            kwargs["note"] = data.note
        return await self.repository.update_request(request_id, **kwargs)

    async def approve_request(
        self, request_id: MediaRequestId, decided_by_id: UUID
    ) -> MediaRequest:
        return await self.repository.update_request(
            request_id,
            status=RequestStatus.approved,
            decided_by_id=decided_by_id,
        )

    async def reject_request(
        self, request_id: MediaRequestId, decided_by_id: UUID | None
    ) -> MediaRequest:
        return await self.repository.update_request(
            request_id,
            status=RequestStatus.rejected,
            decided_by_id=decided_by_id,
        )

    async def delete_request(self, request_id: MediaRequestId) -> None:
        await self.repository.delete_request(request_id)

    async def get_approved_not_downloaded(self) -> list[MediaRequest]:
        return await self.repository.get_approved_not_downloaded()

    async def mark_downloading(self, request_id: MediaRequestId) -> MediaRequest:
        return await self.repository.update_request(
            request_id, status=RequestStatus.downloading
        )

    async def mark_downloaded(self, request_id: MediaRequestId) -> MediaRequest:
        return await self.repository.update_request(
            request_id, status=RequestStatus.downloaded
        )

    async def set_imdb_id(
        self, request_id: MediaRequestId, imdb_id: str
    ) -> MediaRequest:
        return await self.repository.set_imdb_id(request_id, imdb_id)
