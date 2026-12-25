"""DB-free tests: the automatic download upgrades single episodes."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from miramedia.config import MiraMediaConfig
from miramedia.file_status import ImportOutcome
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.shows.schemas import EpisodeFile
from miramedia.torrents.schemas import Quality
from tests.fakes import build_show_service, run_async
from tests.fakes.repositories import FakeShowRepository, make_show


def _release(title: str) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url="magnet:?xt=urn:btih:" + "a" * 40,
        seeders=10,
        flags=[],
        size=1,
        usenet=False,
        age=1,
        indexer="x",
    )


RELEASES = [
    _release("Test.Show.S01.1080p"),
    _release("Test.Show.S01E02.1080p"),
    _release("Test.Show.S01E01.720p"),
    _release("Test.Show.S01E01.1080p"),
]


def _run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool = True,
    quality: Quality = Quality.hd,
    season_number: int = 1,
    **show_values: object,
) -> tuple[AsyncMock, AsyncMock, FakeShowRepository]:
    from miramedia.shows.service import _try_auto_download_show_id_impl

    misc = MiraMediaConfig().misc
    monkeypatch.setattr(misc, "episode_quality_upgrades", enabled)
    monkeypatch.setattr(misc, "upgrade_until_quality", "1080p (Full HD)")
    show = make_show(
        air_date=datetime.now(UTC).date() - timedelta(days=2),
        season_number=season_number,
    ).model_copy(update=show_values)
    episode = show.seasons[0].episodes[0]
    episode.episode_files = [
        EpisodeFile(
            episode_id=episode.id,
            quality=quality,
            torrent_id=None,
            import_status=ImportOutcome.imported,
        )
    ]
    repository = FakeShowRepository()
    repository.add_show(show)
    service, _, _ = build_show_service(show_repo=repository)

    @asynccontextmanager
    async def fake_bg():
        yield service

    search = AsyncMock(return_value=list(RELEASES))
    download = AsyncMock(return_value=RELEASES[-1])
    with (
        patch("miramedia.background_services.bg_show_service", fake_bg),
        patch.object(service, "get_all_available_torrents_for_a_season", search),
        patch.object(service, "_episode_downloaded_from_cache", return_value=True),
        patch.object(service, "_scan_season_video_files", return_value={"x"}),
        patch.object(
            service.torrent_service,
            "filter_deny_listed",
            AsyncMock(side_effect=lambda results: results),
        ),
        patch.object(service, "_auto_download_first_valid", download),
    ):
        run_async(_try_auto_download_show_id_impl(show.id))
    return search, download, repository


def test_only_a_better_release_of_the_one_episode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search, download, repository = _run(monkeypatch)
    search.assert_awaited_once()
    assert download.await_args is not None
    titles = [r.title for r in download.await_args.kwargs["results"]]
    assert titles == ["Test.Show.S01E01.1080p"]
    (show,) = repository.shows.values()
    assert show.quality_upgrade_checked_at is not None


@pytest.mark.parametrize(
    "case",
    [
        {"enabled": False},
        {"quality_upgrades": False},
        {"quality": Quality.fullhd},
        {"quality": Quality.unknown},
        {"season_number": 0},
        {"quality_upgrade_checked_at": datetime.now(UTC) - timedelta(hours=1)},
    ],
    ids=["off", "off_for_show", "at_cutoff", "unknown", "special", "checked"],
)
def test_no_search_without_a_reason(monkeypatch: pytest.MonkeyPatch, case) -> None:
    search, download, _ = _run(monkeypatch, **case)
    search.assert_not_awaited()
    download.assert_not_awaited()
