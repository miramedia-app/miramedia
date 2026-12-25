"""Encode preview API service."""

from __future__ import annotations

from typing import cast
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.encode import preview_repository as repo
from miramedia.encode.models import EncodePreviewRun
from miramedia.encode.preflight import MAX_LIMIT_FILES, _validate_bounds
from miramedia.encode.preflight_schemas import (
    PreflightCounts,
    PreflightPolicy,
    PreflightTruncation,
)
from miramedia.encode.preview_export import preview_csv
from miramedia.encode.preview_schemas import (
    EncodePreviewCreate,
    EncodePreviewHeader,
    EncodePreviewItemsPage,
    EncodePreviewList,
    PreviewCancelState,
    PreviewEngineStatus,
    PreviewFailureReason,
    PreviewKind,
    PreviewWrapperStatus,
)
from miramedia.encode.service import Kind
from miramedia.exceptions import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    UnprocessableEntityError,
)

_STORE_DOWN = "Encode preview store unavailable"
_NOT_FOUND = "Encode preview not found"


class EncodePreviewService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def commit(self) -> None:
        try:
            await self.db.commit()
        except repo.STORE_ERRORS:
            await self.db.rollback()
            raise ServiceUnavailableError(_STORE_DOWN) from None

    async def create(
        self, owner_user_id: UUID, body: EncodePreviewCreate
    ) -> EncodePreviewHeader:
        try:
            _validate_bounds(
                body.limit_files,
                body.time_budget_seconds,
                body.kind,
            )
        except ValueError as exc:
            raise UnprocessableEntityError(str(exc)) from exc
        kind: Kind | None = body.kind
        try:
            row = await repo.create_preview(
                self.db,
                owner_user_id=owner_user_id,
                kind=kind,
                limit_files=body.limit_files,
                time_budget_seconds=body.time_budget_seconds,
            )
            await self.commit()
        except repo.PreviewConflictError as exc:
            await self.db.rollback()
            raise ConflictError(exc.detail) from exc
        except repo.PreviewStoreUnavailableError:
            await self.db.rollback()
            raise ServiceUnavailableError(_STORE_DOWN) from None
        return _header_from_row(row)

    async def list_headers(
        self, owner_user_id: UUID, *, offset: int, limit: int
    ) -> EncodePreviewList:
        try:
            rows, total = await repo.list_runs_for_owner(
                self.db, owner_user_id, offset=offset, limit=limit
            )
        except repo.PreviewStoreUnavailableError:
            raise ServiceUnavailableError(_STORE_DOWN) from None
        return EncodePreviewList(
            items=[_header_from_row(row) for row in rows],
            total=total,
            offset=offset,
            limit=limit,
        )

    async def get_header(
        self, owner_user_id: UUID, preview_id: UUID
    ) -> EncodePreviewHeader:
        try:
            row = await repo.get_run_for_owner(self.db, preview_id, owner_user_id)
        except repo.PreviewStoreUnavailableError:
            raise ServiceUnavailableError(_STORE_DOWN) from None
        if row is None:
            raise NotFoundError(_NOT_FOUND)
        return _header_from_row(row)

    async def list_items(
        self,
        owner_user_id: UUID,
        preview_id: UUID,
        *,
        offset: int,
        limit: int,
    ) -> EncodePreviewItemsPage:
        try:
            row = await repo.get_run_for_owner(self.db, preview_id, owner_user_id)
            if row is None:
                raise NotFoundError(_NOT_FOUND)
            if row.wrapper_status == "expired":
                return EncodePreviewItemsPage(
                    preview_id=preview_id,
                    items=[],
                    total=0,
                    offset=offset,
                    limit=limit,
                )
            items, total = await repo.list_items(
                self.db, preview_id, offset=offset, limit=limit
            )
        except repo.PreviewStoreUnavailableError:
            raise ServiceUnavailableError(_STORE_DOWN) from None
        return EncodePreviewItemsPage(
            preview_id=preview_id,
            items=items,
            total=total,
            offset=offset,
            limit=limit,
        )

    async def export_csv(self, owner_user_id: UUID, preview_id: UUID) -> str:
        header = await self.get_header(owner_user_id, preview_id)
        if header.engine_status is None or header.wrapper_status == "expired":
            msg = "The encode preview has no finished report"
            raise ConflictError(msg)
        page = await self.list_items(
            owner_user_id, preview_id, offset=0, limit=MAX_LIMIT_FILES
        )
        return preview_csv(page.items)

    async def cancel(
        self, owner_user_id: UUID, preview_id: UUID
    ) -> EncodePreviewHeader:
        try:
            row = await repo.request_cancel(self.db, preview_id, owner_user_id)
        except repo.PreviewConflictError as exc:
            await self.db.rollback()
            raise ConflictError(exc.detail) from exc
        except repo.PreviewStoreUnavailableError:
            await self.db.rollback()
            raise ServiceUnavailableError(_STORE_DOWN) from None
        if row is None:
            raise NotFoundError(_NOT_FOUND)
        await self.commit()
        return _header_from_row(row)


def _header_from_row(row: EncodePreviewRun) -> EncodePreviewHeader:
    policy = None
    if row.policy_snapshot:
        policy = PreflightPolicy.model_validate(row.policy_snapshot)
    counts = PreflightCounts.model_validate(row.counts or {})
    wrapper = row.wrapper_status
    engine = row.engine_status
    return EncodePreviewHeader(
        preview_id=row.id,
        owner_user_id=row.owner_user_id,
        kind=cast(PreviewKind | None, row.kind),
        limit_files=row.limit_files,
        time_budget_seconds=row.time_budget_seconds,
        created_at=row.created_at,
        queued_at=row.queued_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        retain_until=row.retain_until,
        expired_at=row.expired_at,
        policy=policy,
        wrapper_status=cast(PreviewWrapperStatus | None, wrapper),
        engine_status=cast(PreviewEngineStatus | None, engine),
        cancel_state=_cancel_state(row),
        terminal=_terminal(row),
        processed_count=row.processed_count,
        counts=counts,
        counts_complete=row.counts_complete,
        truncated=row.truncated,
        truncation_reason=cast(PreflightTruncation | None, row.truncation_reason),
        caveats=row.caveats or [],
        failure_reason=cast(PreviewFailureReason | None, row.failure_reason),
        failure_class=row.failure_class,
        schema_version=1,
    )


def _terminal(row: EncodePreviewRun) -> bool:
    if row.wrapper_status in {"queued", "running"}:
        return False
    return True


def _cancel_state(row: EncodePreviewRun) -> PreviewCancelState:
    if row.engine_status == "cancelled":
        return "terminal"
    if not row.cancel_requested:
        return "none"
    if row.engine_status == "completed":
        return "too_late"
    if row.wrapper_status in {"queued", "running"}:
        return "acknowledged"
    if row.wrapper_status in {"failed", "expired"} and row.engine_status is None:
        return "lost"
    return "none"
