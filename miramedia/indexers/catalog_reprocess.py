"""One bounded, local classifier pass for the existing maintenance task."""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Update, func, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.indexers import catalog
from miramedia.indexers.catalog_models import ReleaseObservation as Observation
from miramedia.torrents.release_evidence import (
    RULE_VERSION,
    PayloadEvidence,
    reclassify,
)

_BATCH = 100


@dataclass(frozen=True)
class Claim:
    id: UUID
    owner: str
    revision: int
    stored: dict | None


def claim_statement(
    owner: str, cutoff: datetime, *, after: tuple[datetime, UUID] | None = None
) -> Update:
    """A live upsert increments revision, so it invalidates even an unexpired claim."""
    now = func.clock_timestamp()
    pending = select(Observation.id).where(
        Observation.rules_version < RULE_VERSION,
        Observation.last_seen >= cutoff - catalog.RETENTION,
        Observation.last_seen <= cutoff,
        or_(Observation.next_review_at.is_(None), Observation.next_review_at <= cutoff),
        or_(Observation.lease_until.is_(None), Observation.lease_until <= now),
    )
    if after is not None:
        pending = pending.where(tuple_(Observation.last_seen, Observation.id) > after)
    keys = (
        pending.order_by(Observation.last_seen, Observation.id)
        .limit(_BATCH)
        .with_for_update(skip_locked=True)
        .cte("pending")
    )
    return (
        update(Observation)
        .where(Observation.id == keys.c.id)
        .values(
            revision=Observation.revision + 1,
            lease_owner=owner,
            lease_until=now + timedelta(minutes=2),
        )
        .returning(Observation.id, Observation.revision, Observation.payload_evidence)
        .execution_options(synchronize_session=False)
    )


def finish_statement(item: Claim, data: dict | None) -> Update:
    return (
        update(Observation)
        .where(
            Observation.id == item.id,
            Observation.lease_owner == item.owner,
            Observation.lease_until > func.clock_timestamp(),
            Observation.last_seen >= func.clock_timestamp() - catalog.RETENTION,
            Observation.revision == item.revision,
            Observation.rules_version < RULE_VERSION,
        )
        .values(
            payload_evidence=data,
            rules_version=RULE_VERSION,
            lease_owner=None,
            lease_until=None,
            next_review_at=None,
            revision=Observation.revision + 1,
        )
        .returning(Observation.id)
        .execution_options(synchronize_session=False)
    )


async def process_claims(
    items: Iterable[Claim],
    finish: Callable[[Claim, PayloadEvidence], Awaitable[bool]],
) -> int:
    changed = 0
    for item in items:
        if await finish(item, reclassify(item.stored)):
            changed += 1
    return changed


async def reprocess_batch(db: AsyncSession) -> int:
    """Commit the claims first. Only the atomic result commit advances progress.

    A crash leaves old versions eligible when their leases expire. Reading the
    first outstanding key each run also picks up rows skipped by another owner.
    """
    owner = str(uuid4())
    async with db.begin(), catalog.evidence_budget(db) as usage:
        if usage is None:
            return 0
        rows = await db.execute(claim_statement(owner, datetime.now(UTC)))
        claims = [
            Claim(row.id, owner, row.revision, row.payload_evidence) for row in rows
        ]
    if not claims:
        return 0

    async with db.begin(), catalog.evidence_budget(db) as usage:
        if usage is None:
            return 0
        retain = usage.below_resume_threshold and await catalog.file_indexing_enabled(
            db
        )

        async def finish(item: Claim, evidence: PayloadEvidence) -> bool:
            data = evidence.model_dump(mode="json")
            if not retain:
                data["video_basenames"] = []
            stmt = finish_statement(item, data)
            return await db.scalar(stmt) is not None

        return await process_claims(claims, finish)
