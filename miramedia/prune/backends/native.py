import asyncio
from datetime import UTC, datetime

from miramedia.background_services import bg_movie_service, bg_show_service
from miramedia.config import MiraMediaConfig
from miramedia.movies.schemas import MovieId
from miramedia.prune.backends.abstract import AbstractPruneBackend
from miramedia.prune.eligibility import (
    PruneCandidate,
    criteria_eligible,
    hard_excluded,
)
from miramedia.prune.repository import PruneRepository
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
    if current is None or set(current.file_ids) != set(preview.file_ids):
        raise PruneApplyError
    if current.library != preview.library or current.volume_path != preview.volume_path:
        raise PruneApplyError
    policy = config.prune
    if not policy.enabled or not policy.apply:
        message = "Prune apply was disabled before deletion"
        raise PruneApplyError(message)
    if preview.kind == "movie" and not policy.include_movies:
        raise PruneApplyError
    if preview.kind == "episode" and not policy.include_episodes:
        raise PruneApplyError
    if hard_excluded(current, policy):
        raise PruneApplyError
    eligible, _ = criteria_eligible(current, policy, now)
    if not eligible:
        raise PruneApplyError
    if not (policy.expiry_enabled or policy.space_enabled):
        raise PruneApplyError
    if policy.space_enabled and not policy.expiry_enabled:
        if free_bytes is None:
            message = "Prune could not verify current free-space level"
            raise PruneApplyError(message)
        if free_bytes >= int(policy.target_free_gb * 1024**3):
            raise PruneApplyError
    return current


class NativePruneBackend(AbstractPruneBackend):
    def __init__(self, config: MiraMediaConfig | None = None) -> None:
        self.config = config or MiraMediaConfig()

    @property
    def name(self) -> str:
        return "native"

    async def apply(self, candidate: PruneCandidate) -> None:
        policy = self.config.prune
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
                for file_id in current.file_ids:
                    await service.delete_movie_file(
                        movie,
                        file_id,
                        delete_from_disk=True,
                        strict_disk_delete=True,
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
                for file_id in current.file_ids:
                    await service.delete_episode_file(
                        file_id, delete_from_disk=True, strict_disk_delete=True
                    )
                await service.show_repository.update_episode_skipped(
                    EpisodeId(current.media_id), True
                )
