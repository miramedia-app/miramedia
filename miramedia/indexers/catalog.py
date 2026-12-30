"""Bounded observations of public releases with a resolved media binding.

This table is never a source of download actions. Only scored live results
and bound feed observations can write it, and reads never refresh a row.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import batched
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, exists, func, literal_column, or_, select
from sqlalchemy.dialects.postgresql import Insert, insert

from miramedia import database
from miramedia.config import MiraMediaConfig
from miramedia.core.schemas import ResponseModel
from miramedia.indexers.catalog_models import ReleaseCatalogBudget, ReleaseObservation
from miramedia.indexers.models import IndexerSite
from miramedia.indexers.release_filters import filter_results_by_options
from miramedia.indexers.release_identity import (
    canonical_btih,
    group_results,
    public_btih,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites import get_preloaded_sites
from miramedia.movies.models import Movie
from miramedia.movies.schemas import Movie as MovieSchema
from miramedia.shows.models import Show
from miramedia.shows.schemas import Show as ShowSchema
from miramedia.torrents.models import TorrentBlock
from miramedia.torrents.parsing import is_malware_release_title
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.schemas import Quality

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Sequence

    from sqlalchemy import ColumnElement, Select
    from sqlalchemy.ext.asyncio import AsyncSession

    from miramedia.indexers.release_filters import ReleaseFilter
    from miramedia.indexers.release_identity import ReleaseGroups

log = logging.getLogger(__name__)

MAX_ROWS = 25_000
MAX_BYTES = 128 * 1024 * 1024
BATCH_SIZE = 500
RETENTION = timedelta(days=7)
FRESHNESS = timedelta(hours=24)
PREVIEW_LIMIT = 20
PREVIEW_SCAN = 200
PREVIEW_SECONDS = 0.15
_UNSAFE_TITLE = re.compile(
    r"[/\\\x00-\x1f\x7f]|magnet:|(?:api[_-]?key|pass(?:word|key)?|token|secret|auth)\s*[:=]",
    re.IGNORECASE,
)


class ReleasePreview(ResponseModel):
    """An expiring presentation key only. No URL, result ID or torrent hash."""

    group_id: UUID
    title: str
    size: int
    seeders: int | None
    age: int | None
    score: int
    quality: Quality
    indexer: str
    season: list[int]
    episode: list[int]
    source_count: int
    seen_seconds: int


class ReleasePreviewChunk(ResponseModel):
    results: list[ReleasePreview]


@dataclass(frozen=True, slots=True)
class CatalogUsage:
    rows: int
    size: int

    @property
    def full(self) -> bool:
        return self.rows >= MAX_ROWS or self.size >= MAX_BYTES

    @property
    def below_resume_threshold(self) -> bool:
        return 5 * self.rows < 4 * MAX_ROWS and 5 * self.size < 4 * MAX_BYTES


def enabled() -> bool:
    cfg = MiraMediaConfig().indexers.native
    return cfg.enabled and cfg.release_catalog


async def _usage(db: AsyncSession) -> CatalogUsage:
    # PostgreSQL includes indexes and TOAST. A DELETE need not shrink any
    # files, so even cleanup must ask the server before it resumes intake.
    query = select(
        func.count(),
        func.pg_total_relation_size(literal_column("'release_observation'::regclass")),
    ).select_from(ReleaseObservation)
    rows, size = (await db.execute(query)).one()
    return CatalogUsage(rows, size)


async def _lock_budget(db: AsyncSession) -> ReleaseCatalogBudget:
    query = (
        select(ReleaseCatalogBudget)
        .where(ReleaseCatalogBudget.id == 1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await db.execute(query)).scalar_one()


@asynccontextmanager
async def evidence_budget(db: AsyncSession) -> AsyncGenerator[CatalogUsage | None]:
    """Serialize evidence and lease writes with catalog intake. Cleanup alone may resume it."""
    if not enabled():
        yield None
        return
    budget = await _lock_budget(db)
    if budget.paused or not enabled():
        yield None
        return
    usage = await _usage(db)
    if usage.full:
        budget.paused = True
        await db.flush()
        yield None
        return
    yield usage
    if (await _usage(db)).full:
        budget.paused = True
        await db.flush()


async def file_indexing_enabled(db: AsyncSession) -> bool:
    """Stop optional filename storage first, before either hard limit."""
    if not enabled() or not MiraMediaConfig().indexers.native.catalog_file_names:
        return False
    paused = await db.scalar(
        select(ReleaseCatalogBudget.paused).where(ReleaseCatalogBudget.id == 1)
    )
    return paused is False and (await _usage(db)).below_resume_threshold


def _public_site(media_type: str) -> ColumnElement[bool]:
    # The UUID is attached by the backend. The registry limits the set of
    # shipped adapters, never resolves a site identity from a supplied label.
    return and_(
        IndexerSite.enabled.is_(True),
        IndexerSite.is_preloaded.is_(True),
        IndexerSite.site_type == "native",
        IndexerSite.api_key == "",
        IndexerSite.name.in_(list(get_preloaded_sites())),
        IndexerSite.supports_tv
        if media_type == "show"
        else IndexerSite.supports_movies,
    )


def _media_exists(
    media_type: str, media_id: UUID, library: str | None = None
) -> ColumnElement[bool]:
    model = Show if media_type == "show" else Movie
    scope = exists().where(model.id == media_id, model.skipped.is_(False))
    if library is not None:
        scope = scope.where(model.library == library)
    return scope


def _safe_title(title: str) -> bool:
    return (
        0 < len(title) <= 512
        and bool(title.strip())
        and not _UNSAFE_TITLE.search(title)
        and not is_malware_release_title(title)
    )


def _observation_rows(
    results: Sequence[IndexerQueryResult],
    *,
    media_type: str,
    media_id: UUID,
    observed_at: datetime,
    published_at: datetime | None = None,
) -> list[dict[str, Any]]:
    if media_type not in {"show", "movie"} or not isinstance(media_id, UUID):
        return []
    by_source: dict[tuple[UUID, int, str], IndexerQueryResult] = {}
    for item in results:
        if (
            not isinstance(item.source_site_id, UUID)
            or item.source_config_revision is None
            or item.usenet
            or item.flags
            or item.nzb is not None
            or not _safe_title(item.title)
            or not 0 <= item.size < 2**63
            or not (info_hash := public_btih(item.download_url))
        ):
            continue
        key = (item.source_site_id, item.source_config_revision, info_hash)
        existing = by_source.get(key)
        by_source[key] = (
            item if existing is None else group_results([existing, item])[0]
        )

    rows = []
    for (site_id, revision, info_hash), item in by_source.items():
        published = published_at
        if published is None and item.age is not None and 0 <= item.age <= 365_000:
            published = observed_at - timedelta(days=item.age)
        rows.append(
            {
                "id": uuid4(),
                "site_id": site_id,
                "source_config_revision": revision,
                "info_hash": info_hash,
                "media_type": media_type,
                "media_id": media_id,
                "title": item.title,
                "size": item.size,
                "seeders": parse_seeders(item.seeders),
                "first_seen": observed_at,
                "last_seen": observed_at,
                "published_at": min(published, observed_at) if published else None,
                "quality": item.quality.name,
                "season": item.season,
                "episode": item.episode,
                "id_matched": item.id_matched,
            }
        )
    return rows


def _upsert(rows: list[dict[str, Any]]) -> Insert:
    statement = insert(ReleaseObservation).values(rows)
    incoming = statement.excluded
    changes: dict[str, ColumnElement[Any]] = {
        field: incoming[field]
        for field in (
            "last_seen",
            "source_config_revision",
            "title",
            "size",
            "seeders",
            "quality",
            "season",
            "episode",
            "id_matched",
        )
    }
    changes["published_at"] = func.coalesce(
        incoming.published_at, ReleaseObservation.published_at
    )
    changes["revision"] = ReleaseObservation.revision + 1
    return statement.on_conflict_do_update(
        constraint="uq_release_observation_scope",
        set_=changes,
        where=ReleaseObservation.last_seen < incoming.last_seen,
    )


async def _write(
    db: AsyncSession,
    results: Sequence[IndexerQueryResult],
    *,
    media_type: str,
    media_id: UUID,
    observed_at: datetime,
    published_at: datetime | None = None,
) -> None:
    rows = _observation_rows(
        results,
        media_type=media_type,
        media_id=media_id,
        observed_at=observed_at,
        published_at=published_at,
    )
    if not rows:
        return
    # Settings can change while waiting for the budget. Check the current
    # revisions after the wait and keep them stable through the upsert.
    budget = await _lock_budget(db)
    if budget.paused:
        return
    query = (
        select(IndexerSite.id, IndexerSite.config_revision)
        .where(
            IndexerSite.id.in_({row["site_id"] for row in rows}),
            _public_site(media_type),
            _media_exists(media_type, media_id),
        )
        .with_for_update(read=True)
    )
    sites = {(site, revision) for site, revision in (await db.execute(query)).all()}
    rows = [
        row for row in rows if (row["site_id"], row["source_config_revision"]) in sites
    ]
    if not rows:
        return
    usage = await _usage(db)
    for batch in batched(rows, BATCH_SIZE, strict=False):
        if usage.full:
            break
        blocked = await TorrentRepository(db).get_blocked_hashes(
            [row["info_hash"] for row in batch]
        )
        allowed = [row for row in batch if row["info_hash"] not in blocked]
        while allowed and not usage.full:
            take = MAX_ROWS - usage.rows
            await db.execute(_upsert(allowed[:take]))
            usage = await _usage(db)
            allowed = allowed[take:]
    if usage.full:
        budget.paused = True
        await db.flush()


async def observe_feed(
    db: AsyncSession,
    *,
    site_id: UUID,
    media_type: str,
    media_id: UUID,
    result: IndexerQueryResult,
    published_at: datetime | None = None,
) -> None:
    """Join the caller's lease transaction. Failure rolls back only this write."""
    if not enabled():
        return
    try:
        async with db.begin_nested():
            await _write(
                db,
                [result.model_copy(update={"source_site_id": site_id})],
                media_type=media_type,
                media_id=media_id,
                observed_at=datetime.now(UTC),
                published_at=published_at,
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("Skipped feed catalog write (%s)", type(exc).__name__)


async def observe_live(
    results: list[IndexerQueryResult],
    *,
    media_type: str,
    media_id: UUID,
    observed_at: datetime | None = None,
) -> None:
    if not results or not enabled() or not any(item.source_site_id for item in results):
        return
    try:
        async with asyncio.timeout(2), database.background_session() as db:
            await _write(
                db,
                results,
                media_type=media_type,
                media_id=media_id,
                observed_at=observed_at or datetime.now(UTC),
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("Skipped live catalog write (%s)", type(exc).__name__)


async def cleanup_catalog(db: AsyncSession) -> int:
    """Delete a bounded batch even after opt-out. Maintenance owns the commit."""
    budget = await _lock_budget(db)
    row = ReleaseObservation
    orphan = or_(
        and_(row.media_type == "show", ~exists().where(Show.id == row.media_id)),
        and_(row.media_type == "movie", ~exists().where(Movie.id == row.media_id)),
    )
    stale = (
        select(row.id)
        .where(or_(row.last_seen < datetime.now(UTC) - RETENTION, orphan))
        .order_by(row.last_seen, row.id)
        .limit(BATCH_SIZE)
    )
    deleted = (
        await db.scalars(delete(row).where(row.id.in_(stale)).returning(row.id))
    ).all()
    usage = await _usage(db)
    if usage.full:
        budget.paused = True
    elif usage.below_resume_threshold:
        budget.paused = False
    return len(deleted)


def _recent_query(
    media_type: str,
    media_id: UUID,
    now: datetime,
    library: str | None = None,
) -> Select[ReleaseObservation, str, int]:
    row = ReleaseObservation
    return (
        select(row, IndexerSite.name, IndexerSite.priority)
        .join(IndexerSite, IndexerSite.id == row.site_id)
        .where(
            row.source_config_revision == IndexerSite.config_revision,
            row.media_type == media_type,
            row.media_id == media_id,
            row.last_seen >= now - FRESHNESS,
            row.last_seen <= now,
            _public_site(media_type),
            _media_exists(media_type, media_id, library),
            ~exists().where(func.lower(TorrentBlock.info_hash) == row.info_hash),
        )
        .order_by(row.last_seen.desc(), IndexerSite.priority, row.id)
        .limit(PREVIEW_SCAN)
    )


def _names(row: ReleaseObservation) -> list[str]:
    if not MiraMediaConfig().indexers.native.catalog_file_names:
        return []
    names = (row.payload_evidence or {}).get("video_basenames")
    if not isinstance(names, list):
        return []
    return [name for name in names[:20] if isinstance(name, str) and _safe_title(name)]


async def filter_live(
    results: list[IndexerQueryResult],
    *,
    media_type: str,
    media_id: UUID,
    local_filter: ReleaseFilter | None,
) -> list[IndexerQueryResult]:
    if local_filter is None:
        return results
    results = filter_results_by_options(
        results, local_filter.quality, local_filter.codec
    )
    names: dict[tuple[UUID, int, str], list[str]] = {}
    if (
        local_filter.needs_files
        and enabled()
        and MiraMediaConfig().indexers.native.catalog_file_names
    ):
        hashes = {
            h
            for item in results
            if item.source_site_id and (h := public_btih(item.download_url))
        }
        if hashes:
            query = _recent_query(media_type, media_id, datetime.now(UTC)).where(
                ReleaseObservation.info_hash.in_(hashes)
            )
            try:
                async with (
                    asyncio.timeout(PREVIEW_SECONDS),
                    database.background_session() as db,
                ):
                    for row, _, _ in (await db.execute(query)).all():
                        names[
                            (row.site_id, row.source_config_revision, row.info_hash)
                        ] = _names(row)
            except Exception as exc:  # noqa: BLE001
                log.debug(
                    "Skipped catalog filename filter lookup (%s)", type(exc).__name__
                )
    kept = []
    for item in results:
        files = []
        if (
            names
            and item.source_site_id
            and item.source_config_revision is not None
            and (h := public_btih(item.download_url))
        ):
            files = names.get((item.source_site_id, item.source_config_revision, h), [])
        if local_filter.includes(item, files):
            kept.append(item)
    return kept


async def finalize_results(
    results: list[IndexerQueryResult],
    media: MovieSchema | ShowSchema,
    *,
    local_filter: ReleaseFilter | None = None,
    observe: bool = True,
) -> list[IndexerQueryResult]:
    """Preserve individual eligible observations before picking one winner."""
    if not results:
        return []
    media_type = "show" if isinstance(media, ShowSchema) else "movie"
    filtered = await filter_live(
        results,
        media_type=media_type,
        media_id=media.id,
        local_filter=local_filter,
    )
    if observe:
        await observe_live(filtered, media_type=media_type, media_id=media.id)
    return group_results(filtered)


@dataclass(frozen=True, slots=True)
class CatalogCandidate:
    result: IndexerQueryResult
    info_hash: str
    seen_seconds: int


async def recent_candidates(
    *,
    media_type: str,
    media_id: UUID,
    library: str,
    local_filter: ReleaseFilter | None,
) -> list[CatalogCandidate]:
    """Read only current, unblocked evidence for an already authorized title."""
    if not enabled() or media_type not in {"movie", "show"}:
        return []
    now = datetime.now(UTC)
    async with database.background_session() as db:
        rows = (
            await db.execute(_recent_query(media_type, media_id, now, library))
        ).all()

    candidates = []
    for row, source, priority in rows:
        if not _safe_title(row.title) or canonical_btih(row.info_hash) != row.info_hash:
            continue
        # No magnet or downloadable ID is reconstructed. This local instance
        # is only a carrier for the same quality and title checks as live rows.
        item = IndexerQueryResult(
            title=row.title,
            download_url="",
            indexer=source,
            source_site_id=row.site_id,
            source_config_revision=row.source_config_revision,
            source_priority=priority,
            age=max(0, (now - row.published_at).days) if row.published_at else None,
            seeders=row.seeders,
            size=row.size,
            flags=[],
            usenet=False,
            id_matched=row.id_matched,
        )
        if local_filter and not local_filter.includes(item, _names(row)):
            continue
        candidates.append(
            CatalogCandidate(
                item, row.info_hash, int((now - row.last_seen).total_seconds())
            )
        )
    return candidates


def preview_chunk(
    candidates: list[CatalogCandidate],
    scored: list[IndexerQueryResult],
    groups: ReleaseGroups,
) -> ReleasePreviewChunk:
    """Count eligible sources only. An already live group never goes stale."""
    lookup = {item.result.id: item for item in candidates}
    matches: dict[str, list[CatalogCandidate]] = {}
    for result in scored:
        candidate = lookup[result.id]
        matches.setdefault(candidate.info_hash, []).append(candidate)
    previews = []
    for info_hash, observations in matches.items():
        group_id = groups.preview_id(info_hash)
        if group_id is None:
            continue
        item = observations[0].result
        previews.append(
            ReleasePreview(
                group_id=group_id,
                title=item.title,
                size=item.size,
                seeders=item.seeders,
                age=item.age,
                score=item.score,
                quality=item.quality,
                indexer=item.indexer or "",
                season=item.season,
                episode=item.episode,
                source_count=len({o.result.source_site_id for o in observations}),
                seen_seconds=min(o.seen_seconds for o in observations),
            )
        )
        if len(previews) >= PREVIEW_LIMIT:
            break
    return ReleasePreviewChunk(results=previews)
