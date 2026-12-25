"""Season-scoped show request fulfillment and auto-download behavior."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

import miramedia.scheduler as scheduler
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.requests.schemas import MediaType, RequestStatus
from miramedia.shows.schemas import (
    Episode,
    EpisodeId,
    EpisodeNumber,
    Season,
    SeasonId,
    SeasonNumber,
    Show,
    ShowId,
)
from tests.fakes import build_show_service, run_async
from tests.fakes.config import fake_scheduler_config
from tests.fakes.repositories import make_show
from tests.fakes.scheduler import (
    FakeShowService,
    TrackingRequestService,
    bg_request_service_factory,
    bg_show_service_factory,
    make_request,
    native_provider,
)

pytestmark = pytest.mark.usefixtures("free_request_locks")


def _run(coro) -> None:
    asyncio.run(coro)


def _patch_fulfill_common(monkeypatch) -> None:
    cfg = fake_scheduler_config(requests_enabled=True)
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


def _two_season_show(*, air_date=None) -> tuple[Show, Episode, Episode]:
    if air_date is None:
        air_date = datetime.now(UTC).astimezone().date() - timedelta(days=1)
    show_id = ShowId(uuid.uuid4())
    ep1 = Episode(
        id=EpisodeId(uuid.uuid4()),
        number=EpisodeNumber(1),
        title="S1E1",
        air_date=air_date,
    )
    ep2 = Episode(
        id=EpisodeId(uuid.uuid4()),
        number=EpisodeNumber(1),
        title="S2E1",
        air_date=air_date,
    )
    season1 = Season(
        id=SeasonId(uuid.uuid4()),
        show_id=show_id,
        number=SeasonNumber(1),
        episodes=[ep1],
    )
    season2 = Season(
        id=SeasonId(uuid.uuid4()),
        show_id=show_id,
        number=SeasonNumber(2),
        episodes=[ep2],
    )
    show = Show(
        id=show_id,
        name="Two Season Show",
        overview="",
        year=2020,
        external_id="ext-two",
        metadata_provider="native",
        seasons=[season1, season2],
    )
    return show, ep1, ep2


def _indexer_result(title: str = "Test.Release.1080p") -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url=f"magnet:?xt=urn:btih:{title}",
        seeders=10,
        flags=[],
        size=2_000_000_000,
        usenet=False,
        age=1,
        indexer="x",
    )


def test_season_request_stays_approved_when_only_another_season_has_a_file(
    monkeypatch,
) -> None:
    show, ep1, _ep2 = _two_season_show()
    request = make_request(
        media_type=MediaType.show,
        status=RequestStatus.approved,
        external_id="tt8888888",
        season_numbers=[2],
    )
    request_service = TrackingRequestService(approved=[request])
    show_service = FakeShowService(show, downloaded_episodes={ep1.id})
    show_service.show_repository = SimpleNamespace(  # type: ignore[attr-defined]
        get_show_by_id=AsyncMock(return_value=show)
    )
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

    auto_download.assert_awaited_once_with(show.id, season_numbers=[2])
    assert request_service.mark_downloading_ids == []
    assert request_service.mark_downloaded_ids == []


def test_season_request_marks_downloaded_when_scoped_episode_present(
    monkeypatch,
) -> None:
    show, _ep1, ep2 = _two_season_show()
    request = make_request(
        media_type=MediaType.show,
        status=RequestStatus.approved,
        external_id="tt7777777",
        season_numbers=[2],
    )
    request_service = TrackingRequestService(approved=[request])
    show_service = FakeShowService(show, downloaded_episodes={ep2.id})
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

    assert request_service.mark_downloaded_ids == [request.id]


def test_whole_show_request_still_completes_from_any_season(monkeypatch) -> None:
    show, ep1, _ep2 = _two_season_show()
    request = make_request(
        media_type=MediaType.show,
        status=RequestStatus.approved,
        external_id="tt6666666",
        season_numbers=[],
    )
    request_service = TrackingRequestService(approved=[request])
    show_service = FakeShowService(show, downloaded_episodes={ep1.id})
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
    assert request_service.mark_downloaded_ids == [request.id]


def test_unknown_season_number_stays_incomplete(monkeypatch) -> None:
    show, ep1, _ = _two_season_show()
    request = make_request(
        media_type=MediaType.show,
        status=RequestStatus.approved,
        external_id="tt5555555",
        season_numbers=[99],
    )
    request_service = TrackingRequestService(approved=[request])
    show_service = FakeShowService(show, downloaded_episodes={ep1.id})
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

    assert request_service.mark_downloaded_ids == []


def test_auto_download_season_scope_only_queries_that_season() -> None:
    yesterday = datetime.now(UTC).astimezone().date() - timedelta(days=1)
    show, _, _ep2 = _two_season_show(air_date=yesterday)
    from tests.fakes.repositories import FakeShowRepository

    show_repo = FakeShowRepository()
    show_repo.add_show(show)
    svc, _, _ = build_show_service(show_repo=show_repo)
    episode_calls: list[tuple[int, int]] = []

    async def track_episode(*, season_number, episode_number, show_id):  # noqa: ARG001
        episode_calls.append((season_number, episode_number))
        return [_indexer_result()]

    @asynccontextmanager
    async def fake_bg():
        yield svc

    with (
        patch("miramedia.background_services.bg_show_service", fake_bg),
        patch.object(svc, "get_all_available_torrents_for_an_episode", track_episode),
        patch.object(
            svc,
            "get_all_available_torrents_for_a_season",
            AsyncMock(return_value=[]),
        ),
        patch.object(svc, "_episode_downloaded_from_cache", return_value=False),
        patch.object(
            svc.torrent_service,
            "bulk_check_torrents_imported",
            AsyncMock(return_value={}),
        ),
        patch.object(
            svc.torrent_service,
            "filter_deny_listed",
            AsyncMock(side_effect=lambda results: results),
        ),
        patch.object(svc, "_scan_season_video_files", return_value=[]),
        patch.object(
            svc, "_auto_download_first_valid", AsyncMock(return_value=_indexer_result())
        ),
    ):
        from miramedia.shows.service import _try_auto_download_show_id_impl

        run_async(_try_auto_download_show_id_impl(show.id, season_numbers=[2]))

    assert episode_calls == [(2, 1)]
    assert len(show_repo.shows[show.id].seasons) == 2


def test_auto_download_whole_show_still_searches_all_seasons() -> None:
    yesterday = datetime.now(UTC).astimezone().date() - timedelta(days=1)
    show = make_show(air_date=yesterday, season_number=1)
    show_id = show.id
    season2 = Season(
        id=SeasonId(uuid.uuid4()),
        show_id=show_id,
        number=SeasonNumber(2),
        episodes=[
            Episode(
                id=EpisodeId(uuid.uuid4()),
                number=EpisodeNumber(1),
                title="S2E1",
                air_date=yesterday,
            )
        ],
    )
    show = show.model_copy(update={"seasons": [*show.seasons, season2]})
    from tests.fakes.repositories import FakeShowRepository

    show_repo = FakeShowRepository()
    show_repo.add_show(show)
    svc, _, _ = build_show_service(show_repo=show_repo)
    episode_calls: list[int] = []

    async def track_episode(*, season_number, episode_number, show_id):
        _ = episode_number, show_id
        episode_calls.append(season_number)
        return [_indexer_result()]

    @asynccontextmanager
    async def fake_bg():
        yield svc

    with (
        patch("miramedia.background_services.bg_show_service", fake_bg),
        patch.object(svc, "get_all_available_torrents_for_an_episode", track_episode),
        patch.object(
            svc,
            "get_all_available_torrents_for_a_season",
            AsyncMock(return_value=[]),
        ),
        patch.object(svc, "_episode_downloaded_from_cache", return_value=False),
        patch.object(
            svc.torrent_service,
            "bulk_check_torrents_imported",
            AsyncMock(return_value={}),
        ),
        patch.object(
            svc.torrent_service,
            "filter_deny_listed",
            AsyncMock(side_effect=lambda results: results),
        ),
        patch.object(svc, "_scan_season_video_files", return_value=[]),
        patch.object(
            svc, "_auto_download_first_valid", AsyncMock(return_value=_indexer_result())
        ),
    ):
        from miramedia.shows.service import _try_auto_download_show_id_impl

        run_async(_try_auto_download_show_id_impl(show.id))

    assert sorted(episode_calls) == [1, 2]
