"""Feed source cursor and observation persistence."""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from miramedia.feeds.models import FeedItem, FeedSource
from miramedia.feeds.schemas import (
    FeedDecision,
    FeedEnvelope,
    FeedItemRead,
    FeedSourceKey,
)
from miramedia.movies.models import Movie
from miramedia.shows.models import Show
from miramedia.torrents.models import TorrentHistory

log = logging.getLogger(__name__)

_FEED_ITEM_RETENTION_DAYS = 14
_FEED_ITEM_RETENTION_MIN_ROWS = 5000
_POLL_LEASE_SECONDS = 120
_POLL_BACKOFF_BASE_SECONDS = 60
_POLL_BACKOFF_MAX_SECONDS = 3600
_POLL_BACKOFF_MAX_EXPONENT = 6
_IDENTITY_LOOKUP_CHUNK_SIZE = 500


def poll_retry_backoff_seconds(failure_count: int) -> int:
    """Bounded exponential backoff for consecutive poll failures (design 385)."""
    clamped = min(max(failure_count, 1), _POLL_BACKOFF_MAX_EXPONENT + 1)
    exponent = min(clamped - 1, _POLL_BACKOFF_MAX_EXPONENT)
    return min(
        _POLL_BACKOFF_BASE_SECONDS * (2**exponent),
        _POLL_BACKOFF_MAX_SECONDS,
    )


def _retry_backoff_seconds_expr(increment_failures: bool) -> ColumnElement[Any]:
    if increment_failures:
        exponent = func.least(
            FeedSource.consecutive_failures, _POLL_BACKOFF_MAX_EXPONENT
        )
    else:
        exponent = func.least(
            func.greatest(FeedSource.consecutive_failures, 1) - 1,
            _POLL_BACKOFF_MAX_EXPONENT,
        )
    return func.least(
        _POLL_BACKOFF_BASE_SECONDS * func.power(2, exponent),
        _POLL_BACKOFF_MAX_SECONDS,
    )


def _retry_next_poll_at_expr(increment_failures: bool) -> ColumnElement[Any]:
    seconds = _retry_backoff_seconds_expr(increment_failures)
    return func.now() + seconds * text("INTERVAL '1 second'")


IdentityKind = Literal["guid", "info_hash", "url"]


@dataclass(frozen=True, slots=True)
class FeedItemIdentity:
    kind: IdentityKind
    value: str


@dataclass(frozen=True, slots=True)
class FeedObservationInsert:
    envelope: FeedEnvelope
    download_url_redacted: str
    bound_media_type: str | None
    bound_media_id: UUID | None
    decision: FeedDecision
    score: int | None


def feed_item_identity(
    envelope: FeedEnvelope, download_url_redacted: str
) -> FeedItemIdentity:
    if envelope.provider_guid:
        return FeedItemIdentity("guid", envelope.provider_guid)
    if envelope.info_hash:
        return FeedItemIdentity("info_hash", envelope.info_hash)
    return FeedItemIdentity("url", download_url_redacted)


def _identity_from_row(
    provider_guid: str | None,
    info_hash: str | None,
    download_url_redacted: str | None,
) -> FeedItemIdentity | None:
    if provider_guid:
        return FeedItemIdentity("guid", provider_guid)
    if info_hash:
        return FeedItemIdentity("info_hash", info_hash)
    if download_url_redacted:
        return FeedItemIdentity("url", download_url_redacted)
    return None


def _chunked(values: Sequence[str], chunk_size: int) -> Iterable[Sequence[str]]:
    for offset in range(0, len(values), chunk_size):
        yield values[offset : offset + chunk_size]


@dataclass(frozen=True, slots=True)
class FeedSourceClaim:
    """Immutable claim snapshot usable after the lease transaction commits."""

    id: UUID
    backend: str
    indexer_key: str
    protocol: str
    watermark_pub_date: datetime | None
    watermark_guid: str | None
    lease_owner: str


class FeedRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def upsert_source(
        self,
        *,
        backend: str,
        indexer_key: str,
        protocol: str,
        name: str | None = None,
        enabled: bool = True,
    ) -> FeedSource:
        stmt = (
            insert(FeedSource)
            .values(
                id=uuid.uuid4(),
                backend=backend,
                indexer_key=indexer_key,
                protocol=protocol,
                name=name[:128] if name else None,
                enabled=enabled,
            )
            .on_conflict_do_update(
                index_elements=["backend", "indexer_key"],
                set_={
                    "protocol": protocol,
                    "name": name[:128] if name else None,
                    "enabled": enabled,
                    "updated_at": func.now(),
                },
            )
            .returning(FeedSource)
        )
        return (await self.db.execute(stmt)).scalar_one()

    async def disable_sources_not_in(
        self, backend: str, indexer_keys: set[str]
    ) -> None:
        if not indexer_keys:
            stmt = (
                update(FeedSource)
                .where(FeedSource.backend == backend)
                .values(enabled=False, updated_at=func.now())
            )
        else:
            stmt = (
                update(FeedSource)
                .where(
                    FeedSource.backend == backend,
                    FeedSource.indexer_key.not_in(indexer_keys),
                )
                .values(enabled=False, updated_at=func.now())
            )
        await self.db.execute(stmt)

    async def claim_source(self, lease_owner: str) -> FeedSourceClaim | None:
        lease_until = datetime.now(UTC) + timedelta(seconds=_POLL_LEASE_SECONDS)
        stmt = text(
            """
            SELECT id FROM feed_source
            WHERE enabled = true
              AND (lease_until IS NULL OR lease_until < NOW())
              AND (next_poll_at IS NULL OR next_poll_at <= NOW())
            ORDER BY next_poll_at NULLS FIRST,
                     last_success_at NULLS FIRST,
                     id
            FOR UPDATE SKIP LOCKED
            LIMIT 1
            """
        )
        row = (await self.db.execute(stmt)).first()
        if row is None:
            return None
        source_id = row[0]
        await self.db.execute(
            update(FeedSource)
            .where(FeedSource.id == source_id)
            .values(
                lease_owner=lease_owner,
                lease_until=lease_until,
                updated_at=func.now(),
            )
        )
        source = await self.db.get(FeedSource, source_id)
        if source is None:
            return None
        return FeedSourceClaim(
            id=source.id,
            backend=source.backend,
            indexer_key=source.indexer_key,
            protocol=source.protocol,
            watermark_pub_date=source.watermark_pub_date,
            watermark_guid=source.watermark_guid,
            lease_owner=lease_owner,
        )

    async def renew_lease(self, source_id: UUID, *, lease_owner: str) -> bool:
        lease_until = datetime.now(UTC) + timedelta(seconds=_POLL_LEASE_SECONDS)
        result = cast(
            CursorResult,
            await self.db.execute(
                update(FeedSource)
                .where(
                    FeedSource.id == source_id,
                    FeedSource.lease_owner == lease_owner,
                )
                .values(lease_until=lease_until, updated_at=func.now())
            ),
        )
        return (result.rowcount or 0) > 0

    async def release_lease(self, source_id: UUID, *, lease_owner: str) -> bool:
        result = cast(
            CursorResult,
            await self.db.execute(
                update(FeedSource)
                .where(
                    FeedSource.id == source_id,
                    FeedSource.lease_owner == lease_owner,
                )
                .values(lease_owner=None, lease_until=None, updated_at=func.now())
            ),
        )
        return (result.rowcount or 0) > 0

    async def record_poll_success(
        self,
        source_id: UUID,
        *,
        lease_owner: str,
        watermark_pub_date: datetime | None,
        watermark_guid: str | None,
        next_poll_in: timedelta,
    ) -> bool:
        result = cast(
            CursorResult,
            await self.db.execute(
                update(FeedSource)
                .where(
                    FeedSource.id == source_id,
                    FeedSource.lease_owner == lease_owner,
                )
                .values(
                    watermark_pub_date=watermark_pub_date,
                    watermark_guid=watermark_guid,
                    consecutive_failures=0,
                    last_success_at=func.now(),
                    next_poll_at=func.now() + next_poll_in,
                    last_error=None,
                    lease_owner=None,
                    lease_until=None,
                    updated_at=func.now(),
                )
            ),
        )
        return (result.rowcount or 0) > 0

    async def record_poll_hold(
        self,
        source_id: UUID,
        *,
        lease_owner: str,
        reason: str,
        increment_failures: bool = True,
    ) -> bool:
        values = {
            "last_error": reason[:500],
            "next_poll_at": _retry_next_poll_at_expr(increment_failures),
            "lease_owner": None,
            "lease_until": None,
            "updated_at": func.now(),
        }
        if increment_failures:
            values["consecutive_failures"] = FeedSource.consecutive_failures + 1
        result = cast(
            CursorResult,
            await self.db.execute(
                update(FeedSource)
                .where(
                    FeedSource.id == source_id,
                    FeedSource.lease_owner == lease_owner,
                )
                .values(**values)
            ),
        )
        return (result.rowcount or 0) > 0

    async def lookup_existing_identities(
        self,
        source_id: UUID,
        identities: Sequence[FeedItemIdentity],
    ) -> set[FeedItemIdentity]:
        guids = sorted({i.value for i in identities if i.kind == "guid"})
        info_hashes = sorted({i.value for i in identities if i.kind == "info_hash"})
        urls = sorted({i.value for i in identities if i.kind == "url"})

        existing: set[FeedItemIdentity] = set()
        for chunk in _chunked(guids, _IDENTITY_LOOKUP_CHUNK_SIZE):
            stmt = select(FeedItem.provider_guid).where(
                FeedItem.source_id == source_id,
                FeedItem.provider_guid.in_(chunk),
            )
            for guid in (await self.db.execute(stmt)).scalars():
                if guid is not None:
                    existing.add(FeedItemIdentity("guid", guid))
        for chunk in _chunked(info_hashes, _IDENTITY_LOOKUP_CHUNK_SIZE):
            stmt = select(FeedItem.info_hash).where(
                FeedItem.source_id == source_id,
                FeedItem.info_hash.in_(chunk),
            )
            for info_hash in (await self.db.execute(stmt)).scalars():
                if info_hash is not None:
                    existing.add(FeedItemIdentity("info_hash", info_hash))
        for chunk in _chunked(urls, _IDENTITY_LOOKUP_CHUNK_SIZE):
            stmt = select(FeedItem.download_url_redacted).where(
                FeedItem.source_id == source_id,
                FeedItem.download_url_redacted.in_(chunk),
            )
            for url in (await self.db.execute(stmt)).scalars():
                if url is not None:
                    existing.add(FeedItemIdentity("url", url))
        return existing

    async def bulk_insert_observations(
        self,
        source_id: UUID,
        observations: Sequence[FeedObservationInsert],
    ) -> set[FeedItemIdentity]:
        if not observations:
            return set()

        values = []
        for observation in observations:
            envelope = observation.envelope
            result = envelope.result
            values.append(
                {
                    "id": uuid.uuid4(),
                    "source_id": source_id,
                    "provider_guid": envelope.provider_guid,
                    "info_hash": envelope.info_hash,
                    "download_url_redacted": observation.download_url_redacted,
                    "title": result.title,
                    "size": result.size,
                    "indexer": result.indexer,
                    "usenet": result.usenet,
                    "seeders": result.seeders,
                    "age": result.age,
                    "imdb_id": envelope.imdb_id,
                    "tmdb_id": envelope.tmdb_id,
                    "tvdb_id": envelope.tvdb_id,
                    "bound_media_type": observation.bound_media_type,
                    "bound_media_id": observation.bound_media_id,
                    "decision": observation.decision.value,
                    "score": observation.score,
                    "first_seen_at": func.now(),
                    "decided_at": func.now(),
                    "attempt_count": 1,
                }
            )

        inserted: set[FeedItemIdentity] = set()
        for offset in range(0, len(values), _IDENTITY_LOOKUP_CHUNK_SIZE):
            chunk_values = values[offset : offset + _IDENTITY_LOOKUP_CHUNK_SIZE]
            stmt = (
                insert(FeedItem)
                .values(chunk_values)
                .on_conflict_do_nothing()
                .returning(
                    FeedItem.provider_guid,
                    FeedItem.info_hash,
                    FeedItem.download_url_redacted,
                )
            )
            for row in (await self.db.execute(stmt)).all():
                identity = _identity_from_row(row[0], row[1], row[2])
                if identity is not None:
                    inserted.add(identity)
        return inserted

    async def purge_stale_items(self, source_id: UUID | None = None) -> int:
        cutoff = datetime.now(UTC) - timedelta(days=_FEED_ITEM_RETENTION_DAYS)
        deleted = 0
        source_ids: list[UUID]
        if source_id is not None:
            source_ids = [source_id]
        else:
            rows = (await self.db.execute(select(FeedSource.id))).all()
            source_ids = [row[0] for row in rows]

        for sid in source_ids:
            count_stmt = (
                select(func.count())
                .select_from(FeedItem)
                .where(FeedItem.source_id == sid)
            )
            total = (await self.db.execute(count_stmt)).scalar_one()
            if total <= _FEED_ITEM_RETENTION_MIN_ROWS:
                age_stmt = delete(FeedItem).where(
                    FeedItem.source_id == sid,
                    FeedItem.first_seen_at < cutoff,
                )
                res = cast(CursorResult, await self.db.execute(age_stmt))
                deleted += int(res.rowcount or 0)
                continue
            # Keep newest 5k; delete older than cutoff among remainder.
            age_stmt = delete(FeedItem).where(
                FeedItem.source_id == sid,
                FeedItem.first_seen_at < cutoff,
            )
            res = cast(CursorResult, await self.db.execute(age_stmt))
            deleted += int(res.rowcount or 0)
            count_after = (await self.db.execute(count_stmt)).scalar_one()
            if count_after > _FEED_ITEM_RETENTION_MIN_ROWS:
                excess = count_after - _FEED_ITEM_RETENTION_MIN_ROWS
                oldest_ids = (
                    await self.db.execute(
                        select(FeedItem.id)
                        .where(FeedItem.source_id == sid)
                        .order_by(FeedItem.first_seen_at.asc())
                        .limit(excess)
                    )
                ).all()
                if oldest_ids:
                    res = cast(
                        CursorResult,
                        await self.db.execute(
                            delete(FeedItem).where(
                                FeedItem.id.in_([r[0] for r in oldest_ids])
                            )
                        ),
                    )
                    deleted += int(res.rowcount or 0)
        return deleted

    async def get_source_by_key(self, key: FeedSourceKey) -> FeedSource | None:
        stmt = select(FeedSource).where(
            FeedSource.backend == key.backend,
            FeedSource.indexer_key == key.indexer_key,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def list_sources(self) -> Sequence[FeedSource]:
        stmt = select(FeedSource).order_by(
            FeedSource.enabled.desc(), FeedSource.backend, FeedSource.name
        )
        return (await self.db.execute(stmt)).scalars().all()

    async def count_decisions(self) -> dict[str, int]:
        stmt = select(FeedItem.decision, func.count()).group_by(FeedItem.decision)
        return {row[0]: row[1] for row in await self.db.execute(stmt)}

    async def accuracy(self) -> tuple[int, int, float | None]:
        """Matched titles, those downloaded later, and the average lead in minutes."""
        matched = (
            select(
                FeedItem.bound_media_type.label("media_type"),
                FeedItem.bound_media_id.label("media_id"),
                func.min(FeedItem.first_seen_at).label("matched_at"),
            )
            .where(FeedItem.decision == FeedDecision.would_grab.value)
            .group_by(FeedItem.bound_media_type, FeedItem.bound_media_id)
            .subquery()
        )
        downloaded_at = (
            select(func.min(TorrentHistory.created_at))
            .where(
                TorrentHistory.media_type == matched.c.media_type,
                TorrentHistory.media_id == matched.c.media_id,
                TorrentHistory.created_at >= matched.c.matched_at,
            )
            .correlate(matched)
            .scalar_subquery()
        )
        rows = select(matched.c.matched_at, downloaded_at.label("at")).subquery()
        lead = func.extract("epoch", rows.c.at - rows.c.matched_at) / 60
        titles, downloaded, average = (
            await self.db.execute(
                select(func.count(), func.count(rows.c.at), func.avg(lead)).select_from(
                    rows
                )
            )
        ).one()
        return titles, downloaded, float(average) if average is not None else None

    async def list_items(
        self,
        *,
        decision: FeedDecision | None,
        source_id: UUID | None,
        query: str | None,
        offset: int,
        limit: int,
    ) -> tuple[list[FeedItemRead], int]:
        """One page, the newest first, with the current names of the titles."""
        filters: list[ColumnElement[bool]] = []
        if decision is not None:
            filters.append(FeedItem.decision == decision.value)
        if source_id is not None:
            filters.append(FeedItem.source_id == source_id)
        if query:
            filters.append(FeedItem.title.icontains(query, autoescape=True))
        total = await self.db.scalar(
            select(func.count()).select_from(FeedItem).where(*filters)
        )
        rows = await self.db.execute(
            select(FeedItem, func.coalesce(Movie.name, Show.name))
            .outerjoin(
                Movie,
                (FeedItem.bound_media_type == "movie")
                & (Movie.id == FeedItem.bound_media_id),
            )
            .outerjoin(
                Show,
                (FeedItem.bound_media_type == "show")
                & (Show.id == FeedItem.bound_media_id),
            )
            .where(*filters)
            .order_by(FeedItem.first_seen_at.desc(), FeedItem.id)
            .offset(offset)
            .limit(limit)
        )
        items = [
            FeedItemRead(
                id=item.id,
                source_id=item.source_id,
                title=item.title,
                size=item.size,
                indexer=item.indexer,
                usenet=item.usenet,
                seeders=item.seeders,
                age=item.age,
                media_type=cast(Literal["show", "movie"] | None, item.bound_media_type),
                media_id=item.bound_media_id,
                media_name=media_name,
                decision=FeedDecision(item.decision),
                score=item.score,
                first_seen_at=item.first_seen_at,
            )
            for item, media_name in rows
        ]
        return items, total or 0

    async def get_item(self, item_id: UUID) -> FeedItem | None:
        return await self.db.get(FeedItem, item_id)

    @staticmethod
    def lease_owner_id() -> str:
        return f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
