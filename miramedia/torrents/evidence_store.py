"""Opt-in, scoped storage of local screening facts. Never changes a block or a score."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import exists, func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from miramedia import database
from miramedia.core.schemas import ResponseModel
from miramedia.indexers import catalog
from miramedia.indexers.catalog_models import ReleaseObservation as Observation
from miramedia.indexers.explanation import redact_display_text
from miramedia.indexers.models import IndexerSite
from miramedia.indexers.scoring_observer import (
    ScoringDecisionObserver,
    ScoringObservationReport,
    ScreeningEvidence,
)
from miramedia.movies.models import Movie
from miramedia.shows.models import Show
from miramedia.torrents.inspection import TorrentFile
from miramedia.torrents.models import TorrentBlock
from miramedia.torrents.recovery_models import AcquisitionAttempt as Attempt
from miramedia.torrents.release_evidence import (
    RULE_VERSION,
    PayloadEvidence,
    reclassify,
    summarize,
    with_public_names,
)

log = logging.getLogger(__name__)
type Stage = Literal["preflight", "metadata", "final"]
type Source = tuple[UUID, str, UUID]
_STAGE_ORDER = {"preflight": 0, "metadata": 1, "final": 2}


async def record_observation(
    info_hash: str,
    files: list[TorrentFile] | None,
    *,
    stage: Stage,
    source: Source | None = None,
    torrent_id: UUID | None = None,
    disguised: bool = False,
) -> None:
    """Record only on a previously admitted public observation, never a manual upload."""
    if not catalog.enabled():
        return
    try:
        async with database.background_session() as db:
            if source is None and torrent_id is not None:
                selected = (
                    await db.execute(
                        select(
                            Attempt.source_site_id, Attempt.media_type, Attempt.media_id
                        )
                        .where(
                            Attempt.torrent_id == torrent_id,
                            Attempt.action == "add",
                            Attempt.state == "confirmed",
                            Attempt.payload_key == info_hash,
                        )
                        .order_by(Attempt.created_at)
                        .limit(1)
                    )
                ).first()
                if selected and selected.source_site_id:
                    source = (
                        selected.source_site_id,
                        selected.media_type,
                        selected.media_id,
                    )
            if source is not None:
                await _store(db, source, info_hash, files, stage, disguised)
    except Exception as exc:  # noqa: BLE001 — evidence never overrides the screening decision
        log.warning("Could not save release evidence (%s)", type(exc).__name__)


async def _store(
    db: AsyncSession,
    source: Source,
    info_hash: str,
    files: list[TorrentFile] | None,
    stage: Stage,
    disguised: bool,
) -> None:
    site_id, media_type, media_id = source
    model = Show if media_type == "show" else Movie
    other = aliased(Observation)
    ambiguous = exists().where(
        other.info_hash == info_hash,
        (other.media_type != media_type) | (other.media_id != media_id),
    )
    stmt = (
        select(
            Observation.id,
            Observation.revision,
            Observation.evidence_stage,
            model.name,
            model.year,
            ambiguous.label("ambiguous"),
        )
        .join_from(Observation, IndexerSite, IndexerSite.id == Observation.site_id)
        .join_from(Observation, model, model.id == Observation.media_id)
        .where(
            Observation.site_id == site_id,
            Observation.info_hash == info_hash,
            Observation.media_type == media_type,
            Observation.media_id == media_id,
            Observation.last_seen >= func.clock_timestamp() - catalog.RETENTION,
            model.skipped.is_(False),
            catalog._public_site(media_type),
        )
    )
    row = (await db.execute(stmt)).first()
    if row is None or _STAGE_ORDER.get(row.evidence_stage, -1) > _STAGE_ORDER[stage]:
        return
    await database.release_session_before_external_io(db)
    evidence = await asyncio.to_thread(summarize, files, disguised=disguised)
    if files and not row.ambiguous:
        evidence = await asyncio.to_thread(
            with_public_names,
            evidence,
            files,
            name=row.name,
            year=row.year,
            media_type=media_type,
            retain=True,
        )

    # The source, media and hash binding can all change during classification.
    # The catalog budget lock serializes upserts. Recheck policy in the write
    # itself so a revoked site or renamed title cannot acquire new file names.
    async with catalog.evidence_budget(db) as usage:
        if usage is None:
            return
        if row.ambiguous or await db.scalar(select(ambiguous)):
            evidence = reclassify(evidence.model_dump() | {"binding_conflict": True})
        elif evidence.video_basenames and not (
            usage.below_resume_threshold and await catalog.file_indexing_enabled(db)
        ):
            evidence = evidence.model_copy(update={"video_basenames": []})
        current_site = exists().where(
            IndexerSite.id == site_id, catalog._public_site(media_type)
        )
        current_media = exists().where(
            model.id == media_id,
            model.name == row.name,
            model.year == row.year,
            model.skipped.is_(False),
        )
        save = update(Observation).where(
            Observation.id == row.id,
            Observation.revision == row.revision,
            Observation.last_seen >= func.clock_timestamp() - catalog.RETENTION,
            current_site,
            current_media,
        )
        if evidence.video_basenames:
            save = save.where(~ambiguous)
        await db.execute(
            save.values(
                rules_version=RULE_VERSION,
                revision=Observation.revision + 1,
                evidence_stage=stage,
                evidence_at=func.clock_timestamp(),
                payload_evidence=evidence.model_dump(mode="json"),
                lease_owner=None,
                lease_until=None,
                next_review_at=None,
            ).execution_options(synchronize_session=False)
        )


async def saved_evidence(
    db: AsyncSession,
    site_id: UUID | None,
    media_type: str,
    media_id: UUID,
    info_hash: str | None,
) -> PayloadEvidence | None:
    if not site_id or not info_hash or not catalog.enabled():
        return None
    stored = await db.scalar(
        select(Observation.payload_evidence)
        .join_from(Observation, IndexerSite, IndexerSite.id == Observation.site_id)
        .where(
            Observation.site_id == site_id,
            Observation.media_id == media_id,
            Observation.media_type == media_type,
            Observation.info_hash == info_hash,
            Observation.last_seen >= datetime.now(UTC) - catalog.RETENTION,
            catalog._public_site(media_type),
        )
    )
    return reclassify(stored) if stored else None


def evidence_summary(
    stage: Stage,
    when: datetime,
    stored: dict | None,
    *,
    block_reason: str | None,
) -> ScreeningEvidence:
    evidence = reclassify(stored)
    summary = ScreeningEvidence(
        stage=stage,
        observed_at=when,
        category=evidence.category,
        review=evidence.review,
    )
    if block_reason:
        if (
            block_reason not in ("no_meaningful_video", "no_video_files")
            or not evidence.known
            or evidence.meaningful_video
        ):
            summary.rejection = "blocked"
        elif evidence.disguised:
            summary.rejection = "disguised_file"
        elif evidence.suspicious_count:
            summary.rejection = "executable_payload"
        elif evidence.archive_count:
            summary.rejection = "archive_without_video"
        else:
            summary.rejection = "no_meaningful_video"
    return summary


async def enrich_report(
    observer: ScoringDecisionObserver,
    report: ScoringObservationReport,
    *,
    media_type: str,
    media_id: UUID,
) -> None:
    if not observer.sources or not catalog.enabled():
        return
    try:
        async with asyncio.timeout(0.15), database.background_session() as db:
            stmt = (
                select(
                    Observation.site_id,
                    Observation.info_hash,
                    Observation.id_matched,
                    Observation.evidence_stage,
                    Observation.evidence_at,
                    Observation.payload_evidence,
                    TorrentBlock.reason,
                )
                .join_from(
                    Observation, IndexerSite, IndexerSite.id == Observation.site_id
                )
                .outerjoin(
                    TorrentBlock,
                    func.lower(TorrentBlock.info_hash) == Observation.info_hash,
                )
                .where(
                    Observation.media_id == media_id,
                    Observation.media_type == media_type,
                    Observation.last_seen >= datetime.now(UTC) - catalog.RETENTION,
                    catalog._public_site(media_type),
                    catalog._media_exists(media_type, media_id),
                    tuple_(Observation.site_id, Observation.info_hash).in_(
                        list(observer.sources.values())
                    ),
                )
            )
            lookup = {(r.site_id, r.info_hash): r for r in await db.execute(stmt)}
            for candidate in report.candidates:
                source = observer.sources.get(candidate.candidate_id)
                if not source or source not in lookup:
                    continue
                row = lookup[source]
                if row.id_matched:
                    candidate.match_basis = "id"
                if row.evidence_at and row.evidence_stage:
                    candidate.evidence = evidence_summary(
                        row.evidence_stage,
                        row.evidence_at,
                        row.payload_evidence,
                        block_reason=row.reason,
                    )
    except Exception as exc:  # noqa: BLE001 — optional catalog read
        log.warning("Could not read release evidence (%s)", type(exc).__name__)


class SourceCount(ResponseModel):
    source: str
    failures: int
    selected: int


class BlockedSource(ResponseModel):
    info_hash: str
    observed_on: list[str]
    selected_from: list[str]


class BlockSourceReport(ResponseModel):
    window_days: int
    sources: list[SourceCount]
    blocks: list[BlockedSource]


@dataclass(frozen=True)
class SourceFact:
    info_hash: str
    source: str
    blocked: bool
    selected: bool
    rejected: bool


def summarize_sources(rows: Iterable[SourceFact]) -> BlockSourceReport:
    observations: dict[str, set[str]] = defaultdict(set)
    choices: dict[str, set[str]] = defaultdict(set)
    totals: dict[str, set[str]] = defaultdict(set)
    failures: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if row.blocked:
            observations[row.info_hash].add(row.source)
            if row.selected:
                choices[row.info_hash].add(row.source)
        if row.selected:
            totals[row.source].add(row.info_hash)
            if row.rejected:
                failures[row.source].add(row.info_hash)
    return BlockSourceReport(
        window_days=catalog.RETENTION.days,
        sources=[
            SourceCount(
                source=name, failures=len(failures[name]), selected=len(totals[name])
            )
            for name in sorted(totals)
        ],
        blocks=[
            BlockedSource(
                info_hash=key,
                observed_on=sorted(names),
                selected_from=sorted(choices[key]),
            )
            for key, names in sorted(observations.items())
        ],
    )


async def blocked_sources(db: AsyncSession) -> BlockSourceReport:
    if not catalog.enabled():
        return summarize_sources([])
    cutoff = datetime.now(UTC) - catalog.RETENTION
    query = (
        select(
            Observation.info_hash,
            IndexerSite.name,
            Observation.evidence_at,
            TorrentBlock.reason,
            Observation.payload_evidence["known"].as_boolean().label("known"),
            Observation.payload_evidence["meaningful_video"]
            .as_boolean()
            .label("meaningful"),
        )
        .join_from(Observation, IndexerSite, IndexerSite.id == Observation.site_id)
        .outerjoin(
            TorrentBlock, func.lower(TorrentBlock.info_hash) == Observation.info_hash
        )
        .where(
            Observation.last_seen >= cutoff,
            ((Observation.media_type == "movie") & catalog._public_site("movie"))
            | ((Observation.media_type == "show") & catalog._public_site("show")),
        )
        .limit(catalog.MAX_ROWS)
    )
    return summarize_sources(
        SourceFact(
            r.info_hash,
            redact_display_text(r.name)[:128],
            bool(r.reason),
            bool(r.evidence_at and r.evidence_at >= cutoff),
            bool(
                r.known
                and r.meaningful is False
                and r.reason in ("no_video_files", "no_meaningful_video")
            ),
        )
        for r in await db.execute(query)
    )
