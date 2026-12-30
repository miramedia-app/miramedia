"""Commit an intent before the client add. A lost reply is never a retry signal."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import Update, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia import database
from miramedia.exceptions import ConflictError
from miramedia.indexers.schemas import IndexerQueryResult, IndexerQueryResultId
from miramedia.torrents.recovery_models import AcquisitionAttempt as Attempt
from miramedia.torrents.schemas import MediaType, Quality, Torrent, TorrentStatus

if TYPE_CHECKING:
    from miramedia.movies.repository import MovieRepository
    from miramedia.shows.repository import ShowRepository
    from miramedia.torrents.service import TorrentService

log = logging.getLogger(__name__)
REVIEW_TTL = timedelta(minutes=5)
_DISPATCH_GRACE = timedelta(minutes=5)
ACTIVE_STATES = ("prepared", "dispatched", "outcome_unknown")
_REVIEW_ACTIONS = ("retry_import", "check_client")
_TERMINAL = ("confirmed", "rejected", "expired")
_TRANSITIONS = {
    "prepared": ("dispatched", "rejected"),
    "dispatched": ("dispatched", "confirmed", "rejected", "outcome_unknown"),
    "outcome_unknown": ("dispatched",),
}
_STALE = "This review expired or changed. Preview recovery again."


class AcquisitionOutcomeUnknownError(ConflictError):
    """Nothing else may be sent until we have positive client evidence."""

    def __init__(self) -> None:
        super().__init__(
            "A download may already be in the client. Check its status before trying again."
        )


class AcquisitionAlreadyLinkedError(ConflictError):
    """An earlier trigger already linked this job to the requested media."""


class ClientRejectedError(RuntimeError):
    """The add was never sent or the client explicitly refused it."""


def fingerprint(*values: object) -> str:
    data = json.dumps(values, default=str, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def source_revision(result: IndexerQueryResult) -> str:
    # A fresh search has a new result ID. Reviews bind that ID separately.
    # Never retain the source address or body on the ledger.
    return fingerprint(
        result.source_site_id,
        result.source_config_revision,
        result.title,
        result.download_url,
        result.size,
        result.usenet,
    )


def build_attempt(
    *,
    result: IndexerQueryResult,
    principal_id: UUID | None,
    media_type: MediaType,
    media_id: UUID,
    client_key: str,
    payload_key: str,
    variant: str = "",
    library: str | None = None,
    quality_override: Quality | None = None,
    episode_target: tuple[int, int] | None = None,
    now: datetime | None = None,
) -> Attempt:
    stamp = now or datetime.now(UTC)
    return Attempt(
        id=uuid4(),
        state="prepared",
        action="add",
        revision=0,
        # Serialize overlapping episode and pack adds too. This key survives a crash.
        operation_key=f"add:{media_type.value}:{media_id}",
        principal_id=principal_id,
        media_type=media_type.value,
        media_id=media_id,
        scope={
            # Uploaded NZB bytes are dropped from search storage after the add.
            # Pin their digest for approval without needing the upload to poll a known job.
            "upload_digest": hashlib.sha256(result.nzb).hexdigest()
            if result.nzb is not None
            else None,
            "episode_target": list(episode_target) if episode_target else None,
            "seasons": result.season if media_type == MediaType.show else [],
            "episodes": result.episode if media_type == MediaType.show else [],
            "variant": variant,
            "library": library,
            "quality_override": int(quality_override)
            if quality_override is not None
            else None,
        },
        client_key=client_key,
        result_id=result.id,
        source_site_id=result.source_site_id,
        source_revision=source_revision(result),
        payload_key=payload_key,
        job_id=None if result.usenet else payload_key,
        torrent_id=None,
        created_at=stamp,
        updated_at=stamp,
        expires_at=stamp + REVIEW_TTL,
    )


def check_review(review: Attempt, current: Attempt, *, now: datetime) -> None:
    if (
        review.state != "prepared"
        or review.expires_at <= now
        or any(
            getattr(review, field) != getattr(current, field)
            for field in (
                "principal_id",
                "action",
                "media_type",
                "media_id",
                "scope",
                "client_key",
                "result_id",
                "source_site_id",
                "source_revision",
                "payload_key",
                "job_id",
                "torrent_id",
            )
        )
    ):
        raise ConflictError(_STALE)


def transition_statement(item: Attempt, state: str, **changes: object) -> Update:
    if state not in _TRANSITIONS.get(item.state, ()):
        raise ConflictError(_STALE)
    stmt = update(Attempt).where(
        Attempt.id == item.id,
        Attempt.action == item.action,
        Attempt.operation_key == item.operation_key,
        Attempt.state == item.state,
        Attempt.revision == item.revision,
    )
    if item.state == "prepared":
        stmt = stmt.where(Attempt.expires_at > func.clock_timestamp())
    elif item.action in _REVIEW_ACTIONS:
        stmt = stmt.where(Attempt.updated_at > func.clock_timestamp() - _DISPATCH_GRACE)
    if state == "dispatched" and item.action == "add":
        # Pin the exact persisted result in the transaction that authorizes
        # dispatch. If a concurrent purge won, the FK fails before the RPC.
        stmt = stmt.where(Attempt.result_id.is_not(None))
        changes["pending_result_id"] = Attempt.result_id
    if state in _TERMINAL:
        changes["operation_key"] = None
        changes["pending_result_id"] = None
    return (
        stmt.values(
            state=state,
            updated_at=func.clock_timestamp(),
            revision=Attempt.revision + 1,
            **changes,
        )
        .returning(Attempt.id)
        .execution_options(synchronize_session=False)
    )


def reclaim_reviews_statement() -> Update:
    """Retire a lost review. Never replay its side effect or expire an add."""
    stale = (
        select(
            Attempt.id,
            Attempt.action,
            Attempt.operation_key,
            Attempt.revision,
            Attempt.updated_at,
        )
        .where(
            Attempt.state == "dispatched",
            Attempt.action.in_(_REVIEW_ACTIONS),
            Attempt.operation_key.is_not(None),
            Attempt.updated_at <= func.clock_timestamp() - _DISPATCH_GRACE,
        )
        .order_by(Attempt.updated_at, Attempt.id)
        .limit(100)
        .with_for_update(skip_locked=True)
        .cte("stale_reviews")
    )
    return (
        update(Attempt)
        .where(
            Attempt.id == stale.c.id,
            Attempt.action == stale.c.action,
            Attempt.state == "dispatched",
            Attempt.operation_key == stale.c.operation_key,
            Attempt.revision == stale.c.revision,
            Attempt.updated_at == stale.c.updated_at,
        )
        .values(
            state="expired",
            operation_key=None,
            revision=Attempt.revision + 1,
            updated_at=func.clock_timestamp(),
        )
        .execution_options(synchronize_session=False)
    )


def renew_review_statement(item: Attempt) -> Update:
    return (
        update(Attempt)
        .where(
            Attempt.id == item.id,
            Attempt.action.in_(_REVIEW_ACTIONS),
            Attempt.action == item.action,
            Attempt.operation_key == item.operation_key,
            Attempt.state == "dispatched",
            Attempt.revision == item.revision,
            Attempt.updated_at > func.clock_timestamp() - _DISPATCH_GRACE,
        )
        .values(updated_at=func.clock_timestamp())
        .returning(Attempt.id)
        .execution_options(synchronize_session=False)
    )


@asynccontextmanager
async def keep_review_alive(item: Attempt) -> AsyncGenerator[None]:
    """Long imports renew only their own claim. Cancellation leaves it to expire."""

    async def renew() -> None:
        while True:
            await asyncio.sleep(60)
            try:
                async with database.background_session() as db:
                    if await db.scalar(renew_review_statement(item)) is None:
                        return
            except Exception as exc:  # noqa: BLE001 — the next tick can retry within the lease
                log.warning("Could not renew recovery review (%s)", type(exc).__name__)

    task = asyncio.create_task(renew())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class AcquisitionRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def prepare(self, item: Attempt) -> None:
        """One unique active key. Release only approvals that never dispatched."""
        if item.operation_key is not None:
            await self.db.execute(
                update(Attempt)
                .where(
                    Attempt.operation_key == item.operation_key,
                    Attempt.state == "prepared",
                    Attempt.expires_at <= func.clock_timestamp(),
                )
                .values(state="expired", operation_key=None)
            )
        values = {
            column.key: getattr(item, column.key)
            for column in Attempt.__table__.columns
        }
        stmt = (
            insert(Attempt)
            .values(**values)
            .on_conflict_do_nothing()
            .returning(Attempt.id)
        )
        if await self.db.scalar(stmt) is None:
            raise AcquisitionOutcomeUnknownError
        # An ordinary proactive connection release can swallow commit errors.
        # A failed intent commit MUST stop dispatch.
        await self.db.commit()

    async def linked_job(self, item: Attempt) -> UUID | None:
        """Check again after claiming the active key. Overlapping feeds can finish in either order."""
        from miramedia.movies.models import MovieFile
        from miramedia.shows.models import Episode, EpisodeFile, Season
        from miramedia.torrents.models import Torrent as TorrentRow

        if item.media_type == "movie":
            linked = exists().where(
                MovieFile.movie_id == item.media_id,
                MovieFile.torrent_id == Attempt.torrent_id,
                MovieFile.variant == item.scope["variant"],
            )
        else:
            linked = exists().where(
                EpisodeFile.torrent_id == Attempt.torrent_id,
                EpisodeFile.variant == item.scope["variant"],
                Episode.id == EpisodeFile.episode_id,
                Season.id == Episode.season_id,
                Season.show_id == item.media_id,
            )
        return await self.db.scalar(
            select(Attempt.torrent_id)
            .join(TorrentRow, TorrentRow.id == Attempt.torrent_id)
            .where(
                Attempt.media_type == item.media_type,
                Attempt.media_id == item.media_id,
                Attempt.action == "add",
                Attempt.state == "confirmed",
                Attempt.payload_key == item.payload_key,
                Attempt.client_key == item.client_key,
                # A title/size block key is insufficient for Usenet job reuse.
                (Attempt.source_revision == item.source_revision)
                if item.job_id is None
                else (Attempt.job_id == item.job_id),
                Attempt.scope == item.scope,
                TorrentRow.hash == Attempt.job_id,
                linked,
            )
            .order_by(Attempt.created_at.desc())
            .limit(1)
        )

    async def advance(self, item: Attempt, state: str, **changes: object) -> None:
        try:
            changed = await self.db.scalar(transition_statement(item, state, **changes))
            if changed is None:
                raise ConflictError(_STALE)
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            raise ConflictError(_STALE) from None
        item.state = state
        item.revision += 1
        if state in _TERMINAL:
            item.operation_key = None
        for key, value in changes.items():
            setattr(item, key, value)

    async def get(self, attempt_id: UUID) -> Attempt:
        item = await self.db.get(Attempt, attempt_id, populate_existing=True)
        if item is None:
            raise ConflictError(_STALE)
        self.db.expunge(item)
        return item


async def reconcile_attempt(
    item: Attempt,
    result: IndexerQueryResult,
    *,
    service: TorrentService,
    show_repository: ShowRepository,
    movie_repository: MovieRepository,
) -> bool:
    """Adopt only a positively identified job. A missing or stale poll proves nothing."""
    repo = service.torrent_repository
    if (
        item.action != "add"
        or item.state not in ("outcome_unknown", "dispatched")
        or not item.job_id
        or item.result_id != result.id
        or item.source_revision != source_revision(result)
        or (
            result.nzb is not None
            and item.scope.get("upload_digest")
            != hashlib.sha256(result.nzb).hexdigest()
        )
        or item.client_key != service.download_manager.client_identity(result)
        or (not result.usenet and item.job_id != item.payload_key)
        or await repo.is_hash_blocked(item.payload_key)
    ):
        return False
    probe = Torrent(
        title=result.title,
        quality=result.quality,
        status=TorrentStatus.unknown,
        hash=item.job_id,
        usenet=result.usenet,
        release_key=item.payload_key if result.usenet else None,
    )
    await database.release_session_before_external_io(repo.db)
    job = await asyncio.to_thread(service.download_manager.find_job, probe)
    if not job or job.hash != item.job_id or job.usenet != result.usenet:
        return False
    if await repo.is_hash_blocked(item.payload_key):
        return False
    # CAS ownership before writing any link. A crash here is still uncertain.
    await repo.acquisitions.advance(item, "dispatched")
    scope = item.scope
    target = scope["episode_target"]
    await service.download_and_link(
        indexer_result=result,
        media_type=MediaType(item.media_type),
        media_id=item.media_id,
        variant=scope["variant"],
        quality_override=Quality(scope["quality_override"])
        if scope["quality_override"] is not None
        else None,
        episode_target=(target[0], target[1]) if target else None,
        show_repository=show_repository,
        movie_repository=movie_repository,
        principal_id=item.principal_id,
        recovered=(item, job),
    )
    return True


async def reconcile_by_id(db: AsyncSession, attempt_id: UUID) -> bool:
    """Use only still-authorized local records. Missing result or unsupported job waits for review."""
    from miramedia.auth.db import User
    from miramedia.indexers.repository import IndexerRepository
    from miramedia.movies.repository import MovieRepository
    from miramedia.movies.schemas import MovieId
    from miramedia.shows.repository import ShowRepository
    from miramedia.shows.schemas import ShowId
    from miramedia.torrents.repository import TorrentRepository
    from miramedia.torrents.service import TorrentService

    repo = TorrentRepository(db)
    item = await repo.acquisitions.get(attempt_id)
    if (
        not item.result_id
        or not item.job_id
        or item.state not in ("outcome_unknown", "dispatched")
    ):
        return False
    if (
        item.state == "dispatched"
        and item.updated_at > datetime.now(UTC) - _DISPATCH_GRACE
    ):
        return False
    if item.principal_id and not await db.scalar(
        select(User.id).where(
            User.id == item.principal_id, User.is_superuser, User.is_active
        )
    ):
        return False
    result = await IndexerRepository(db).get_result(
        IndexerQueryResultId(item.result_id), for_recovery=True
    )
    # ON DELETE SET NULL removes the source ID, but its original revision
    # still identifies the selected result. No new source fetch is permitted.
    if (
        item.source_site_id
        and result.source_site_id is None
        and result.source_config_revision is not None
    ):
        result = result.model_copy(update={"source_site_id": item.source_site_id})
    movies = MovieRepository(db)
    shows = ShowRepository(db)
    media = (
        await movies.get_movie_by_id(MovieId(item.media_id))
        if item.media_type == "movie"
        else await shows.get_show_by_id(ShowId(item.media_id))
    )
    if media.skipped:
        return False
    return await reconcile_attempt(
        item,
        result,
        service=TorrentService(repo),
        show_repository=shows,
        movie_repository=movies,
    )


async def reconcile_pending(db: AsyncSession) -> int:
    """One bounded maintenance page. A failed poll rotates behind the others."""
    cutoff = datetime.now(UTC)
    await db.execute(reclaim_reviews_statement())
    await db.execute(
        update(Attempt)
        .where(Attempt.state == "prepared", Attempt.expires_at <= cutoff)
        .values(state="expired", operation_key=None)
    )
    old = (
        select(Attempt.id)
        .where(
            Attempt.state.in_(_TERMINAL),
            Attempt.updated_at < cutoff - timedelta(days=7),
        )
        .order_by(Attempt.updated_at, Attempt.id)
        .limit(500)
    )
    await db.execute(delete(Attempt).where(Attempt.id.in_(old)))
    ids = list(
        await db.scalars(
            select(Attempt.id)
            .where(
                Attempt.action == "add",
                Attempt.job_id.is_not(None),
                or_(
                    Attempt.state == "outcome_unknown",
                    (Attempt.state == "dispatched")
                    & (Attempt.updated_at <= cutoff - _DISPATCH_GRACE),
                ),
            )
            .order_by(Attempt.updated_at, Attempt.id)
            .limit(20)
        )
    )
    await db.commit()
    recovered = 0
    for key in ids:
        try:
            if await reconcile_by_id(db, key):
                recovered += 1
                continue
        except Exception as exc:  # noqa: BLE001 — isolate failed clients
            await db.rollback()
            log.warning("Acquisition check did not complete (%s)", type(exc).__name__)
        await db.execute(
            update(Attempt)
            .where(
                Attempt.id == key,
                Attempt.state.in_(("outcome_unknown", "dispatched")),
                Attempt.updated_at <= cutoff,
            )
            .values(state="outcome_unknown", updated_at=func.clock_timestamp())
        )
        await db.commit()
    return recovered
