import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Select, delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, lazyload

from miramedia.exceptions import ConflictError, NotFoundError
from miramedia.requests.models import MediaRequest, SeerrActionKind, SeerrRequestAction
from miramedia.requests.schemas import (
    MediaRequest as MediaRequestSchema,
)
from miramedia.requests.schemas import (
    MediaRequestId,
    MediaType,
    RequestSource,
    RequestStatus,
)

log = logging.getLogger(__name__)

SEERR_ACTION_ADVISORY_LOCK_BASE = 4871260100
# Only one worker at a time can create requests in Seerr.
SEERR_PUSH_LOCK_KEY = 4871260049
SEERR_ACTION_DEFAULT_LEASE_SECONDS = 120
SEERR_ACTION_RETRY_BASE_SECONDS = 30
SEERR_ACTION_RETENTION = timedelta(days=30)

_OPEN_STATUSES = (
    RequestStatus.pending,
    RequestStatus.approved,
    RequestStatus.downloading,
)


def _covers(existing: MediaRequest, request: MediaRequestSchema) -> bool:
    """Whether ``existing`` already asks for all of ``request``."""
    if existing.media_type != request.media_type:
        return False
    same_title = (existing.metadata_provider, existing.external_id) == (
        request.metadata_provider,
        request.external_id,
    ) or (request.imdb_id is not None and existing.imdb_id == request.imdb_id)
    if not same_title:
        return False
    if not existing.season_numbers:
        return True
    return bool(request.season_numbers) and set(request.season_numbers) <= set(
        existing.season_numbers
    )


@dataclass(frozen=True)
class ClaimedSeerrAction:
    id: UUID
    local_request_id: UUID
    seerr_request_id: int | None
    seerr_media_id: int | None
    kind: SeerrActionKind
    sequence: int
    claim_token: UUID
    attempt_count: int = 1


def _filter_list[S: Select[Any]](
    stmt: S,
    status: RequestStatus | None,
    media_type: MediaType | None,
    requested_by_id: UUID | None,
    search: str | None,
) -> S:
    if status is not None:
        stmt = stmt.where(MediaRequest.status == status)
    if media_type is not None:
        stmt = stmt.where(MediaRequest.media_type == media_type)
    if requested_by_id is not None:
        stmt = stmt.where(MediaRequest.requested_by_id == requested_by_id)
    if search and (wanted := search.strip()):
        stmt = stmt.where(MediaRequest.title.icontains(wanted, autoescape=True))
    return stmt


class RequestRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    @staticmethod
    def _to_schema(r: MediaRequest) -> MediaRequestSchema:
        schema = MediaRequestSchema.model_validate(r)
        schema.requested_by_username = r.requested_by.email if r.requested_by else None
        return schema

    async def get_request(self, request_id: MediaRequestId) -> MediaRequestSchema:
        stmt = (
            select(MediaRequest)
            .where(MediaRequest.id == request_id)
            .options(joinedload(MediaRequest.requested_by))
        )
        result = (await self.db.execute(stmt)).scalars().unique().first()
        if not result:
            msg = f"Request with id {request_id} not found."
            raise NotFoundError(msg)
        return self._to_schema(result)

    async def get_requests(
        self,
        status: RequestStatus | None = None,
        media_type: MediaType | None = None,
        requested_by_id: UUID | None = None,
        search: str | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[MediaRequestSchema]:
        stmt = (
            select(MediaRequest)
            .options(joinedload(MediaRequest.requested_by))
            .order_by(MediaRequest.created_at.desc(), MediaRequest.id.desc())
            .offset(offset)
            .limit(limit)
        )
        stmt = _filter_list(stmt, status, media_type, requested_by_id, search)
        results = (await self.db.execute(stmt)).scalars().unique().all()
        return [self._to_schema(r) for r in results]

    async def count_requests(
        self,
        status: RequestStatus | None = None,
        media_type: MediaType | None = None,
        requested_by_id: UUID | None = None,
        search: str | None = None,
    ) -> int:
        """Count rows for the list filters."""
        stmt = select(func.count(MediaRequest.id))
        stmt = _filter_list(stmt, status, media_type, requested_by_id, search)
        return (await self.db.execute(stmt)).scalar() or 0

    async def get_approved_not_downloaded(self) -> list[MediaRequestSchema]:
        # Include ``downloading`` so the fulfillment task keeps polling
        # in-flight requests to completion. It searches the indexers for each
        # ``approved`` request, and again for a ``downloading`` one only when
        # its download is gone.
        stmt = (
            select(MediaRequest)
            .where(
                MediaRequest.status.in_(
                    [RequestStatus.approved, RequestStatus.downloading]
                )
            )
            .order_by(MediaRequest.created_at.asc())
        )
        results = (await self.db.execute(stmt)).scalars().unique().all()
        return [MediaRequestSchema.model_validate(r) for r in results]

    async def create_request(
        self, request: MediaRequestSchema, *, max_open: int | None
    ) -> MediaRequestSchema:
        """Save a new request of a user.

        ``max_open`` limits the open requests of the user. None means no limit.
        """
        if request.requested_by_id is not None:
            # Two creates of one user cannot both miss the row of the other.
            await self.db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"request:{request.requested_by_id}"},
            )
            stmt = select(MediaRequest).where(
                MediaRequest.requested_by_id == request.requested_by_id,
                MediaRequest.status.in_(_OPEN_STATUSES),
            )
            open_requests = (await self.db.execute(stmt)).scalars().unique().all()
            if any(_covers(existing, request) for existing in open_requests):
                await self.db.rollback()
                msg = f"You already have an open request for {request.title}."
                raise ConflictError(msg)
            if max_open is not None and len(open_requests) >= max_open:
                await self.db.rollback()
                msg = (
                    f"You have {len(open_requests)} open requests. "
                    "Delete a request or wait until one is complete."
                )
                raise ConflictError(msg)
        return await self.save_request(request)

    async def save_request(self, request: MediaRequestSchema) -> MediaRequestSchema:
        db_request = MediaRequest(
            id=request.id,
            media_type=request.media_type,
            title=request.title,
            external_id=request.external_id,
            imdb_id=request.imdb_id,
            metadata_provider=request.metadata_provider,
            movie_id=request.movie_id,
            show_id=request.show_id,
            season_numbers=request.season_numbers,
            status=request.status,
            wanted_quality=request.wanted_quality,
            requested_by_id=request.requested_by_id,
            decided_by_id=request.decided_by_id,
            note=request.note,
            source=request.source,
            tmdb_id=request.tmdb_id,
            seerr_request_id=request.seerr_request_id,
            seerr_media_id=request.seerr_media_id,
        )
        self.db.add(db_request)
        await self.db.commit()
        return MediaRequestSchema.model_validate(db_request)

    async def get_by_seerr_request_id(
        self, seerr_request_id: int
    ) -> MediaRequestSchema | None:
        stmt = select(MediaRequest).where(
            MediaRequest.seerr_request_id == seerr_request_id
        )
        result = (await self.db.execute(stmt)).scalars().first()
        return MediaRequestSchema.model_validate(result) if result else None

    async def list_native_unsynced(self) -> list[MediaRequestSchema]:
        """Native-origin rows not yet pushed to Seerr (no seerr_request_id)."""
        stmt = select(MediaRequest).where(
            MediaRequest.source == RequestSource.native,
            MediaRequest.seerr_request_id.is_(None),
            MediaRequest.status.in_([RequestStatus.pending, RequestStatus.approved]),
        )
        results = (await self.db.execute(stmt)).scalars().unique().all()
        return [MediaRequestSchema.model_validate(r) for r in results]

    async def list_mirrored_seerr_ids(self) -> list[int]:
        """Return the linked Seerr requests that no MiraMedia user made."""
        stmt = select(MediaRequest.seerr_request_id).where(
            MediaRequest.source == RequestSource.seerr,
            MediaRequest.requested_by_id.is_(None),
            MediaRequest.seerr_request_id.is_not(None),
        )
        seerr_ids = (await self.db.execute(stmt)).scalars().all()
        return [seerr_id for seerr_id in seerr_ids if seerr_id is not None]

    async def delete_mirrored_request(self, seerr_request_id: int) -> None:
        """Delete the copy of a request that Seerr does not have any more."""
        await self.db.execute(
            delete(MediaRequest).where(
                MediaRequest.seerr_request_id == seerr_request_id,
                MediaRequest.requested_by_id.is_(None),
            )
        )
        await self.db.execute(
            update(SeerrRequestAction)
            .where(
                SeerrRequestAction.seerr_request_id == seerr_request_id,
                SeerrRequestAction.acked_at.is_(None),
            )
            .values(acked_at=datetime.now(UTC))
        )
        await self.db.commit()

    async def upsert_seerr_request(
        self, request: MediaRequestSchema
    ) -> MediaRequestSchema:
        """Insert or update a mirror row keyed on seerr_request_id."""
        if request.seerr_request_id is not None:
            await self._lock_outbound_subject(
                local_request_id=request.id,
                seerr_request_id=request.seerr_request_id,
            )
            if await self.has_delete_tombstone(request.seerr_request_id):
                return request

        existing = (
            (
                await self.db.execute(
                    select(MediaRequest).where(
                        MediaRequest.seerr_request_id == request.seerr_request_id
                    )
                )
            )
            .scalars()
            .first()
        )
        pending_status = (
            await self._pending_status_override(request.seerr_request_id)
            if request.seerr_request_id is not None
            else None
        )
        if existing is None:
            db_request = MediaRequest(
                id=request.id,
                media_type=request.media_type,
                title=request.title,
                external_id=request.external_id,
                imdb_id=request.imdb_id,
                metadata_provider=request.metadata_provider,
                movie_id=request.movie_id,
                show_id=request.show_id,
                season_numbers=request.season_numbers,
                status=pending_status or request.status,
                wanted_quality=request.wanted_quality,
                requested_by_id=request.requested_by_id,
                decided_by_id=request.decided_by_id,
                note=request.note,
                source=request.source,
                tmdb_id=request.tmdb_id,
                seerr_request_id=request.seerr_request_id,
                seerr_media_id=request.seerr_media_id,
            )
            self.db.add(db_request)
            await self.db.commit()
            return MediaRequestSchema.model_validate(db_request)

        # Seerr is authoritative for the decision and the availability on existing
        # mirror rows. The download progress and the movie_id/show_id linkage are
        # local.
        existing.title = request.title
        existing.imdb_id = request.imdb_id or existing.imdb_id
        # Seerr supplies an IMDb ID. Another provider cannot look it up as its own ID.
        if existing.metadata_provider in ("", "native"):
            existing.external_id = request.external_id or existing.external_id
        # "approved" confirms the decision that already started the download.
        download_confirmed = (
            existing.status == RequestStatus.downloading
            and request.status == RequestStatus.approved
        )
        # A pull must not start a second download of a title that has its file.
        completed = existing.status == RequestStatus.downloaded
        if pending_status is None and not download_confirmed and not completed:
            existing.status = request.status
        existing.tmdb_id = request.tmdb_id or existing.tmdb_id
        existing.seerr_media_id = request.seerr_media_id
        existing.source = request.source
        if existing.requested_by_id is None:
            existing.season_numbers = request.season_numbers
        existing.updated_at = datetime.now(UTC)
        await self.db.commit()
        return MediaRequestSchema.model_validate(existing)

    async def set_imdb_id(
        self, request_id: MediaRequestId, imdb_id: str
    ) -> MediaRequestSchema:
        stmt = (
            update(MediaRequest)
            .where(MediaRequest.id == request_id)
            .values(imdb_id=imdb_id, updated_at=datetime.now(UTC))
        )
        result = await self.db.execute(stmt)
        if result.rowcount == 0:
            msg = f"Request with id {request_id} not found."
            raise NotFoundError(msg)
        await self.db.commit()
        return await self.get_request(request_id)

    async def update_request(
        self,
        request_id: MediaRequestId,
        *,
        status: RequestStatus | None = None,
        wanted_quality: int | None = ...,
        note: str | None = ...,
        decided_by_id: UUID | None = ...,
        movie_id: UUID | None = ...,
        show_id: UUID | None = ...,
        tmdb_id: int | None = ...,
        seerr_request_id: int | None = ...,
        seerr_media_id: int | None = ...,
        source: RequestSource | None = None,
    ) -> MediaRequestSchema:
        values: dict = {"updated_at": datetime.now(UTC)}
        if status is not None:
            values["status"] = status
        if wanted_quality is not ...:
            values["wanted_quality"] = wanted_quality
        if note is not ...:
            values["note"] = note
        if decided_by_id is not ...:
            values["decided_by_id"] = decided_by_id
        if movie_id is not ...:
            values["movie_id"] = movie_id
        if show_id is not ...:
            values["show_id"] = show_id
        if tmdb_id is not ...:
            values["tmdb_id"] = tmdb_id
        if seerr_request_id is not ...:
            values["seerr_request_id"] = seerr_request_id
        if seerr_media_id is not ...:
            values["seerr_media_id"] = seerr_media_id
        if source is not None:
            values["source"] = source

        stmt = (
            update(MediaRequest).where(MediaRequest.id == request_id).values(**values)
        )
        result = await self.db.execute(stmt)
        if result.rowcount == 0:
            msg = f"Request with id {request_id} not found."
            raise NotFoundError(msg)
        await self.db.commit()
        return await self.get_request(request_id)

    async def delete_request(self, request_id: MediaRequestId) -> None:
        db_request = await self.db.get(MediaRequest, request_id)
        if not db_request:
            msg = f"Request with id {request_id} not found."
            raise NotFoundError(msg)
        await self.db.delete(db_request)
        await self.db.commit()

    # ---- Seerr outbound actions ----------------------------------------

    async def _lock_outbound_subject(
        self, *, local_request_id: UUID, seerr_request_id: int | None = None
    ) -> None:
        if seerr_request_id is not None:
            key = SEERR_ACTION_ADVISORY_LOCK_BASE + (seerr_request_id % 1_000_000_000)
        else:
            key = SEERR_ACTION_ADVISORY_LOCK_BASE + (
                local_request_id.int % 1_000_000_000
            )
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": key},
        )

    async def _next_action_sequence(
        self, local_request_id: UUID, *, seerr_request_id: int | None = None
    ) -> int:
        await self._lock_outbound_subject(
            local_request_id=local_request_id,
            seerr_request_id=seerr_request_id,
        )
        current = await self.db.scalar(
            select(func.coalesce(func.max(SeerrRequestAction.sequence), 0)).where(
                SeerrRequestAction.local_request_id == local_request_id
            )
        )
        return int(current or 0) + 1

    async def _enqueue_action(
        self,
        *,
        local_request_id: UUID,
        kind: SeerrActionKind,
        seerr_request_id: int | None,
        seerr_media_id: int | None,
    ) -> SeerrRequestAction:
        sequence = await self._next_action_sequence(
            local_request_id, seerr_request_id=seerr_request_id
        )
        row = SeerrRequestAction(
            id=uuid.uuid4(),
            local_request_id=local_request_id,
            seerr_request_id=seerr_request_id,
            seerr_media_id=seerr_media_id,
            kind=kind,
            sequence=sequence,
        )
        self.db.add(row)
        return row

    @staticmethod
    def _initial_link_moderation_kind(
        status: RequestStatus,
    ) -> SeerrActionKind | None:
        if status in (
            RequestStatus.approved,
            RequestStatus.downloading,
            RequestStatus.downloaded,
        ):
            return SeerrActionKind.approve
        if status == RequestStatus.rejected:
            return SeerrActionKind.decline
        return None

    async def _has_open_seerr_moderation_action(
        self,
        local_request_id: UUID,
        *,
        seerr_request_id: int,
        kind: SeerrActionKind,
    ) -> bool:
        row = await self.db.scalar(
            select(SeerrRequestAction.id)
            .where(
                SeerrRequestAction.local_request_id == local_request_id,
                SeerrRequestAction.seerr_request_id == seerr_request_id,
                SeerrRequestAction.kind == kind,
                SeerrRequestAction.acked_at.is_(None),
            )
            .limit(1)
        )
        return row is not None

    async def _has_acked_seerr_moderation_action(
        self,
        local_request_id: UUID,
        *,
        seerr_request_id: int,
        kind: SeerrActionKind,
    ) -> bool:
        row = await self.db.scalar(
            select(SeerrRequestAction.id)
            .where(
                SeerrRequestAction.local_request_id == local_request_id,
                SeerrRequestAction.seerr_request_id == seerr_request_id,
                SeerrRequestAction.kind == kind,
                SeerrRequestAction.acked_at.is_not(None),
            )
            .limit(1)
        )
        return row is not None

    async def link_initial_seerr_request(
        self,
        request_id: MediaRequestId,
        *,
        seerr_request_id: int,
        seerr_media_id: int,
    ) -> MediaRequestSchema:
        """Persist a new Seerr identity and queue moderation intent atomically.

        Uses the row's current persisted status (not a caller snapshot) to decide
        whether to enqueue approve/decline. Re-linking the same remote identity is
        idempotent and does not enqueue duplicate open actions.
        """
        db_request = await self.db.get(
            MediaRequest,
            request_id,
            # PostgreSQL cannot lock the row of the joined user.
            options=[lazyload(MediaRequest.requested_by)],
            with_for_update=True,
            populate_existing=True,
        )
        if not db_request:
            msg = f"Request with id {request_id} not found."
            raise NotFoundError(msg)

        await self._lock_outbound_subject(
            local_request_id=request_id,
            seerr_request_id=seerr_request_id,
        )

        existing_request_id = db_request.seerr_request_id
        if existing_request_id is not None:
            if existing_request_id != seerr_request_id:
                msg = (
                    f"Request {request_id} is already linked to Seerr request "
                    f"{existing_request_id}, cannot link {seerr_request_id}."
                )
                await self.db.rollback()
                raise ConflictError(msg)
            if (
                db_request.seerr_media_id is not None
                and db_request.seerr_media_id != seerr_media_id
            ):
                msg = (
                    f"Request {request_id} is already linked to Seerr media "
                    f"{db_request.seerr_media_id}, cannot link {seerr_media_id}."
                )
                await self.db.rollback()
                raise ConflictError(msg)
        else:
            db_request.seerr_request_id = seerr_request_id
            db_request.seerr_media_id = seerr_media_id
            db_request.updated_at = datetime.now(UTC)

        moderation_kind = self._initial_link_moderation_kind(db_request.status)
        try:
            if (
                moderation_kind is not None
                and not await self._has_open_seerr_moderation_action(
                    request_id,
                    seerr_request_id=seerr_request_id,
                    kind=moderation_kind,
                )
                and not await self._has_acked_seerr_moderation_action(
                    request_id,
                    seerr_request_id=seerr_request_id,
                    kind=moderation_kind,
                )
            ):
                await self._enqueue_action(
                    local_request_id=request_id,
                    kind=moderation_kind,
                    seerr_request_id=seerr_request_id,
                    seerr_media_id=seerr_media_id,
                )
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        return await self.get_request(request_id)

    async def approve_with_seerr_action(
        self, request_id: MediaRequestId, decided_by_id: UUID, *, seerr_request_id: int
    ) -> MediaRequestSchema:
        db_request = await self.db.get(MediaRequest, request_id)
        if not db_request:
            msg = f"Request with id {request_id} not found."
            raise NotFoundError(msg)
        db_request.status = RequestStatus.approved
        db_request.decided_by_id = decided_by_id
        db_request.updated_at = datetime.now(UTC)
        await self._enqueue_action(
            local_request_id=request_id,
            kind=SeerrActionKind.approve,
            seerr_request_id=seerr_request_id,
            seerr_media_id=db_request.seerr_media_id,
        )
        await self.db.commit()
        return await self.get_request(request_id)

    async def reject_with_seerr_action(
        self, request_id: MediaRequestId, decided_by_id: UUID, *, seerr_request_id: int
    ) -> MediaRequestSchema:
        db_request = await self.db.get(MediaRequest, request_id)
        if not db_request:
            msg = f"Request with id {request_id} not found."
            raise NotFoundError(msg)
        db_request.status = RequestStatus.rejected
        db_request.decided_by_id = decided_by_id
        db_request.updated_at = datetime.now(UTC)
        await self._enqueue_action(
            local_request_id=request_id,
            kind=SeerrActionKind.decline,
            seerr_request_id=seerr_request_id,
            seerr_media_id=db_request.seerr_media_id,
        )
        await self.db.commit()
        return await self.get_request(request_id)

    async def mark_downloaded_with_seerr_action(
        self,
        request_id: MediaRequestId,
        *,
        seerr_request_id: int | None,
        seerr_media_id: int,
    ) -> MediaRequestSchema:
        db_request = await self.db.get(MediaRequest, request_id)
        if not db_request:
            msg = f"Request with id {request_id} not found."
            raise NotFoundError(msg)
        db_request.status = RequestStatus.downloaded
        db_request.updated_at = datetime.now(UTC)
        await self._enqueue_action(
            local_request_id=request_id,
            kind=SeerrActionKind.mark_available,
            seerr_request_id=seerr_request_id,
            seerr_media_id=seerr_media_id,
        )
        await self.db.commit()
        return await self.get_request(request_id)

    async def delete_with_seerr_action(
        self,
        request_id: MediaRequestId,
        *,
        seerr_request_id: int,
        seerr_media_id: int | None,
    ) -> None:
        db_request = await self.db.get(MediaRequest, request_id)
        if not db_request:
            msg = f"Request with id {request_id} not found."
            raise NotFoundError(msg)
        await self._lock_outbound_subject(
            local_request_id=request_id,
            seerr_request_id=seerr_request_id,
        )
        await self._enqueue_action(
            local_request_id=request_id,
            kind=SeerrActionKind.delete,
            seerr_request_id=seerr_request_id,
            seerr_media_id=seerr_media_id,
        )
        await self.db.delete(db_request)
        await self.db.commit()

    async def has_delete_tombstone(self, seerr_request_id: int) -> bool:
        row = await self.db.scalar(
            select(SeerrRequestAction.id)
            .where(
                SeerrRequestAction.seerr_request_id == seerr_request_id,
                SeerrRequestAction.kind == SeerrActionKind.delete,
                SeerrRequestAction.acked_at.is_(None),
            )
            .limit(1)
        )
        return row is not None

    async def _pending_status_override(
        self, seerr_request_id: int
    ) -> RequestStatus | None:
        stmt = (
            select(SeerrRequestAction.kind)
            .where(
                SeerrRequestAction.seerr_request_id == seerr_request_id,
                SeerrRequestAction.acked_at.is_(None),
                SeerrRequestAction.kind.in_(
                    (
                        SeerrActionKind.approve,
                        SeerrActionKind.decline,
                        SeerrActionKind.mark_available,
                    )
                ),
            )
            .order_by(SeerrRequestAction.sequence.desc())
            .limit(1)
        )
        kind = await self.db.scalar(stmt)
        if kind == SeerrActionKind.approve:
            return RequestStatus.approved
        if kind == SeerrActionKind.decline:
            return RequestStatus.rejected
        if kind == SeerrActionKind.mark_available:
            return RequestStatus.downloaded
        return None

    async def claim_next_seerr_actions(
        self,
        *,
        now: datetime | None = None,
        lease_seconds: int = SEERR_ACTION_DEFAULT_LEASE_SECONDS,
        limit: int = 1,
        seerr_request_id: int | None = None,
    ) -> list[ClaimedSeerrAction]:
        now = now or datetime.now(UTC)
        claimed: list[ClaimedSeerrAction] = []
        for _ in range(limit):
            stmt = (
                select(SeerrRequestAction)
                .where(
                    SeerrRequestAction.acked_at.is_(None),
                    (SeerrRequestAction.claim_expires_at.is_(None))
                    | (SeerrRequestAction.claim_expires_at < now),
                    (SeerrRequestAction.next_attempt_at.is_(None))
                    | (SeerrRequestAction.next_attempt_at <= now),
                    (SeerrRequestAction.kind != SeerrActionKind.delete)
                    | (SeerrRequestAction.http_succeeded_at.is_(None)),
                )
                .order_by(SeerrRequestAction.created_at.asc())
                .with_for_update(skip_locked=True)
            )
            if seerr_request_id is not None:
                stmt = stmt.where(
                    SeerrRequestAction.seerr_request_id == seerr_request_id
                )
            candidates = (await self.db.execute(stmt)).scalars().all()
            picked: SeerrRequestAction | None = None
            for candidate in candidates:
                if candidate.seerr_request_id is None:
                    picked = candidate
                    break
                earlier = await self.db.scalar(
                    select(SeerrRequestAction.id)
                    .where(
                        SeerrRequestAction.seerr_request_id
                        == candidate.seerr_request_id,
                        SeerrRequestAction.acked_at.is_(None),
                        SeerrRequestAction.sequence < candidate.sequence,
                    )
                    .limit(1)
                )
                if earlier is None:
                    picked = candidate
                    break
            if picked is None:
                break
            token = uuid.uuid4()
            picked.claim_token = token
            picked.claim_expires_at = now + timedelta(seconds=lease_seconds)
            picked.attempt_count += 1
            await self.db.commit()
            claimed.append(
                ClaimedSeerrAction(
                    id=picked.id,
                    local_request_id=picked.local_request_id,
                    seerr_request_id=picked.seerr_request_id,
                    seerr_media_id=picked.seerr_media_id,
                    kind=picked.kind,
                    sequence=picked.sequence,
                    claim_token=token,
                    attempt_count=picked.attempt_count,
                )
            )
        return claimed

    async def verify_seerr_action_claim(
        self,
        action_id: UUID,
        claim_token: UUID,
        *,
        now: datetime | None = None,
    ) -> bool:
        now = now or datetime.now(UTC)
        open_claim = await self.db.scalar(
            select(SeerrRequestAction.id).where(
                SeerrRequestAction.id == action_id,
                SeerrRequestAction.claim_token == claim_token,
                SeerrRequestAction.acked_at.is_(None),
                SeerrRequestAction.claim_expires_at.is_not(None),
                SeerrRequestAction.claim_expires_at > now,
            )
        )
        return open_claim is not None

    async def acknowledge_seerr_action(
        self,
        action_id: UUID,
        claim_token: UUID,
        *,
        http_succeeded: bool = True,
    ) -> bool:
        now = datetime.now(UTC)
        common = {
            "claim_token": None,
            "claim_expires_at": None,
        }
        if http_succeeded:
            common["http_succeeded_at"] = now

        stmt = (
            update(SeerrRequestAction)
            .where(
                SeerrRequestAction.id == action_id,
                SeerrRequestAction.claim_token == claim_token,
                SeerrRequestAction.acked_at.is_(None),
                SeerrRequestAction.kind != SeerrActionKind.delete,
            )
            .values(acked_at=now, **common)
        )
        result = await self.db.execute(stmt)
        if result.rowcount == 1:
            await self.db.commit()
            return True

        delete_stmt = (
            update(SeerrRequestAction)
            .where(
                SeerrRequestAction.id == action_id,
                SeerrRequestAction.claim_token == claim_token,
                SeerrRequestAction.acked_at.is_(None),
                SeerrRequestAction.kind == SeerrActionKind.delete,
            )
            .values(**common)
        )
        delete_result = await self.db.execute(delete_stmt)
        if delete_result.rowcount == 1:
            await self.db.commit()
            return True
        await self.db.rollback()
        return False

    async def schedule_seerr_action_retry(
        self,
        action_id: UUID,
        claim_token: UUID,
        *,
        retry_after_seconds: int,
    ) -> bool:
        next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        if retry_after_seconds > 0:
            next_attempt_at = datetime.now(UTC) + timedelta(seconds=retry_after_seconds)
        stmt = (
            update(SeerrRequestAction)
            .where(
                SeerrRequestAction.id == action_id,
                SeerrRequestAction.claim_token == claim_token,
                SeerrRequestAction.acked_at.is_(None),
            )
            .values(
                claim_token=None,
                claim_expires_at=None,
                next_attempt_at=next_attempt_at,
            )
        )
        result = await self.db.execute(stmt)
        if result.rowcount != 1:
            await self.db.rollback()
            return False
        await self.db.commit()
        return True

    async def confirm_delete_tombstones(
        self, remote_seerr_request_ids: set[int]
    ) -> int:
        stmt = select(SeerrRequestAction).where(
            SeerrRequestAction.kind == SeerrActionKind.delete,
            SeerrRequestAction.acked_at.is_(None),
            SeerrRequestAction.http_succeeded_at.is_not(None),
            SeerrRequestAction.seerr_request_id.is_not(None),
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        cleared = 0
        now = datetime.now(UTC)
        for row in rows:
            if row.seerr_request_id not in remote_seerr_request_ids:
                row.acked_at = now
                row.claim_token = None
                row.claim_expires_at = None
                cleared += 1
        if cleared:
            await self.db.commit()
        return cleared

    async def purge_closed_seerr_actions(self) -> int:
        """Delete the actions that Seerr confirmed long ago."""
        cutoff = datetime.now(UTC) - SEERR_ACTION_RETENTION
        result = await self.db.execute(
            delete(SeerrRequestAction).where(SeerrRequestAction.acked_at < cutoff)
        )
        await self.db.commit()
        return result.rowcount or 0
