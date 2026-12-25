"""Regression: observe feed task registered; auto-download sweeps remain."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

import miramedia.scheduler  # noqa: F401 -- registers the tasks
from miramedia.task_runtime import TASKS


def test_observe_release_feeds_task_registered():
    tasks = {name for name, spec in TASKS.items() if spec.lane == "background"}
    assert "miramedia.scheduler:observe_release_feeds_task" in tasks


def test_auto_download_tasks_still_registered():
    tasks = {name for name, spec in TASKS.items() if spec.lane == "background"}
    assert "miramedia.scheduler:auto_download_missing_movies_task" in tasks
    assert "miramedia.scheduler:auto_download_missing_episodes_task" in tasks


def test_observe_feeds_disabled_by_default():
    from miramedia.config import MiraMediaConfig

    assert MiraMediaConfig().misc.release_feeds_enabled is False


@pytest.mark.parametrize("start_downloads", [False, True])
def test_a_match_starts_a_search_only_when_the_operator_wants_it(
    monkeypatch: pytest.MonkeyPatch, start_downloads: bool
):
    from miramedia.feeds.service import FeedMatch, FeedObserveService
    from miramedia.scheduler_tasks import feeds

    movie = FeedMatch("movie", uuid4())
    show = FeedMatch("show", uuid4(), frozenset({3}))
    monkeypatch.setattr(
        feeds,
        "MiraMediaConfig",
        lambda: SimpleNamespace(
            misc=SimpleNamespace(
                release_feeds_enabled=True,
                release_feeds_start_downloads=start_downloads,
            )
        ),
    )
    monkeypatch.setattr(
        FeedObserveService, "poll_due_sources", AsyncMock(return_value=[movie, show])
    )

    @asynccontextmanager
    async def _session():
        yield MagicMock(rollback=AsyncMock())

    monkeypatch.setattr("miramedia.database.SessionLocalBackground", _session)
    service = MagicMock()
    service.movie_repository.set_auto_download_backoff = AsyncMock()
    service.show_repository.set_auto_download_backoff = AsyncMock()

    @asynccontextmanager
    async def _service():
        yield service

    monkeypatch.setattr("miramedia.background_services.bg_movie_service", _service)
    monkeypatch.setattr("miramedia.background_services.bg_show_service", _service)
    # The first search fails. The second title must still get its search.
    search_movie = AsyncMock(side_effect=RuntimeError("search failed"))
    search_show = AsyncMock()
    monkeypatch.setattr(
        "miramedia.movies.service._try_auto_download_movie_id_impl", search_movie
    )
    monkeypatch.setattr(
        "miramedia.shows.service._try_auto_download_show_id_impl", search_show
    )

    asyncio.run(feeds.observe_release_feeds())

    if not start_downloads:
        search_movie.assert_not_awaited()
        search_show.assert_not_awaited()
        return
    search_movie.assert_awaited_once_with(movie.media_id)
    search_show.assert_awaited_once_with(show.media_id, season_numbers=frozenset({3}))
    service.movie_repository.set_auto_download_backoff.assert_awaited_once_with(
        movie.media_id, None
    )
