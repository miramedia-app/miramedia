"""Ownership-safe link-failure cleanup for reused torrent downloads."""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from miramedia.exceptions import (
    ConflictError,
    DownloadClientNotConfiguredError,
    MediaSkippedError,
)
from miramedia.file_status import ImportOutcome
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.movies.schemas import MovieFile, Quality
from miramedia.shows.schemas import (
    EpisodeFile,
    ShowId,
)
from miramedia.torrents.schemas import (
    HashConflictMode,
    MediaType,
    SaveTorrentOutcome,
    Torrent,
    TorrentClientAddResult,
    TorrentId,
    TorrentStatus,
)
from miramedia.torrents.service import TorrentService
from tests.fakes.acquisitions import MemoryAttempts
from tests.fakes.repositories import (
    FakeMovieRepository,
    FakeShowRepository,
    make_movie,
    make_show,
)

INFO_HASH = "a" * 40
MAGNET = f"magnet:?xt=urn:btih:{INFO_HASH}"


def _indexer_result(
    title: str,
    *,
    usenet: bool = False,
) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url=MAGNET if not usenet else "http://example/nzb",
        seeders=10,
        flags=[],
        size=1_000_000,
        usenet=usenet,
        age=1,
        indexer="fixture",
    )


@dataclass
class _ClientPayload:
    torrent: Torrent
    title: str


class StatefulDownloadClient:
    """In-memory client that tracks payloads by info-hash."""

    def __init__(self) -> None:
        self.payloads: dict[str, _ClientPayload] = {}
        self.removed_hashes: list[str] = []

    def client_identity(self, _result: IndexerQueryResult | Torrent) -> str:
        return "test-client"

    def find_job(self, torrent: Torrent) -> Torrent | None:
        payload = self.payloads.get(torrent.hash)
        return copy.deepcopy(payload.torrent) if payload else None

    def download(self, indexer_result: IndexerQueryResult) -> TorrentClientAddResult:
        return self.download_torrent(indexer_result)

    def download_torrent(
        self, indexer_result: IndexerQueryResult
    ) -> TorrentClientAddResult:
        if indexer_result.usenet:
            nzo = f"nzo-{len(self.payloads)}"
            torrent = Torrent(
                status=TorrentStatus.downloading,
                title=indexer_result.title,
                quality=indexer_result.quality,
                hash=nzo,
                usenet=True,
            )
            self.payloads[nzo] = _ClientPayload(
                torrent=copy.deepcopy(torrent), title=torrent.title
            )
            return TorrentClientAddResult(torrent=torrent, created_in_client=True)

        created = INFO_HASH not in self.payloads
        if created:
            torrent = Torrent(
                status=TorrentStatus.downloading,
                title=indexer_result.title,
                quality=indexer_result.quality,
                hash=INFO_HASH,
                usenet=False,
            )
            self.payloads[INFO_HASH] = _ClientPayload(
                torrent=copy.deepcopy(torrent), title=torrent.title
            )
        else:
            existing = self.payloads[INFO_HASH].torrent
            torrent = existing.model_copy(update={"title": indexer_result.title})
        return TorrentClientAddResult(torrent=torrent, created_in_client=created)

    def remove_torrent(self, torrent: Torrent, delete_data: bool = False) -> None:
        self.removed_hashes.append(torrent.hash)
        if delete_data:
            self.payloads.pop(torrent.hash, None)

    def get_torrent_status(
        self, torrent: Torrent
    ) -> tuple[TorrentStatus, float, int, int, int]:
        payload = self.payloads.get(torrent.hash)
        if payload is None:
            return TorrentStatus.unknown, 0.0, 0, 0, 0
        return payload.torrent.status, payload.torrent.progress, 0, 0, 0

    def pause_torrent(self, torrent: Torrent) -> None:
        payload = self.payloads.get(torrent.hash)
        if payload is not None:
            payload.torrent.status = TorrentStatus.paused

    def resume_torrent(self, torrent: Torrent) -> None:
        payload = self.payloads.get(torrent.hash)
        if payload is not None:
            payload.torrent.status = TorrentStatus.downloading


class OwnershipTorrentRepository:
    """Hash-upsert torrent store with episode/movie link indexes."""

    def __init__(
        self,
        *,
        show_repo: FakeShowRepository,
        movie_repo: FakeMovieRepository,
    ) -> None:
        self.show_repo = show_repo
        self.movie_repo = movie_repo
        self.db = show_repo.db
        self.acquisitions = MemoryAttempts()
        self.torrents: dict[TorrentId, Torrent] = {}
        self._by_hash: dict[str, TorrentId] = {}
        self.episode_files: dict[TorrentId, list[EpisodeFile]] = {}
        self.movie_files: dict[TorrentId, list[MovieFile]] = {}
        self.blocked_hashes: set[str] = set()
        self.deleted_ids: list[TorrentId] = []

    async def is_hash_blocked(self, info_hash: str) -> bool:
        return info_hash.lower() in self.blocked_hashes

    async def save_torrent(
        self, torrent: Torrent, *, on_hash_conflict: HashConflictMode = "merge"
    ) -> Torrent:
        return (
            await self.save_torrent_outcome(torrent, on_hash_conflict=on_hash_conflict)
        ).torrent

    async def save_torrent_outcome(
        self, torrent: Torrent, *, on_hash_conflict: HashConflictMode = "merge"
    ) -> SaveTorrentOutcome:
        key = torrent.hash.lower()
        existing_id = self._by_hash.get(key)
        if existing_id is not None:
            if on_hash_conflict == "preserve":
                return SaveTorrentOutcome(
                    torrent=self.torrents[existing_id], inserted=False
                )
            stored = self.torrents[existing_id]
            updated = stored.model_copy(
                update={
                    "status": torrent.status,
                    "title": torrent.title,
                    "quality": torrent.quality,
                    "usenet": torrent.usenet,
                }
            )
            self.torrents[existing_id] = updated
            return SaveTorrentOutcome(torrent=updated, inserted=False)
        self.torrents[torrent.id] = torrent
        self._by_hash[key] = torrent.id
        return SaveTorrentOutcome(torrent=torrent, inserted=True)

    async def get_torrent_by_id(self, torrent_id: TorrentId) -> Torrent:
        return self.torrents[torrent_id]

    async def is_unlinked(
        self, torrent: Torrent, *, excluding_attempt: uuid.UUID | None = None
    ) -> bool:
        from miramedia.torrents.recovery import ACTIVE_STATES

        return (
            torrent.id in self.torrents
            and not await self.get_movie_files_of_torrent(torrent.id)
            and not await self.get_episode_files_of_torrent(torrent.id)
            and not any(
                row.id != excluding_attempt
                and row.state in ACTIVE_STATES
                and (row.job_id == torrent.hash or row.torrent_id == torrent.id)
                for row in self.acquisitions.rows.values()
            )
        )

    async def get_episode_files_of_torrent(
        self, torrent_id: TorrentId
    ) -> list[EpisodeFile]:
        return [
            row
            for row in self.show_repo.episode_files.values()
            if row.torrent_id == torrent_id
        ]

    async def get_movie_files_of_torrent(
        self, torrent_id: TorrentId
    ) -> list[MovieFile]:
        return [
            row
            for row in self.movie_repo.movie_files.values()
            if row.torrent_id == torrent_id
        ]

    async def delete_torrent(
        self,
        torrent_id: TorrentId,
        delete_associated_media_files: bool = False,  # noqa: ARG002
    ) -> None:
        self.deleted_ids.append(torrent_id)
        torrent = self.torrents.pop(torrent_id, None)
        if torrent is not None:
            self._by_hash.pop(torrent.hash.lower(), None)

    async def record_torrent_downloaded(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _wire_show_repo(repo: FakeShowRepository) -> None:
    async def get_season_by_number(*, season_number: int, show_id: ShowId) -> Any:
        from miramedia.exceptions import NotFoundError

        show = repo.shows[show_id]
        for season in show.seasons:
            if int(season.number) == season_number:
                return season
        msg = f"season {season_number} not found"
        raise NotFoundError(msg)

    repo.get_season_by_number = get_season_by_number  # type: ignore[method-assign]

    async def delete_episode_file(file_id: uuid.UUID) -> None:
        row = repo.episode_files.pop(file_id, None)
        if row is None:
            return
        episode = repo.episodes[row.episode_id]
        episode.episode_files = [f for f in episode.episode_files if f.id != file_id]
        repo.episodes[row.episode_id] = episode

    repo.delete_episode_file = delete_episode_file  # type: ignore[method-assign]


def _wire_movie_repo(repo: FakeMovieRepository) -> None:
    async def delete_movie_file(file_id: uuid.UUID) -> None:
        repo.movie_files.pop(file_id, None)

    repo.delete_movie_file = delete_movie_file  # type: ignore[method-assign]


@dataclass
class Harness:
    client: StatefulDownloadClient
    torrent_repo: OwnershipTorrentRepository
    show_repo: FakeShowRepository
    movie_repo: FakeMovieRepository
    service: TorrentService


def _build_harness() -> Harness:
    show_repo = FakeShowRepository()
    movie_repo = FakeMovieRepository()
    _wire_show_repo(show_repo)
    _wire_movie_repo(movie_repo)
    torrent_repo = OwnershipTorrentRepository(
        show_repo=show_repo, movie_repo=movie_repo
    )
    client = StatefulDownloadClient()
    service = TorrentService(
        torrent_repository=torrent_repo,  # type: ignore[arg-type]
        download_manager=client,  # type: ignore[arg-type]
    )
    return Harness(
        client=client,
        torrent_repo=torrent_repo,
        show_repo=show_repo,
        movie_repo=movie_repo,
        service=service,
    )


async def _run_download_and_link(
    harness: Harness,
    *,
    media_type: MediaType,
    media_id: uuid.UUID,
    title: str,
) -> None:
    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        await harness.service.download_and_link(
            indexer_result=_indexer_result(title),
            media_type=media_type,
            media_id=media_id,
            show_repository=harness.show_repo if media_type == MediaType.show else None,
            movie_repository=harness.movie_repo
            if media_type == MediaType.movie
            else None,
        )


@pytest.mark.anyio
async def test_reused_movie_grab_preserves_original_on_duplicate_link() -> None:
    harness = _build_harness()
    movie = make_movie(name="Reuse Movie")
    harness.movie_repo.add_movie(movie)
    canonical_id = TorrentId(uuid.uuid4())
    original_title = "Original Movie 1080p WEB-DL"
    harness.torrent_repo.torrents[canonical_id] = Torrent(
        id=canonical_id,
        status=TorrentStatus.paused,
        title=original_title,
        quality=Quality.fullhd,
        hash=INFO_HASH,
    )
    harness.torrent_repo._by_hash[INFO_HASH] = canonical_id
    payload_torrent = harness.torrent_repo.torrents[canonical_id].model_copy(
        update={"status": TorrentStatus.downloading}
    )
    harness.client.payloads[INFO_HASH] = _ClientPayload(
        torrent=payload_torrent,
        title=original_title,
    )
    existing_file = MovieFile(
        movie_id=movie.id,
        quality=Quality.fullhd,
        torrent_id=canonical_id,
        source_info_hash=INFO_HASH,
        variant="",
        import_status=ImportOutcome.imported,
    )
    harness.movie_repo.movie_files[existing_file.id] = existing_file
    harness.torrent_repo.movie_files[canonical_id] = [existing_file]

    with pytest.raises(ConflictError):
        await _run_download_and_link(
            harness,
            media_type=MediaType.movie,
            media_id=movie.id,
            title="Reuse Movie 1080p WEB-DL x264",
        )

    assert INFO_HASH in harness.client.payloads
    assert INFO_HASH not in harness.client.removed_hashes
    assert canonical_id not in harness.torrent_repo.deleted_ids
    assert harness.torrent_repo.torrents[canonical_id].title == original_title
    assert harness.torrent_repo.torrents[canonical_id].status == TorrentStatus.paused
    assert (
        harness.client.payloads[INFO_HASH].torrent.status == TorrentStatus.downloading
    )
    assert len(harness.movie_repo.movie_files) == 1


@pytest.mark.anyio
async def test_reused_duplicate_link_keeps_client_downloading() -> None:
    harness = _build_harness()
    movie = make_movie(name="Active Reuse Movie")
    harness.movie_repo.add_movie(movie)
    canonical_id = TorrentId(uuid.uuid4())
    harness.torrent_repo.torrents[canonical_id] = Torrent(
        id=canonical_id,
        status=TorrentStatus.downloading,
        title="Active Reuse Movie 1080p",
        quality=Quality.fullhd,
        hash=INFO_HASH,
    )
    harness.torrent_repo._by_hash[INFO_HASH] = canonical_id
    harness.client.payloads[INFO_HASH] = _ClientPayload(
        torrent=harness.torrent_repo.torrents[canonical_id],
        title="Active Reuse Movie 1080p",
    )
    existing_file = MovieFile(
        movie_id=movie.id,
        quality=Quality.fullhd,
        torrent_id=canonical_id,
        source_info_hash=INFO_HASH,
        variant="",
        import_status=ImportOutcome.imported,
    )
    harness.movie_repo.movie_files[existing_file.id] = existing_file

    with pytest.raises(ConflictError):
        await _run_download_and_link(
            harness,
            media_type=MediaType.movie,
            media_id=movie.id,
            title="Active Reuse Movie 1080p WEB-DL",
        )

    assert INFO_HASH in harness.client.payloads
    assert INFO_HASH not in harness.client.removed_hashes
    assert (
        harness.client.payloads[INFO_HASH].torrent.status == TorrentStatus.downloading
    )
    assert existing_file.id in harness.movie_repo.movie_files


@pytest.mark.anyio
async def test_cleanup_retains_shared_torrent_when_foreign_link_exists() -> None:
    harness = _build_harness()
    movie = make_movie(name="Shared Torrent Movie")
    harness.movie_repo.add_movie(movie)
    new_hash = "e" * 40
    magnet = f"magnet:?xt=urn:btih:{new_hash}"

    class NewHashClient(StatefulDownloadClient):
        def download_torrent(
            self, indexer_result: IndexerQueryResult
        ) -> TorrentClientAddResult:
            torrent = Torrent(
                status=TorrentStatus.downloading,
                title=indexer_result.title,
                quality=indexer_result.quality,
                hash=new_hash,
                usenet=False,
            )
            self.payloads[new_hash] = _ClientPayload(
                torrent=copy.deepcopy(torrent), title=torrent.title
            )
            return TorrentClientAddResult(torrent=torrent, created_in_client=True)

    harness.client = NewHashClient()
    harness.service.download_manager = harness.client  # type: ignore[assignment]

    result = IndexerQueryResult(
        title="Shared Torrent Movie 1080p WEB-DL",
        download_url=magnet,
        seeders=5,
        flags=[],
        size=500,
        usenet=False,
        age=1,
        indexer="fixture",
    )
    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        acquisition = await harness.service.download(
            indexer_result=result, media_id=movie.id, media_type=MediaType.movie
        )

    foreign_link = MovieFile(
        movie_id=movie.id,
        quality=Quality.hd,
        torrent_id=acquisition.torrent.id,
        source_info_hash=new_hash,
        variant="",
    )
    harness.movie_repo.movie_files[foreign_link.id] = foreign_link

    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        await harness.service._cleanup_after_link_failure(
            acquisition=acquisition,
            media_type=MediaType.movie,
            links_inserted=[],
            show_repository=None,
            movie_repository=harness.movie_repo,
        )

    assert new_hash in harness.client.payloads
    assert new_hash not in harness.client.removed_hashes
    assert acquisition.torrent.id in harness.torrent_repo.torrents
    assert foreign_link.id in harness.movie_repo.movie_files


@pytest.mark.anyio
async def test_reused_show_grab_preserves_existing_episode_link() -> None:
    harness = _build_harness()
    show = make_show(name="Reuse Show")
    harness.show_repo.add_show(show)
    episode_id = show.seasons[0].episodes[0].id
    canonical_id = TorrentId(uuid.uuid4())
    harness.torrent_repo.torrents[canonical_id] = Torrent(
        id=canonical_id,
        status=TorrentStatus.finished,
        title="Reuse Show S01E01 1080p",
        quality=Quality.fullhd,
        hash=INFO_HASH,
    )
    harness.torrent_repo._by_hash[INFO_HASH] = canonical_id
    harness.client.payloads[INFO_HASH] = _ClientPayload(
        torrent=harness.torrent_repo.torrents[canonical_id],
        title="Reuse Show S01E01 1080p",
    )
    existing = EpisodeFile(
        episode_id=episode_id,
        quality=Quality.fullhd,
        torrent_id=canonical_id,
        source_info_hash=INFO_HASH,
        variant="",
        import_status=ImportOutcome.imported,
    )
    harness.show_repo.episode_files[existing.id] = existing
    harness.torrent_repo.episode_files[canonical_id] = [existing]

    with pytest.raises(ConflictError):
        await _run_download_and_link(
            harness,
            media_type=MediaType.show,
            media_id=show.id,
            title="Reuse Show S01E01 1080p WEB-DL",
        )

    assert INFO_HASH in harness.client.payloads
    assert canonical_id not in harness.torrent_repo.deleted_ids
    assert existing.id in harness.show_repo.episode_files


@pytest.mark.anyio
async def test_new_resource_link_failure_still_cleans_up() -> None:
    harness = _build_harness()
    movie = make_movie()
    harness.movie_repo.add_movie(movie)
    new_hash = "b" * 40
    magnet = f"magnet:?xt=urn:btih:{new_hash}"

    class SingleAddClient(StatefulDownloadClient):
        def download_torrent(
            self, indexer_result: IndexerQueryResult
        ) -> TorrentClientAddResult:
            torrent = Torrent(
                status=TorrentStatus.downloading,
                title=indexer_result.title,
                quality=indexer_result.quality,
                hash=new_hash,
                usenet=False,
            )
            self.payloads[new_hash] = _ClientPayload(
                torrent=copy.deepcopy(torrent), title=torrent.title
            )
            return TorrentClientAddResult(torrent=torrent, created_in_client=True)

    harness.client = SingleAddClient()
    harness.service.download_manager = harness.client  # type: ignore[assignment]

    async def conflict_add(*_a: object, **_k: object) -> MovieFile:
        msg = "duplicate"
        raise ConflictError(msg)

    harness.movie_repo.add_movie_file = conflict_add  # type: ignore[method-assign]

    result = IndexerQueryResult(
        title="New Movie 1080p WEB-DL",
        download_url=magnet,
        seeders=5,
        flags=[],
        size=500,
        usenet=False,
        age=1,
        indexer="fixture",
    )
    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        with pytest.raises(ConflictError):
            await harness.service.download_and_link(
                indexer_result=result,
                media_type=MediaType.movie,
                media_id=movie.id,
                movie_repository=harness.movie_repo,
            )

    assert new_hash not in harness.client.payloads
    assert new_hash in harness.client.removed_hashes
    assert len(harness.torrent_repo.torrents) == 0


@pytest.mark.anyio
async def test_successful_reuse_propagates_canonical_id() -> None:
    harness = _build_harness()
    movie = make_movie(name="Canonical Movie")
    harness.movie_repo.add_movie(movie)
    canonical_id = TorrentId(uuid.uuid4())
    harness.torrent_repo.torrents[canonical_id] = Torrent(
        id=canonical_id,
        status=TorrentStatus.downloading,
        title="Canonical Movie 1080p",
        quality=Quality.fullhd,
        hash=INFO_HASH,
    )
    harness.torrent_repo._by_hash[INFO_HASH] = canonical_id
    harness.client.payloads[INFO_HASH] = _ClientPayload(
        torrent=harness.torrent_repo.torrents[canonical_id],
        title="Canonical Movie 1080p",
    )

    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        linked = await harness.service.download_and_link(
            indexer_result=_indexer_result("Canonical Movie 720p HDTV"),
            media_type=MediaType.movie,
            media_id=movie.id,
            movie_repository=harness.movie_repo,
            quality_override=Quality.hd,
        )

    assert linked.id == canonical_id
    assert len(harness.movie_repo.movie_files) == 1
    assert INFO_HASH in harness.client.payloads


@pytest.mark.anyio
async def test_losing_repeat_grab_after_success_does_not_destroy_winner() -> None:
    harness = _build_harness()
    movie = make_movie(name="Race Movie")
    harness.movie_repo.add_movie(movie)

    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        winner_torrent = await harness.service.download_and_link(
            indexer_result=_indexer_result("Race Movie 1080p WEB-DL"),
            media_type=MediaType.movie,
            media_id=movie.id,
            movie_repository=harness.movie_repo,
        )

    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        with pytest.raises(ConflictError):
            await harness.service.download_and_link(
                indexer_result=_indexer_result("Race Movie 1080p WEB-DL REPACK"),
                media_type=MediaType.movie,
                media_id=movie.id,
                movie_repository=harness.movie_repo,
            )

    assert INFO_HASH in harness.client.payloads
    assert INFO_HASH not in harness.client.removed_hashes
    assert winner_torrent.id in harness.torrent_repo.torrents
    assert len(harness.movie_repo.movie_files) == 1


@pytest.mark.anyio
async def test_reused_show_zero_new_links_preserves_existing_state() -> None:
    harness = _build_harness()
    show = make_show(name="Zero Link Show")
    harness.show_repo.add_show(show)
    episode_one_id = show.seasons[0].episodes[0].id
    canonical_id = TorrentId(uuid.uuid4())
    harness.torrent_repo.torrents[canonical_id] = Torrent(
        id=canonical_id,
        status=TorrentStatus.downloading,
        title="Zero Link Show S01E01 1080p",
        quality=Quality.fullhd,
        hash=INFO_HASH,
    )
    harness.torrent_repo._by_hash[INFO_HASH] = canonical_id
    harness.client.payloads[INFO_HASH] = _ClientPayload(
        torrent=harness.torrent_repo.torrents[canonical_id],
        title="Zero Link Show S01E01 1080p",
    )
    existing = EpisodeFile(
        episode_id=episode_one_id,
        quality=Quality.fullhd,
        torrent_id=canonical_id,
        source_info_hash=INFO_HASH,
        variant="",
        import_status=ImportOutcome.imported,
    )
    harness.show_repo.episode_files[existing.id] = existing

    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        with pytest.raises(MediaSkippedError):
            await harness.service.download_and_link(
                # No SxxExx token — _link_show links zero rows while destination stays wanted.
                indexer_result=_indexer_result("Zero Link Show 1080p WEB-DL"),
                media_type=MediaType.show,
                media_id=show.id,
                show_repository=harness.show_repo,
            )

    assert INFO_HASH in harness.client.payloads
    assert INFO_HASH not in harness.client.removed_hashes
    assert canonical_id in harness.torrent_repo.torrents
    assert existing.id in harness.show_repo.episode_files


@pytest.mark.anyio
async def test_new_show_zero_links_removes_client_and_database_row() -> None:
    harness = _build_harness()
    show = make_show(name="Fresh Show")
    harness.show_repo.add_show(show)
    new_hash = "d" * 40
    magnet = f"magnet:?xt=urn:btih:{new_hash}"

    class NewHashClient(StatefulDownloadClient):
        def download_torrent(
            self, indexer_result: IndexerQueryResult
        ) -> TorrentClientAddResult:
            torrent = Torrent(
                status=TorrentStatus.downloading,
                title=indexer_result.title,
                quality=indexer_result.quality,
                hash=new_hash,
                usenet=False,
            )
            self.payloads[new_hash] = _ClientPayload(
                torrent=copy.deepcopy(torrent), title=torrent.title
            )
            return TorrentClientAddResult(torrent=torrent, created_in_client=True)

    harness.client = NewHashClient()
    harness.service.download_manager = harness.client  # type: ignore[assignment]

    result = IndexerQueryResult(
        title="Fresh Show 1080p WEB-DL",
        download_url=magnet,
        seeders=5,
        flags=[],
        size=500,
        usenet=False,
        age=1,
        indexer="fixture",
    )
    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        with pytest.raises(MediaSkippedError):
            await harness.service.download_and_link(
                indexer_result=result,
                media_type=MediaType.show,
                media_id=show.id,
                show_repository=harness.show_repo,
            )

    assert new_hash not in harness.client.payloads
    assert new_hash in harness.client.removed_hashes
    assert len(harness.torrent_repo.torrents) == 0


@pytest.mark.anyio
async def test_misreported_client_create_with_lost_db_insert_preserves_winner() -> None:
    harness = _build_harness()
    movie = make_movie(name="Misreport Movie")
    harness.movie_repo.add_movie(movie)

    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        winner_torrent = await harness.service.download_and_link(
            indexer_result=_indexer_result("Misreport Movie 1080p WEB-DL"),
            media_type=MediaType.movie,
            media_id=movie.id,
            movie_repository=harness.movie_repo,
        )

    class AlwaysCreatedClient(StatefulDownloadClient):
        def download_torrent(
            self, indexer_result: IndexerQueryResult
        ) -> TorrentClientAddResult:
            outcome = super().download_torrent(indexer_result)
            return TorrentClientAddResult(
                torrent=outcome.torrent, created_in_client=True
            )

    harness.client = AlwaysCreatedClient()
    harness.client.payloads[INFO_HASH] = _ClientPayload(
        torrent=harness.torrent_repo.torrents[winner_torrent.id],
        title=winner_torrent.title,
    )
    harness.service.download_manager = harness.client  # type: ignore[assignment]

    with (
        patch(
            "miramedia.database.release_session_before_external_io",
            new=AsyncMock(),
        ),
        patch("miramedia.torrents.service.get_event_bus") as bus_mock,
    ):
        bus_mock.return_value.publish = lambda *_a, **_k: None
        with pytest.raises(ConflictError):
            await harness.service.download_and_link(
                indexer_result=_indexer_result("Misreport Movie 1080p WEB-DL REPACK"),
                media_type=MediaType.movie,
                media_id=movie.id,
                movie_repository=harness.movie_repo,
            )

    assert INFO_HASH in harness.client.payloads
    assert INFO_HASH not in harness.client.removed_hashes
    assert winner_torrent.id in harness.torrent_repo.torrents
    assert len(harness.movie_repo.movie_files) == 1


@pytest.mark.anyio
async def test_pause_failure_after_add_removes_the_new_download() -> None:
    harness = _build_harness()
    movie = make_movie(name="Pause Failure Movie")
    harness.movie_repo.add_movie(movie)

    def failing_pause(_torrent: Torrent) -> None:
        msg = "client went away"
        raise RuntimeError(msg)

    harness.client.pause_torrent = failing_pause  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="client went away"):
        await _run_download_and_link(
            harness,
            media_type=MediaType.movie,
            media_id=movie.id,
            title="Pause Failure Movie 1080p WEB-DL",
        )

    assert harness.client.payloads == {}
    assert harness.torrent_repo.torrents == {}
    assert harness.movie_repo.movie_files == {}


def _orphaned_torrent(harness: Harness) -> Torrent:
    torrent = Torrent(
        status=TorrentStatus.downloading,
        title="Orphan 1080p",
        quality=Quality.fullhd,
        hash=INFO_HASH,
    )
    harness.torrent_repo.torrents[torrent.id] = torrent
    harness.torrent_repo._by_hash[INFO_HASH] = torrent.id
    harness.client.payloads[INFO_HASH] = _ClientPayload(
        torrent=torrent, title=torrent.title
    )
    return torrent


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "row_kept"),
    [
        (OSError("client offline"), True),
        (DownloadClientNotConfiguredError("no client"), False),
        (None, False),
    ],
)
async def test_orphan_cleanup_keeps_the_row_while_the_client_job_remains(
    error: Exception | None, row_kept: bool
) -> None:
    harness = _build_harness()
    torrent = _orphaned_torrent(harness)
    if error is not None:

        def failing_remove(_torrent: Torrent, _delete_data: bool = False) -> None:
            raise error

        harness.client.remove_torrent = failing_remove  # type: ignore[method-assign]

    with patch("miramedia.torrents.service.get_event_bus"):
        await harness.service.cleanup_torrent_if_orphaned(torrent.id)

    assert (torrent.id in harness.torrent_repo.torrents) is row_kept
