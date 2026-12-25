"""Behavioral tests for ``fulfill_approved_requests_task``."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

import miramedia.scheduler as scheduler
from miramedia.file_status import ImportOutcome
from miramedia.requests.schemas import MediaRequest, MediaType, RequestStatus
from miramedia.shows.schemas import EpisodeFile
from miramedia.torrents.schemas import Quality
from tests.fakes.config import fake_scheduler_config
from tests.fakes.repositories import make_movie, make_show
from tests.fakes.scheduler import (
    FakeMovieService,
    FakeShowService,
    TrackingRequestService,
    bg_movie_service_factory,
    bg_request_service_factory,
    bg_show_service_factory,
    make_request,
    native_provider,
)

pytestmark = pytest.mark.usefixtures("free_request_locks")


def _run(coro) -> None:
    asyncio.run(coro)


def _patch_fulfill_common(monkeypatch, *, requests_enabled: bool = True) -> None:
    cfg = fake_scheduler_config(requests_enabled=requests_enabled)
    monkeypatch.setattr(
        "miramedia.scheduler_tasks.media.MiraMediaConfig",
        lambda: cfg,
    )
    monkeypatch.setattr(
        "miramedia.scheduler_tasks.media.build_seerr_client",
        lambda: None,
    )
    monkeypatch.setattr(
        "miramedia.scheduler_tasks.media.resolve_metadata_provider",
        lambda _name: native_provider(),
    )


def test_requests_disabled_returns_without_opening_services(monkeypatch) -> None:
    opened = False

    async def _fail_bg_request_service():
        nonlocal opened
        opened = True
        msg = "bg_request_service should not be called"
        raise AssertionError(msg)

    _patch_fulfill_common(monkeypatch, requests_enabled=False)
    monkeypatch.setattr(
        "miramedia.background_services.bg_request_service", _fail_bg_request_service
    )

    _run(scheduler.fulfill_approved_requests_task())

    assert opened is False


def test_no_approved_requests_skips_downloads(monkeypatch) -> None:
    request_service = TrackingRequestService(approved=[])
    movie_service = FakeMovieService(make_movie())
    auto_download = AsyncMock()

    _patch_fulfill_common(monkeypatch)
    monkeypatch.setattr(
        "miramedia.background_services.bg_request_service",
        bg_request_service_factory(request_service),
    )
    monkeypatch.setattr(
        "miramedia.background_services.bg_movie_service",
        bg_movie_service_factory(movie_service),
    )
    monkeypatch.setattr(
        "miramedia.movies.service._try_auto_download_movie_id_impl",
        auto_download,
    )

    _run(scheduler.fulfill_approved_requests_task())

    assert movie_service.add_movie_calls == []
    auto_download.assert_not_called()


def test_fresh_approved_movie_with_a_file_marks_downloaded(monkeypatch) -> None:
    request = make_request(
        media_type=MediaType.movie,
        status=RequestStatus.approved,
        external_id="tt1234567",
    )
    movie = make_movie()
    request_service = TrackingRequestService(approved=[request])
    movie_service = FakeMovieService(movie, downloaded=True)
    auto_download = AsyncMock()

    _patch_fulfill_common(monkeypatch)
    monkeypatch.setattr(
        "miramedia.background_services.bg_request_service",
        bg_request_service_factory(request_service),
    )
    monkeypatch.setattr(
        "miramedia.background_services.bg_movie_service",
        bg_movie_service_factory(movie_service),
    )
    monkeypatch.setattr(
        "miramedia.movies.service._try_auto_download_movie_id_impl",
        auto_download,
    )

    _run(scheduler.fulfill_approved_requests_task())

    auto_download.assert_awaited_once_with(movie.id)
    # The file is on disk, so nothing downloads.
    assert request_service.mark_downloading_ids == []
    assert request_service.mark_downloaded_ids == [request.id]
    assert movie_service.add_movie_calls == [("tt1234567", native_provider())]


def test_downloading_movie_skips_redispatch_but_still_marks_downloaded(
    monkeypatch,
) -> None:
    request = make_request(
        media_type=MediaType.movie,
        status=RequestStatus.downloading,
        external_id="tt7654321",
    )
    movie = make_movie()
    request_service = TrackingRequestService(approved=[request])
    movie_service = FakeMovieService(movie, downloaded=True)
    auto_download = AsyncMock()

    _patch_fulfill_common(monkeypatch)
    monkeypatch.setattr(
        "miramedia.background_services.bg_request_service",
        bg_request_service_factory(request_service),
    )
    monkeypatch.setattr(
        "miramedia.background_services.bg_movie_service",
        bg_movie_service_factory(movie_service),
    )
    monkeypatch.setattr(
        "miramedia.movies.service._try_auto_download_movie_id_impl",
        auto_download,
    )

    _run(scheduler.fulfill_approved_requests_task())

    auto_download.assert_not_called()
    assert request_service.mark_downloading_ids == []
    assert request_service.mark_downloaded_ids == [request.id]


def test_native_non_tt_without_imdb_skips_request(monkeypatch) -> None:
    request = make_request(
        media_type=MediaType.movie,
        status=RequestStatus.approved,
        external_id="tvdb-123",
        imdb_id=None,
        metadata_provider="native",
    )
    request_service = TrackingRequestService(approved=[request])
    request_service.heal_result = request.model_copy(update={"imdb_id": None})
    movie_service = FakeMovieService(make_movie())
    auto_download = AsyncMock()

    _patch_fulfill_common(monkeypatch)
    monkeypatch.setattr(
        "miramedia.background_services.bg_request_service",
        bg_request_service_factory(request_service),
    )
    monkeypatch.setattr(
        "miramedia.background_services.bg_movie_service",
        bg_movie_service_factory(movie_service),
    )
    monkeypatch.setattr(
        "miramedia.movies.service._try_auto_download_movie_id_impl",
        auto_download,
    )

    _run(scheduler.fulfill_approved_requests_task())

    assert request_service.heal_calls == 1
    assert movie_service.add_movie_calls == []
    auto_download.assert_not_called()
    assert request_service.mark_downloading_ids == []
    assert request_service.mark_downloaded_ids == []


def test_add_movie_exception_isolated_second_request_still_processed(
    monkeypatch,
) -> None:
    first = make_request(title="First", external_id="tt1111111")
    second = make_request(title="Second", external_id="tt2222222")
    movie = make_movie()
    request_service = TrackingRequestService(approved=[first, second])
    movie_service = FakeMovieService(
        movie,
        downloaded=True,
        add_raises=RuntimeError("add failed"),
    )
    auto_download = AsyncMock()
    call_count = 0

    async def _add_then_succeed(*, external_id, metadata_provider):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            err = "add failed"
            raise RuntimeError(err)
        movie_service.add_movie_calls.append((external_id, metadata_provider))
        return movie

    movie_service.add_movie = _add_then_succeed  # type: ignore[method-assign]

    _patch_fulfill_common(monkeypatch)
    monkeypatch.setattr(
        "miramedia.background_services.bg_request_service",
        bg_request_service_factory(request_service),
    )
    monkeypatch.setattr(
        "miramedia.background_services.bg_movie_service",
        bg_movie_service_factory(movie_service),
    )
    monkeypatch.setattr(
        "miramedia.movies.service._try_auto_download_movie_id_impl",
        auto_download,
    )

    _run(scheduler.fulfill_approved_requests_task())

    assert call_count == 2
    assert auto_download.await_count == 1
    assert request_service.mark_downloaded_ids == [second.id]


def test_show_with_downloaded_episode_marks_downloaded(monkeypatch) -> None:
    show = make_show()
    episode_id = show.seasons[0].episodes[0].id
    request = make_request(
        media_type=MediaType.show,
        status=RequestStatus.approved,
        external_id="tt9999999",
    )
    request_service = TrackingRequestService(approved=[request])
    show_service = FakeShowService(show, downloaded_episodes={episode_id})
    auto_download = AsyncMock()

    _patch_fulfill_common(monkeypatch)
    monkeypatch.setattr(
        "miramedia.background_services.bg_request_service",
        bg_request_service_factory(request_service),
    )
    monkeypatch.setattr(
        "miramedia.background_services.bg_show_service",
        bg_show_service_factory(show_service),
    )
    monkeypatch.setattr(
        "miramedia.shows.service._try_auto_download_show_id_impl",
        auto_download,
    )

    _run(scheduler.fulfill_approved_requests_task())

    auto_download.assert_awaited_once_with(show.id, season_numbers=[])
    # The file is on disk, so nothing downloads.
    assert request_service.mark_downloading_ids == []
    assert request_service.mark_downloaded_ids == [request.id]


class _Library:
    """One title whose search result, download, and request outlive a task run."""

    def __init__(self, monkeypatch: Any, request: MediaRequest) -> None:
        self.request = request
        self.searches = 0
        self.release_available = False
        self.is_movie = request.media_type == MediaType.movie
        self.movie_files: list[SimpleNamespace] = []
        self.show = make_show()
        other = self.show.seasons[0].model_copy(deep=True)
        other.number = type(other.number)(2)
        other.episodes[0].id = uuid.uuid4()
        self.show.seasons.append(other)

        movie_service = FakeMovieService(make_movie())
        self.movie_service = movie_service
        movie_service.movie_repository = SimpleNamespace(
            get_movie_files_by_movie_id=self._movie_files,
            movie_exists_by_imdb_id=movie_service._find,
            get_movie_by_id=movie_service._find,
        )
        show_service = FakeShowService(self.show)
        self.show_service = show_service
        show_service.show_repository = SimpleNamespace(
            get_show_by_id=self._get_show, show_exists_by_imdb_id=show_service._find
        )

        @asynccontextmanager
        async def _bg_request_service():
            # The task takes the service and the repository from this pair.
            yield self, self

        _patch_fulfill_common(monkeypatch)
        for target, replacement in (
            ("background_services.bg_request_service", _bg_request_service),
            (
                "background_services.bg_movie_service",
                bg_movie_service_factory(movie_service),
            ),
            (
                "background_services.bg_show_service",
                bg_show_service_factory(show_service),
            ),
            ("movies.service._try_auto_download_movie_id_impl", self._search),
            ("shows.service._try_auto_download_show_id_impl", self._search),
        ):
            monkeypatch.setattr(f"miramedia.{target}", replacement)

    async def _movie_files(self, movie_id: Any) -> list[SimpleNamespace]:  # noqa: ARG002
        return self.movie_files

    async def _get_show(self, show_id: Any) -> Any:  # noqa: ARG002
        return self.show.model_copy(deep=True)

    async def _search(self, _media_id: Any, **_kwargs: Any) -> None:
        self.searches += 1
        if self.release_available:
            self.start_download()

    def start_download(self, *, season_index: int = 0) -> None:
        if self.is_movie:
            self.movie_files.append(
                SimpleNamespace(
                    torrent_id=uuid.uuid4(), import_status=ImportOutcome.pending
                )
            )
            return
        episode = self.show.seasons[season_index].episodes[0]
        episode.episode_files.append(
            EpisodeFile(
                episode_id=episode.id,
                quality=Quality.fullhd,
                torrent_id=uuid.uuid4(),  # type: ignore[arg-type]
            )
        )

    def remove_download(self) -> None:
        self.movie_files.clear()
        for season in self.show.seasons:
            season.episodes[0].episode_files.clear()

    async def get_approved_not_downloaded(self) -> list[MediaRequest]:
        return [self.request]

    async def update_request(self, _request_id: Any, **changes: Any) -> None:
        self.request = self.request.model_copy(update=changes)

    async def mark_downloading(self, request_id: Any) -> None:
        await self.update_request(request_id, status=RequestStatus.downloading)

    async def mark_downloaded(self, request_id: Any) -> None:
        await self.update_request(request_id, status=RequestStatus.downloaded)

    async def reject_request(self, request_id: Any, _decided_by_id: Any) -> None:
        await self.update_request(request_id, status=RequestStatus.rejected)

    def run(self) -> tuple[int, RequestStatus]:
        _run(scheduler.fulfill_approved_requests_task())
        return self.searches, self.request.status


_BOTH_MEDIA_TYPES = pytest.mark.parametrize(
    "media_type", [MediaType.movie, MediaType.show]
)


@_BOTH_MEDIA_TYPES
def test_request_is_searched_until_a_download_starts(
    monkeypatch, media_type: MediaType
) -> None:
    library = _Library(monkeypatch, make_request(media_type=media_type))

    assert library.run() == (1, RequestStatus.approved)
    assert library.run() == (2, RequestStatus.approved)
    library.release_available = True
    assert library.run() == (3, RequestStatus.downloading)
    # The download is in progress, so no run searches again.
    assert library.run() == (3, RequestStatus.downloading)
    assert library.run() == (3, RequestStatus.downloading)


@_BOTH_MEDIA_TYPES
def test_downloading_request_without_a_download_is_searched_again(
    monkeypatch, media_type: MediaType
) -> None:
    library = _Library(
        monkeypatch,
        make_request(media_type=media_type, status=RequestStatus.downloading),
    )
    library.start_download()

    assert library.run() == (0, RequestStatus.downloading)
    library.remove_download()
    assert library.run() == (1, RequestStatus.approved)
    library.release_available = True
    assert library.run() == (2, RequestStatus.downloading)


def test_download_of_another_season_does_not_count_for_a_season_request(
    monkeypatch,
) -> None:
    library = _Library(
        monkeypatch, make_request(media_type=MediaType.show, season_numbers=[1])
    )
    library.start_download(season_index=1)

    assert library.run() == (1, RequestStatus.approved)


@_BOTH_MEDIA_TYPES
def test_request_links_to_its_title(monkeypatch, media_type: MediaType) -> None:
    library = _Library(monkeypatch, make_request(media_type=media_type))

    library.run()

    movie_id = library.movie_service.movie.id if library.is_movie else None
    assert library.request.movie_id == movie_id
    assert library.request.show_id == (None if library.is_movie else library.show.id)


@_BOTH_MEDIA_TYPES
def test_deleted_title_closes_its_request(monkeypatch, media_type: MediaType) -> None:
    library = _Library(
        monkeypatch,
        make_request(media_type=media_type, status=RequestStatus.downloading),
    )

    async def _absent(_external_id: Any = None, **_kwargs: Any) -> None:
        return None

    library.movie_service.movie_repository.movie_exists_by_imdb_id = _absent
    library.show_service.show_repository.show_exists_by_imdb_id = _absent

    assert library.run() == (0, RequestStatus.rejected)
    assert library.movie_service.add_movie_calls == []
    assert library.show_service.add_show_calls == []


@pytest.mark.parametrize(
    ("wanted", "own_choice", "expected"),
    [
        (Quality.uhd, None, [["4K"]]),
        (Quality.uhd, ["1080p"], []),
        (Quality.sd, None, []),
        (None, None, []),
    ],
    ids=["set", "title-has-a-choice", "no-such-option", "no-wish"],
)
def test_wanted_quality_becomes_the_preference_of_the_title(
    monkeypatch, wanted, own_choice, expected
) -> None:
    request = make_request().model_copy(update={"wanted_quality": wanted})
    library = _Library(monkeypatch, request)
    library.movie_service.movie.preferred_quality = own_choice

    library.run()

    assert library.movie_service.quality_calls == expected


def test_request_that_arrives_during_a_run_is_not_missed(monkeypatch) -> None:
    first = make_request(title="First", external_id="tt1111111")
    second = make_request(title="Second", external_id="tt2222222")
    request_service = TrackingRequestService(approved=[first])
    movie_service = FakeMovieService(make_movie(), downloaded=True)

    async def _search(_movie_id: Any) -> None:
        if second not in request_service.approved:
            request_service.approved.append(second)

    _patch_fulfill_common(monkeypatch)
    for target, replacement in (
        (
            "background_services.bg_request_service",
            bg_request_service_factory(request_service),
        ),
        (
            "background_services.bg_movie_service",
            bg_movie_service_factory(movie_service),
        ),
        ("movies.service._try_auto_download_movie_id_impl", _search),
    ):
        monkeypatch.setattr(f"miramedia.{target}", replacement)

    _run(scheduler.fulfill_approved_requests_task())

    assert request_service.mark_downloaded_ids == [first.id, second.id]
