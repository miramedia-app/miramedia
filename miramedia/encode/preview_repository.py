"""PostgreSQL persistence for shared encode preview reports."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.encode.models import EncodePreviewItem, EncodePreviewRun
from miramedia.encode.preflight_schemas import (
    PreflightCounts,
    PreflightItem,
    PreflightPolicy,
    PreflightRun,
)

# Advisory lock key allocation (bigint session keys; do not reuse):
# 4871260042 — scheduler singleton (miramedia/startup.py)
# 4871260043 — admin-email promotion (miramedia/auth/startup_migrations.py)
# 4871260044 — encode preview retention (this file)
# 4871260045 — first administrator account (miramedia/auth/db.py)
# 4871260046 — import queue writes (miramedia/imports/queue/tickets.py)
# 4871260047 — task schema creation (miramedia/task_runtime.py)
# 4871260100+ — Seerr request-action locks (miramedia/requests/repository.py)
ENCODE_PREVIEW_RETENTION_ADVISORY_LOCK_KEY = 4871260044

LEASE_SECONDS = 60
HEARTBEAT_SECONDS = 15
CLAIM_POLL_SECONDS = 2
RESTART_GRACE_SECONDS = 300
QUEUE_TIMEOUT_SECONDS = 1800
RETAINED_REPORT_ROWS = 20
RESULT_RETENTION = timedelta(hours=24)
TOMBSTONE_RETENTION = timedelta(hours=1)

PreviewFailureReason = Literal[
    "worker_error",
    "restart_exhausted",
    "owner_lost_during_cancel",
    "not_claimed",
]

ACTIVE_PREVIEW_CONFLICT = "An encode preview is already active"
PREVIEW_STORAGE_FULL = "Encode preview storage is full"
PREVIEW_CANCEL_INACTIVE = "Encode preview is no longer active"


class PreviewStoreUnavailableError(Exception):
    """PostgreSQL did not answer for a preview operation."""


class PreviewConflictError(Exception):
    """A preview create or cancel could not proceed."""

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(detail)


def _now() -> datetime:
    return datetime.now(UTC)


def _empty_counts() -> dict:
    return PreflightCounts().model_dump()


def _is_active(wrapper: str | None) -> bool:
    return wrapper in {"queued", "running"}


def _lease_still_valid() -> tuple:
    """Fence writes with database time; do not renew an expired lease."""
    return (
        EncodePreviewRun.lease_expires_at.is_not(None),
        EncodePreviewRun.lease_expires_at > func.now(),
    )


async def _acquire_retention_lock(db: AsyncSession) -> None:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": ENCODE_PREVIEW_RETENTION_ADVISORY_LOCK_KEY},
    )


async def _count_retained_rows(db: AsyncSession) -> int:
    return int(
        (
            await db.scalar(
                select(func.count())
                .select_from(EncodePreviewRun)
                .where(
                    or_(
                        EncodePreviewRun.wrapper_status.is_(None),
                        EncodePreviewRun.wrapper_status.not_in(("queued", "running")),
                    )
                )
            )
        )
        or 0
    )


async def _evict_one_for_cap(db: AsyncSession) -> bool:
    """Remove the oldest deletable tombstone or expire one terminal row."""
    tombstone = await db.scalar(
        select(EncodePreviewRun)
        .where(
            EncodePreviewRun.wrapper_status == "expired",
            EncodePreviewRun.expired_at.is_not(None),
            EncodePreviewRun.expired_at + TOMBSTONE_RETENTION <= func.now(),
        )
        .order_by(EncodePreviewRun.expired_at)
        .limit(1)
    )
    if tombstone is not None:
        await db.delete(tombstone)
        await db.flush()
        return True

    now = _now()
    terminal = await db.scalar(
        select(EncodePreviewRun)
        .where(
            or_(
                EncodePreviewRun.wrapper_status == "failed",
                EncodePreviewRun.wrapper_status.is_(None),
            )
        )
        .order_by(
            EncodePreviewRun.finished_at.nulls_first(),
            EncodePreviewRun.created_at,
        )
        .limit(1)
    )
    if terminal is None:
        return False
    terminal.wrapper_status = "expired"
    terminal.expired_at = now
    await db.execute(
        delete(EncodePreviewItem).where(EncodePreviewItem.run_id == terminal.id)
    )
    await db.flush()
    return True


async def _enforce_retention_cap(db: AsyncSession) -> None:
    while await _count_retained_rows(db) >= RETAINED_REPORT_ROWS:
        if not await _evict_one_for_cap(db):
            raise PreviewConflictError(PREVIEW_STORAGE_FULL)


async def create_preview(
    db: AsyncSession,
    *,
    owner_user_id: UUID,
    kind: str | None,
    limit_files: int,
    time_budget_seconds: float,
) -> EncodePreviewRun:
    try:
        await _acquire_retention_lock(db)
        await _enforce_retention_cap(db)
        now = _now()
        row = EncodePreviewRun(
            owner_user_id=owner_user_id,
            kind=kind,
            limit_files=limit_files,
            time_budget_seconds=time_budget_seconds,
            queued_at=now,
            wrapper_status="queued",
            counts=_empty_counts(),
        )
        db.add(row)
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise PreviewConflictError(ACTIVE_PREVIEW_CONFLICT) from None
    except DBAPIError as exc:
        await db.rollback()
        raise PreviewStoreUnavailableError() from exc
    else:
        return row


async def get_run_for_owner(
    db: AsyncSession, preview_id: UUID, owner_user_id: UUID
) -> EncodePreviewRun | None:
    try:
        row = await db.get(EncodePreviewRun, preview_id)
    except DBAPIError as exc:
        raise PreviewStoreUnavailableError() from exc
    if row is None or row.owner_user_id != owner_user_id:
        return None
    return row


async def list_runs_for_owner(
    db: AsyncSession,
    owner_user_id: UUID,
    *,
    offset: int,
    limit: int,
) -> tuple[list[EncodePreviewRun], int]:
    try:
        filt = EncodePreviewRun.owner_user_id == owner_user_id
        total = int(
            (
                await db.scalar(
                    select(func.count()).select_from(EncodePreviewRun).where(filt)
                )
            )
            or 0
        )
        rows = list(
            (
                await db.scalars(
                    select(EncodePreviewRun)
                    .where(filt)
                    .order_by(
                        EncodePreviewRun.created_at.desc(),
                        EncodePreviewRun.id.desc(),
                    )
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
        )
    except DBAPIError as exc:
        raise PreviewStoreUnavailableError() from exc
    else:
        return rows, total


async def list_items(
    db: AsyncSession,
    preview_id: UUID,
    *,
    offset: int,
    limit: int,
) -> tuple[list[PreflightItem], int]:
    try:
        total = int(
            (
                await db.scalar(
                    select(func.count())
                    .select_from(EncodePreviewItem)
                    .where(EncodePreviewItem.run_id == preview_id)
                )
            )
            or 0
        )
        payloads = (
            await db.scalars(
                select(EncodePreviewItem.payload)
                .where(EncodePreviewItem.run_id == preview_id)
                .order_by(EncodePreviewItem.ordinal)
                .offset(offset)
                .limit(limit)
            )
        ).all()
        items = [PreflightItem.model_validate(payload) for payload in payloads]
    except DBAPIError as exc:
        raise PreviewStoreUnavailableError() from exc
    else:
        return items, total


async def request_cancel(
    db: AsyncSession, preview_id: UUID, owner_user_id: UUID
) -> EncodePreviewRun | None:
    try:
        owner_match = await db.scalar(
            select(EncodePreviewRun.id).where(
                EncodePreviewRun.id == preview_id,
                EncodePreviewRun.owner_user_id == owner_user_id,
            )
        )
        if owner_match is None:
            return None
        now = _now()
        result = await db.execute(
            update(EncodePreviewRun)
            .where(
                EncodePreviewRun.id == preview_id,
                EncodePreviewRun.owner_user_id == owner_user_id,
                EncodePreviewRun.wrapper_status.in_(("queued", "running")),
            )
            .values(cancel_requested=True, cancel_acknowledged_at=now)
        )
        if int(getattr(result, "rowcount", 0) or 0) == 0:
            raise PreviewConflictError(PREVIEW_CANCEL_INACTIVE)
        row = await db.get(EncodePreviewRun, preview_id)
    except DBAPIError as exc:
        raise PreviewStoreUnavailableError() from exc
    if row is None:
        return None
    return row


async def sweep_maintenance(db: AsyncSession) -> None:
    """Lease recovery, queue timeout, retention expiry, and tombstone deletion."""
    await _acquire_retention_lock(db)
    now = _now()

    expired_leases = (
        await db.scalars(
            select(EncodePreviewRun)
            .where(
                EncodePreviewRun.wrapper_status == "running",
                EncodePreviewRun.lease_expires_at.is_not(None),
                EncodePreviewRun.lease_expires_at < now,
            )
            .with_for_update()
        )
    ).all()
    for row in expired_leases:
        if row.cancel_requested and row.engine_status is None:
            row.wrapper_status = "failed"
            row.failure_reason = "owner_lost_during_cancel"
            row.finished_at = now
            row.retain_until = now + RESULT_RETENTION
            row.claim_token = None
            row.claim_owner = None
            row.lease_expires_at = None
        elif row.restart_count < 1 and not row.cancel_requested:
            await db.execute(
                delete(EncodePreviewItem).where(EncodePreviewItem.run_id == row.id)
            )
            row.wrapper_status = "queued"
            row.restart_count = 1
            row.claim_token = None
            row.claim_owner = None
            row.lease_expires_at = None
            row.policy_snapshot = None
            row.started_at = None
            row.finished_at = None
            row.retain_until = None
            row.expired_at = None
            row.truncation_reason = None
            row.truncated = False
            row.failure_reason = None
            row.failure_class = None
            row.processed_count = 0
            row.counts = _empty_counts()
            row.counts_complete = False
            row.caveats = []
            row.not_before = now + timedelta(seconds=RESTART_GRACE_SECONDS)
        else:
            row.wrapper_status = "failed"
            row.failure_reason = "restart_exhausted"
            row.finished_at = now
            row.retain_until = now + RESULT_RETENTION
            row.claim_token = None
            row.claim_owner = None
            row.lease_expires_at = None

    queued_stale = (
        await db.scalars(
            select(EncodePreviewRun)
            .where(
                EncodePreviewRun.wrapper_status == "queued",
                EncodePreviewRun.engine_status.is_(None),
            )
            .with_for_update()
        )
    ).all()
    for row in queued_stale:
        grace_start = row.queued_at
        if row.not_before is not None and row.not_before > grace_start:
            grace_start = row.not_before
        if now - grace_start >= timedelta(seconds=QUEUE_TIMEOUT_SECONDS):
            row.wrapper_status = "failed"
            row.failure_reason = "not_claimed"
            row.finished_at = now
            row.retain_until = now + RESULT_RETENTION

    retain_due = (
        await db.scalars(
            select(EncodePreviewRun)
            .where(
                EncodePreviewRun.retain_until.is_not(None),
                EncodePreviewRun.retain_until <= now,
                EncodePreviewRun.wrapper_status.is_(None),
            )
            .with_for_update()
        )
    ).all()
    for row in retain_due:
        row.wrapper_status = "expired"
        row.expired_at = now
        await db.execute(
            delete(EncodePreviewItem).where(EncodePreviewItem.run_id == row.id)
        )

    failed_due = (
        await db.scalars(
            select(EncodePreviewRun)
            .where(
                EncodePreviewRun.wrapper_status == "failed",
                EncodePreviewRun.retain_until.is_not(None),
                EncodePreviewRun.retain_until <= now,
            )
            .with_for_update()
        )
    ).all()
    for row in failed_due:
        row.wrapper_status = "expired"
        row.expired_at = now
        await db.execute(
            delete(EncodePreviewItem).where(EncodePreviewItem.run_id == row.id)
        )

    tombstones = (
        await db.scalars(
            select(EncodePreviewRun)
            .where(
                EncodePreviewRun.wrapper_status == "expired",
                EncodePreviewRun.expired_at.is_not(None),
                EncodePreviewRun.expired_at + TOMBSTONE_RETENTION <= now,
            )
            .with_for_update()
        )
    ).all()
    for row in tombstones:
        await db.delete(row)

    await db.flush()


async def try_claim(
    db: AsyncSession, claim_owner: UUID
) -> tuple[UUID, UUID, str | None, int, float] | None:
    """Claim the next queued preview. Returns (id, token, kind, limit, budget)."""
    now = _now()
    candidate = await db.scalar(
        select(EncodePreviewRun)
        .where(
            EncodePreviewRun.wrapper_status == "queued",
            or_(
                EncodePreviewRun.not_before.is_(None),
                EncodePreviewRun.not_before <= now,
            ),
        )
        .order_by(EncodePreviewRun.queued_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if candidate is None:
        return None
    token = uuid4()
    candidate.wrapper_status = "running"
    candidate.claim_token = token
    candidate.claim_owner = claim_owner
    candidate.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
    await db.flush()
    return (
        candidate.id,
        token,
        candidate.kind,
        candidate.limit_files,
        candidate.time_budget_seconds,
    )


async def heartbeat(
    db: AsyncSession, preview_id: UUID, claim_token: UUID
) -> tuple[bool, bool]:
    """Renew lease when still owner. Returns (still_owner, cancel_requested)."""
    now = _now()
    row = await db.scalar(
        select(EncodePreviewRun)
        .where(
            EncodePreviewRun.id == preview_id,
            EncodePreviewRun.claim_token == claim_token,
            EncodePreviewRun.wrapper_status == "running",
            *_lease_still_valid(),
        )
        .with_for_update()
    )
    if row is None:
        return False, False
    row.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
    await db.flush()
    return True, row.cancel_requested


async def persist_on_start(
    db: AsyncSession,
    preview_id: UUID,
    claim_token: UUID,
    *,
    policy: PreflightPolicy,
    started_at: datetime,
) -> bool:
    from miramedia.encode.preflight import _RUN_CAVEATS

    result = await db.execute(
        update(EncodePreviewRun)
        .where(
            EncodePreviewRun.id == preview_id,
            EncodePreviewRun.claim_token == claim_token,
            EncodePreviewRun.wrapper_status == "running",
            *_lease_still_valid(),
        )
        .values(
            policy_snapshot=policy.model_dump(),
            started_at=started_at,
            caveats=list(_RUN_CAVEATS),
        )
    )
    return int(getattr(result, "rowcount", 0) or 0) > 0


async def persist_item(
    db: AsyncSession,
    preview_id: UUID,
    claim_token: UUID,
    *,
    ordinal: int,
    item: PreflightItem,
    counts: PreflightCounts,
    processed_count: int,
) -> bool:
    row = await db.scalar(
        select(EncodePreviewRun)
        .where(
            EncodePreviewRun.id == preview_id,
            EncodePreviewRun.claim_token == claim_token,
            EncodePreviewRun.wrapper_status == "running",
            *_lease_still_valid(),
        )
        .with_for_update()
    )
    if row is None:
        return False
    db.add(
        EncodePreviewItem(
            run_id=preview_id,
            ordinal=ordinal,
            payload=item.model_dump(mode="json"),
        )
    )
    row.processed_count = processed_count
    row.counts = counts.model_dump()
    await db.flush()
    return True


async def persist_terminal_engine(
    db: AsyncSession,
    preview_id: UUID,
    claim_token: UUID,
    run: PreflightRun,
) -> bool:
    await _acquire_retention_lock(db)
    result = await db.execute(
        update(EncodePreviewRun)
        .where(
            EncodePreviewRun.id == preview_id,
            EncodePreviewRun.claim_token == claim_token,
            EncodePreviewRun.wrapper_status == "running",
            *_lease_still_valid(),
        )
        .values(
            wrapper_status=None,
            engine_status=run.status,
            finished_at=run.finished_at,
            retain_until=run.finished_at + RESULT_RETENTION,
            processed_count=run.processed_count,
            counts=run.counts.model_dump(),
            counts_complete=True,
            truncated=run.truncated,
            truncation_reason=run.truncation_reason,
            caveats=run.caveats,
            claim_token=None,
            claim_owner=None,
            lease_expires_at=None,
        )
    )
    return int(getattr(result, "rowcount", 0) or 0) > 0


async def persist_terminal_failure(
    db: AsyncSession,
    preview_id: UUID,
    claim_token: UUID,
    *,
    reason: PreviewFailureReason,
    failure_class: str | None = None,
) -> bool:
    await _acquire_retention_lock(db)
    now = _now()
    result = await db.execute(
        update(EncodePreviewRun)
        .where(
            EncodePreviewRun.id == preview_id,
            EncodePreviewRun.claim_token == claim_token,
            EncodePreviewRun.wrapper_status == "running",
            *_lease_still_valid(),
        )
        .values(
            wrapper_status="failed",
            failure_reason=reason,
            failure_class=failure_class,
            finished_at=now,
            retain_until=now + RESULT_RETENTION,
            claim_token=None,
            claim_owner=None,
            lease_expires_at=None,
        )
    )
    return int(getattr(result, "rowcount", 0) or 0) > 0
