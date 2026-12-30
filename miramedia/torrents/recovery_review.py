"""Read-only recovery decisions, and the exact facts a later approval must match."""

from __future__ import annotations

import asyncio
import os
import stat
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia import database
from miramedia.core.schemas import ResponseModel
from miramedia.exceptions import ConflictError, NotFoundError
from miramedia.file_status import ImportOutcome
from miramedia.indexers.release_identity import public_btih
from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.schemas import IndexerQueryResultId
from miramedia.indexers.scoring_observer import ScoringDecisionObserver
from miramedia.movies.models import MovieFile
from miramedia.movies.schemas import Movie, MovieId
from miramedia.shows.models import Episode, EpisodeFile, Season
from miramedia.shows.schemas import ShowId
from miramedia.torrents.evidence_store import saved_evidence
from miramedia.torrents.inspection import (
    TorrentFile,
    has_meaningful_video,
    is_disguised_file,
)
from miramedia.torrents.models import Torrent as TorrentRow
from miramedia.torrents.parsing import (
    is_malware_release_title,
    is_video_file,
    usenet_release_key,
)
from miramedia.torrents.paths import completed_dir_for_title
from miramedia.torrents.recovery import (
    REVIEW_TTL,
    fingerprint,
    source_revision,
)
from miramedia.torrents.recovery_models import AcquisitionAttempt as Attempt
from miramedia.torrents.schemas import Torrent, TorrentStatus

if TYPE_CHECKING:
    from miramedia.indexers.schemas import IndexerQueryResult
    from miramedia.movies.service import MovieService
    from miramedia.shows.service import ShowService
    from miramedia.torrents.schemas import ManualDownloadRequest, UnifiedDownloadRequest
    from miramedia.torrents.service import TorrentService


class RecoveryTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context: Literal["movie", "show"]
    media_id: UUID
    season_number: StrictInt | None = Field(default=None, ge=0, le=9999)
    episode_number: StrictInt | None = Field(default=None, ge=1, le=99999)
    indexer_result_id: UUID | None = None

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        if self.context == "movie" and (
            self.season_number is not None or self.episode_number is not None
        ):
            msg = "A movie does not take an episode or season."
            raise ValueError(msg)
        if self.context == "show" and self.season_number is None:
            msg = "Select a season."
            raise ValueError(msg)
        return self


class RecoveryPreview(ResponseModel):
    action: Literal[
        "retry_import",
        "find_another_release",
        "wait_for_metadata",
        "check_client",
        "check_storage",
    ]
    reason: str
    # A comparison token, never authorization to execute.
    revision: str | None = None


class RecoveryReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: RecoveryTarget
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class AcquisitionReview(ResponseModel):
    review_id: UUID
    expires_at: datetime


class RecoveryExecution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: RecoveryTarget
    review_id: UUID


class RecoveryResult(ResponseModel):
    message: str


@dataclass(frozen=True)
class Decision:
    preview: RecoveryPreview
    approval: Attempt | None = None
    torrent: Torrent | None = None
    pending: UUID | None = None


def _storage_fault() -> RecoveryPreview:
    return RecoveryPreview(
        action="check_storage",
        reason="The library or source is inaccessible. Check storage before you try again.",
    )


def _replacement(reason: str) -> RecoveryPreview:
    return RecoveryPreview(action="find_another_release", reason=reason)


def _writable(path: Path) -> bool:
    return path.is_dir() and os.access(path, os.W_OK | os.X_OK)


def _check_destination(parent: Path, target: Path) -> Path | None:
    """A new title may have no folder yet. Check the nearest existing directory."""
    root = parent.resolve(strict=True)
    current = target.resolve()
    if not current.is_relative_to(root):
        return None
    while current != root and not current.exists():
        current = current.parent
    return current if _writable(current) else None


def _walk_error(exc: OSError) -> None:
    raise exc


def inspect_copy(folder: Path | None, destination: Path) -> RecoveryPreview:
    """Read only contained, regular files from the exact completed folder."""
    if not _writable(destination):
        return _storage_fault()
    if not folder or not folder.is_dir() or folder.is_symlink():
        return _storage_fault()
    root = folder.resolve(strict=True)
    files: list[TorrentFile] = []
    revisions = []
    seen = 0
    for parent, directories, names in root.walk(
        follow_symlinks=False, on_error=_walk_error
    ):
        seen += len(names) + len(directories)
        if seen > 2_000:
            return RecoveryPreview(
                action="check_client",
                reason="Review this large file list in the client.",
            )
        for name in names:
            file = parent / name
            info = file.lstat()
            if not stat.S_ISREG(info.st_mode) or not file.resolve(
                strict=True
            ).is_relative_to(root):
                return _storage_fault()
            relative = file.relative_to(root)
            revisions.append(
                (
                    str(relative),
                    info.st_ino,
                    info.st_dev,
                    info.st_size,
                    info.st_mtime_ns,
                    info.st_ctime_ns,
                )
            )
            if is_video_file(file) and is_disguised_file(file):
                continue
            files.append(TorrentFile(relative, info.st_size))
    if not revisions or (files and not any(f.size > 0 for f in files)):
        return _storage_fault()
    if not has_meaningful_video(files):
        return _replacement(
            "The existing copy has no usable video. Check the release before you choose another."
        )
    return RecoveryPreview(
        action="retry_import",
        reason="The original video is present. Retry the import without downloading it again.",
        revision=fingerprint(root, destination.resolve(), sorted(revisions)),
    )


async def _pending(db: AsyncSession, target: RecoveryTarget) -> Attempt | None:
    stmt = select(Attempt).where(
        Attempt.action == "add",
        Attempt.media_type == target.context,
        Attempt.media_id == target.media_id,
        Attempt.state.in_(("dispatched", "outcome_unknown")),
    )
    return await db.scalar(stmt.limit(1))


async def _linked_torrent(
    db: AsyncSession,
    target: RecoveryTarget,
    payload: str | None,
) -> Torrent | None:
    stmt = select(TorrentRow)
    if target.context == "movie":
        stmt = stmt.join(MovieFile, MovieFile.torrent_id == TorrentRow.id).where(
            MovieFile.movie_id == target.media_id,
            MovieFile.import_status != ImportOutcome.imported,
        )
    else:
        stmt = (
            stmt.join(EpisodeFile, EpisodeFile.torrent_id == TorrentRow.id)
            .join(
                Episode,
                Episode.id == EpisodeFile.episode_id,
            )
            .join(Season, Season.id == Episode.season_id)
            .where(
                Season.show_id == target.media_id,
                Season.number == target.season_number,
                EpisodeFile.import_status != ImportOutcome.imported,
            )
        )
        if target.episode_number is not None:
            stmt = stmt.where(Episode.number == target.episode_number)
    if target.indexer_result_id is not None:
        if payload:
            stmt = stmt.where(
                (TorrentRow.hash == payload) | (TorrentRow.release_key == payload)
            )
        else:
            stmt = stmt.where(
                TorrentRow.id.in_(
                    select(Attempt.torrent_id).where(
                        Attempt.result_id == target.indexer_result_id,
                        Attempt.action == "add",
                        Attempt.media_id == target.media_id,
                        Attempt.media_type == target.context,
                    )
                )
            )
    row = await db.scalar(
        stmt.order_by(
            (TorrentRow.status == TorrentStatus.finished).desc(),
            TorrentRow.created_at.desc(),
            TorrentRow.id,
        ).limit(1)
    )
    return Torrent.model_validate(row) if row else None


def _decision(
    target: RecoveryTarget,
    principal_id: UUID,
    preview: RecoveryPreview,
    *,
    client_key: str,
    payload: str,
    job: str | None,
    torrent: Torrent | None = None,
    pending: Attempt | None = None,
) -> Decision:
    if not preview.revision:
        return Decision(preview)
    now = datetime.now(UTC)
    scope = target.model_dump(mode="json")
    if pending:
        scope["pending"] = str(pending.id)
    approval = Attempt(
        id=uuid4(),
        state="prepared",
        action=preview.action,
        revision=0,
        operation_key=None,
        principal_id=principal_id,
        media_type=target.context,
        media_id=target.media_id,
        scope=scope,
        client_key=client_key,
        result_id=target.indexer_result_id,
        source_site_id=pending.source_site_id if pending else None,
        source_revision=preview.revision,
        payload_key=payload,
        job_id=job,
        torrent_id=torrent.id if torrent else None,
        created_at=now,
        updated_at=now,
        expires_at=now + REVIEW_TTL,
    )
    return Decision(preview, approval, torrent, pending.id if pending else None)


def matches_pending_scope(target: RecoveryTarget, pending: Attempt) -> bool:
    """Never authorize an entire pack by selecting one episode within it."""
    if pending.media_id != target.media_id or pending.media_type != target.context:
        return False
    if target.context == "movie":
        return True
    explicit = pending.scope.get("episode_target")
    if explicit is not None:
        return explicit == [target.season_number, target.episode_number]
    episodes = [] if target.episode_number is None else [target.episode_number]
    return (
        pending.scope.get("seasons") == [target.season_number]
        and pending.scope.get("episodes") == episodes
    )


async def preview(
    target: RecoveryTarget,
    principal_id: UUID,
    *,
    service: TorrentService,
    movie_service: MovieService,
    show_service: ShowService,
) -> Decision:
    """Resolve the scope server-side. Do not call a client, mutate or queue work."""
    repo = service.torrent_repository
    db = repo.db
    episode_ids: set[UUID] = set()
    if target.context == "movie":
        media = await movie_service.get_movie_by_id(MovieId(target.media_id))
        movie_service.check_library_name(media.library)
    else:
        media = await show_service.get_show_by_id(ShowId(target.media_id))
        show_service.check_library_name(media.library)
        episode_ids = {
            ep.id
            for season in media.seasons
            if season.number == target.season_number and not season.skipped
            for ep in season.episodes
            if not ep.skipped
            and (target.episode_number is None or target.episode_number == ep.number)
        }
        if not episode_ids:
            msg = "This episode or season is unavailable."
            raise NotFoundError(msg)
    if media.skipped:
        msg = "This title is skipped."
        raise ConflictError(msg)

    def check_destination() -> tuple[Path | None, Path]:
        if isinstance(media, Movie):
            parent = movie_service._movie_library_parent(media)
            path = movie_service.get_movie_root_path(media, write=True)
        else:
            parent = show_service._show_library_parent(media)
            path = show_service.get_root_season_directory(
                media, target.season_number or 0, write=True
            )
        return _check_destination(parent, path), path

    await database.release_session_before_external_io(db)
    try:
        async with asyncio.timeout(5):
            destination, target_dir = await asyncio.to_thread(check_destination)
    except (TimeoutError, OSError):
        return Decision(_storage_fault())
    if destination is None:
        return Decision(_storage_fault())

    payload = None
    revision = None
    rejected = False
    facts = None
    if target.indexer_result_id:
        result = await IndexerRepository(db).get_result(
            IndexerQueryResultId(target.indexer_result_id)
        )
        payload = (
            usenet_release_key(result.title, result.size)
            if result.usenet
            else public_btih(result.download_url)
        )
        revision = source_revision(result)
        if not result.usenet:
            facts = await saved_evidence(
                db, result.source_site_id, target.context, target.media_id, payload
            )
        observer = ScoringDecisionObserver(max_candidates=1)
        if isinstance(media, Movie):
            movie_service.explain_release(media, result, observer=observer, query=None)
        else:
            show_service.explain_release(media, result, observer=observer, query=None)
        rejected = any(c.outcome == "rejected" for c in observer.report().candidates)
        rejected |= is_malware_release_title(result.title)

    pending = await _pending(db, target)
    if pending:
        # An episode-specific request cannot authorize an unrelated pack.
        same_result = not target.indexer_result_id or (
            pending.result_id == target.indexer_result_id
            and pending.source_revision == revision
        )
        allowed = bool(
            pending.job_id
            and same_result
            and matches_pending_scope(target, pending)
            and pending.principal_id in (None, principal_id)
            and not await repo.is_hash_blocked(pending.payload_key)
        )
        return _decision(
            target,
            principal_id,
            RecoveryPreview(
                action="check_client",
                reason="An earlier request has no confirmed result. Check the client before sending another.",
                revision=fingerprint(
                    pending.id, pending.revision, pending.source_revision, media.library
                )
                if allowed
                else None,
            ),
            client_key=pending.client_key,
            payload=pending.payload_key,
            job=pending.job_id,
            pending=pending,
        )

    torrent = await _linked_torrent(db, target, payload)
    deny_key = torrent.deny_key if torrent else payload
    if deny_key and await repo.is_hash_blocked(deny_key):
        if facts and facts.known and not facts.meaningful_video:
            return Decision(
                _replacement(
                    "This release failed the file check. It will stay blocked."
                )
            )
        return Decision(
            _replacement("This release is blocked. The block will stay in place.")
        )
    if torrent is None:
        if facts and facts.review:
            return Decision(
                _replacement(
                    "Check the title and year. The file names suggest a different release."
                )
            )
        if facts and facts.known and not facts.meaningful_video:
            return Decision(_replacement("The last file check found no usable video."))
        if rejected:
            return Decision(_replacement("The current rules reject this release."))
        if target.indexer_result_id and payload and not (facts and facts.known):
            return Decision(
                RecoveryPreview(
                    action="wait_for_metadata",
                    reason="No file list is available for this release.",
                )
            )
        return Decision(
            _replacement("There is no unfinished import for this selection.")
        )
    if not service.is_import_ready(torrent):
        if torrent.status in (TorrentStatus.paused, TorrentStatus.error):
            return Decision(
                RecoveryPreview(
                    action="check_client",
                    reason="The download is paused or has an error. Check it in Torrents.",
                )
            )
        return Decision(
            RecoveryPreview(
                action="wait_for_metadata",
                reason="Wait for the client to finish the current download.",
            )
        )

    movie_files = await repo.get_movie_files_of_torrent(torrent.id)
    episode_files = await repo.get_episode_files_of_torrent(torrent.id)
    if (
        any(
            row.movie_id != target.media_id or target.context != "movie"
            for row in movie_files
        )
        or any(row.episode_id not in episode_ids for row in episode_files)
        or not (movie_files or episode_files)
    ):
        return Decision(
            RecoveryPreview(
                action="check_client",
                reason="This job covers other items. Review the complete job in Imports.",
            )
        )
    links = sorted(
        (str(f.id), f.import_status, f.attempt_count, f.last_attempt_at)
        for f in [*movie_files, *episode_files]
    )
    await database.release_session_before_external_io(db)
    try:
        async with asyncio.timeout(5):
            copy = await asyncio.to_thread(
                lambda: inspect_copy(
                    completed_dir_for_title(torrent.title), destination
                )
            )
    except (TimeoutError, OSError):
        return Decision(_storage_fault())
    if copy.revision:
        copy.revision = fingerprint(
            copy.revision, links, torrent.id, media.library, target_dir, revision
        )
    return _decision(
        target,
        principal_id,
        copy,
        client_key="library",
        payload=deny_key or fingerprint(torrent.hash),
        job=torrent.hash,
        torrent=torrent,
    )


async def prepare_title_review(
    body: UnifiedDownloadRequest | ManualDownloadRequest,
    result: IndexerQueryResult,
    principal_id: UUID,
    service: TorrentService,
) -> AcquisitionReview:
    """Inspect the approved identity again during execution. Do not bypass file checks."""
    from miramedia.torrents.inspection import inspect_torrent
    from miramedia.torrents.recovery import build_attempt

    if not is_malware_release_title(result.title):
        msg = "This release does not need title approval."
        raise ConflictError(msg)
    repo = service.torrent_repository
    await IndexerRepository(repo.db).require_current_source(result)
    if result.usenet:
        key = usenet_release_key(result.title, result.size)
    else:
        await database.release_session_before_external_io(repo.db)
        inspection = await asyncio.to_thread(inspect_torrent, result)
        key = inspection.info_hash
    if not key or await repo.is_hash_blocked(key):
        msg = "This release is blocked or its identity is unavailable."
        raise ConflictError(msg)
    item = build_attempt(
        result=result,
        principal_id=principal_id,
        media_type=body.media_type,
        media_id=body.media_id,
        client_key=service.download_manager.client_identity(result),
        payload_key=key,
        variant=body.variant,
        quality_override=body.quality_override,
        library=body.library,
    )
    # The prompt may be cancelled. Claim the exclusive key only on confirmation.
    item.operation_key = None
    await repo.acquisitions.prepare(item)
    return AcquisitionReview(review_id=item.id, expires_at=item.expires_at)
