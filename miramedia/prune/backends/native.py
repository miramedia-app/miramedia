import asyncio
from collections.abc import AsyncGenerator, Callable, Collection, Iterable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Literal, NoReturn
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.background_services import bg_movie_service, bg_show_service
from miramedia.config import MiraMediaConfig
from miramedia.disk_answer import require_disk_answer
from miramedia.imports.files import delete_files_matching_stems
from miramedia.movies.models import MovieFile
from miramedia.movies.schemas import MovieId
from miramedia.prune import recycle
from miramedia.prune.backends.abstract import AbstractPruneBackend
from miramedia.prune.eligibility import (
    PruneCandidate,
    criteria_eligible,
    hard_excluded,
)
from miramedia.prune.repository import PruneRepository
from miramedia.shows.models import EpisodeFile
from miramedia.shows.schemas import EpisodeId
from miramedia.storage.volumes import probe_volume


class PruneApplyError(RuntimeError):
    """The fresh candidate no longer meets the preview's safety contract."""


def _require_fresh_candidate(
    preview: PruneCandidate,
    current: PruneCandidate | None,
    config: MiraMediaConfig,
    now: datetime,
    free_bytes: int | None = None,
) -> PruneCandidate:
    policy = config.prune

    def reject(message: str) -> NoReturn:
        raise PruneApplyError(message)

    if current is None or set(current.file_ids) != set(preview.file_ids):
        reject("the files changed after the selection")
    if current.library != preview.library or current.volume_path != preview.volume_path:
        reject("the title moved to another library")
    if not policy.enabled or not policy.apply:
        reject("Prune apply was disabled before deletion")
    if preview.kind == "movie" and not policy.include_movies:
        reject("movies are not included")
    if preview.kind == "episode" and not policy.include_episodes:
        reject("episodes are not included")
    if protection := hard_excluded(current, policy):
        reject(f"the title is protected now ({protection})")
    eligible, _ = criteria_eligible(current, policy, now)
    if not eligible:
        reject("the title does not match the rules now")
    if not (policy.expiry_enabled or policy.space_enabled):
        reject("no deletion trigger is on")
    if policy.space_enabled and not policy.expiry_enabled:
        if free_bytes is None:
            reject("Prune could not verify current free-space level")
        if free_bytes >= int(policy.target_free_gb * 1024**3):
            reject("the free space reached the target")
    return current


RemoveFiles = Callable[[Path, Iterable[str]], None]


@asynccontextmanager
async def file_remover(
    db: AsyncSession,
    *,
    kind: Literal["movie", "episode"],
    media_id: UUID,
    title: str,
    file_ids: Collection[UUID],
    library_root: Path,
    recycle_days: int,
    replaced: bool = False,
) -> AsyncGenerator[RemoveFiles]:
    """Yield a function that deletes files, or moves them to the recycle bin."""
    if recycle_days <= 0:
        yield partial(delete_files_matching_stems, strict=True)
        return
    model = MovieFile if kind == "movie" else EpisodeFile
    found = await db.scalars(select(model).where(model.id.in_(file_ids)))
    rows = [recycle.row_values(row) for row in found]
    entry_dir: Path | None = None

    def move(directory: Path, stems: Iterable[str]) -> None:
        nonlocal entry_dir
        if entry_dir is None:
            _entry, entry_dir = recycle.create_entry(
                library_root,
                directory,
                kind=kind,
                media_id=media_id,
                title=title,
                rows=rows,
                keep=timedelta(days=recycle_days),
                replaced=replaced,
            )
        recycle.move_to_entry(directory, stems, entry_dir)

    try:
        yield move
    except BaseException:
        if entry_dir is not None:
            await asyncio.to_thread(recycle.discard_empty_entry, entry_dir)
        raise


class NativePruneBackend(AbstractPruneBackend):
    def __init__(self, config: MiraMediaConfig | None = None) -> None:
        self.config = config or MiraMediaConfig()

    @property
    def name(self) -> str:
        return "native"

    def _remover(
        self, db: AsyncSession, candidate: PruneCandidate
    ) -> AbstractAsyncContextManager[RemoveFiles]:
        return file_remover(
            db,
            kind=candidate.kind,
            media_id=candidate.media_id,
            title=candidate.title,
            file_ids=candidate.file_ids,
            library_root=Path(candidate.volume_path),
            recycle_days=self.config.prune.recycle_days,
        )

    async def apply(self, candidate: PruneCandidate) -> None:
        policy = self.config.prune
        await require_disk_answer(Path(candidate.volume_path))
        free_bytes: int | None = None
        if policy.space_enabled and not policy.expiry_enabled:
            # Probe before opening a DB session so slow filesystem I/O does not hold a transaction.
            volume = await asyncio.to_thread(
                probe_volume, candidate.library, candidate.volume_path
            )
            free_bytes = volume.free_bytes

        if candidate.kind == "movie":
            async with bg_movie_service() as service:
                db = service.movie_repository.db
                fresh = await PruneRepository(db).load_candidates(
                    include_movies=True,
                    include_episodes=False,
                    config=self.config,
                    media_id=candidate.media_id,
                )
                current = _require_fresh_candidate(
                    candidate,
                    fresh[0] if fresh else None,
                    self.config,
                    datetime.now(UTC),
                    free_bytes,
                )
                movie = await service.get_movie_by_id(MovieId(current.media_id))
                async with self._remover(db, current) as remove:
                    for file_id in current.file_ids:
                        await service.delete_movie_file(
                            movie, file_id, remove_files=remove
                        )
                await service.movie_repository.update_movie_skipped(
                    MovieId(current.media_id), True
                )
        else:
            async with bg_show_service() as service:
                db = service.show_repository.db
                fresh = await PruneRepository(db).load_candidates(
                    include_movies=False,
                    include_episodes=True,
                    config=self.config,
                    media_id=candidate.media_id,
                )
                current = _require_fresh_candidate(
                    candidate,
                    fresh[0] if fresh else None,
                    self.config,
                    datetime.now(UTC),
                    free_bytes,
                )
                async with self._remover(db, current) as remove:
                    for file_id in current.file_ids:
                        await service.delete_episode_file(file_id, remove_files=remove)
                await service.show_repository.update_episode_skipped(
                    EpisodeId(current.media_id), True
                )
