"""Air dates must survive show and season persistence."""

from __future__ import annotations

import uuid
from datetime import date
from datetime import time as dt_time
from unittest.mock import AsyncMock, MagicMock

import pytest

from miramedia.shows.repository import ShowRepository
from miramedia.shows.schemas import (
    Episode,
    EpisodeId,
    EpisodeNumber,
    Season,
    SeasonNumber,
)
from tests.fakes import run_async
from tests.fakes.repositories import make_show


class _StopCommitError(Exception):
    pass


def _empty_result() -> MagicMock:
    result = MagicMock()
    result.unique.return_value.scalar_one_or_none.return_value = None
    result.scalar_one_or_none.return_value = None
    return result


def _existing_numbers_result(numbers: list[int]) -> MagicMock:
    result = MagicMock()
    result.scalars.return_value = [EpisodeNumber(n) for n in numbers]
    return result


def test_save_show_keeps_episode_air_date() -> None:
    expected = date(2026, 1, 15)
    show = make_show(air_date=expected)
    db = MagicMock()
    db.execute = AsyncMock(return_value=_empty_result())
    db.commit = AsyncMock(side_effect=_StopCommitError)
    repository = ShowRepository(db)

    with pytest.raises(_StopCommitError):
        run_async(repository.save_show(show))

    saved_show = db.add.call_args.args[0]
    assert saved_show.seasons[0].episodes[0].air_date == expected


def test_add_season_keeps_episode_air_date() -> None:
    expected = date(2027, 1, 1)
    show = make_show()
    season = Season(
        number=SeasonNumber(2),
        episodes=[
            Episode(
                number=EpisodeNumber(1),
                title="Season premiere",
                air_date=expected,
            )
        ],
    )
    db = MagicMock()
    db.get = AsyncMock(return_value=object())
    db.execute = AsyncMock(return_value=_empty_result())
    db.commit = AsyncMock(side_effect=_StopCommitError)
    repository = ShowRepository(db)

    with pytest.raises(_StopCommitError):
        run_async(repository.add_season_to_show(show.id, season))

    saved_season = db.add.call_args.args[0]
    assert saved_season.episodes[0].air_date == expected


def test_add_season_keeps_episode_overview_and_air_time() -> None:
    show = make_show()
    season = Season(
        number=SeasonNumber(2),
        episodes=[
            Episode(
                number=EpisodeNumber(1),
                title="Season premiere",
                overview="The story continues.",
                air_date=date(2027, 1, 1),
                air_time=dt_time(20, 0),
            )
        ],
    )
    db = MagicMock()
    db.get = AsyncMock(return_value=object())
    db.execute = AsyncMock(return_value=_empty_result())
    db.commit = AsyncMock(side_effect=_StopCommitError)
    repository = ShowRepository(db)

    with pytest.raises(_StopCommitError):
        run_async(repository.add_season_to_show(show.id, season, skipped=True))

    saved_season = db.add.call_args.args[0]
    episode = saved_season.episodes[0]
    assert episode.overview == "The story continues."
    assert episode.air_time == dt_time(20, 0)
    assert episode.skipped is True


def test_add_season_allows_null_overview_and_air_time() -> None:
    show = make_show()
    season = Season(
        number=SeasonNumber(2),
        episodes=[
            Episode(
                number=EpisodeNumber(1),
                title="TBA",
                overview=None,
                air_date=None,
                air_time=None,
            )
        ],
    )
    db = MagicMock()
    db.get = AsyncMock(return_value=object())
    db.execute = AsyncMock(return_value=_empty_result())
    db.commit = AsyncMock(side_effect=_StopCommitError)
    repository = ShowRepository(db)

    with pytest.raises(_StopCommitError):
        run_async(repository.add_season_to_show(show.id, season))

    episode = db.add.call_args.args[0].episodes[0]
    assert episode.overview is None
    assert episode.air_time is None


def test_add_episode_to_season_keeps_overview_and_air_time() -> None:
    show = make_show()
    season_id = show.seasons[0].id
    episode = Episode(
        id=EpisodeId(uuid.uuid4()),
        number=EpisodeNumber(2),
        title="Second episode",
        overview="Middle of the arc.",
        air_date=date(2026, 2, 1),
        air_time=dt_time(21, 0),
    )
    db = MagicMock()
    db.get = AsyncMock(return_value=object())
    db.execute = AsyncMock(return_value=_empty_result())
    db.commit = AsyncMock(side_effect=_StopCommitError)
    repository = ShowRepository(db)

    with pytest.raises(_StopCommitError):
        run_async(repository.add_episode_to_season(season_id, episode, skipped=True))

    saved_episode = db.add.call_args.args[0]
    assert saved_episode.overview == "Middle of the arc."
    assert saved_episode.air_time == dt_time(21, 0)
    assert saved_episode.skipped is True


def test_add_episode_to_season_returns_existing_without_insert() -> None:
    show = make_show()
    season_id = show.seasons[0].id
    existing = Episode(
        id=EpisodeId(uuid.uuid4()),
        number=EpisodeNumber(1),
        title="Original",
        overview="Original",
        air_time=dt_time(19, 0),
    )
    result = _empty_result()
    result.scalar_one_or_none.return_value = existing
    db = MagicMock()
    db.get = AsyncMock(return_value=object())
    db.execute = AsyncMock(return_value=result)
    db.commit = AsyncMock(side_effect=_StopCommitError)
    repository = ShowRepository(db)

    new_data = Episode(
        id=EpisodeId(uuid.uuid4()),
        number=EpisodeNumber(1),
        title="Duplicate",
        overview="Should not replace row",
        air_time=dt_time(22, 0),
    )
    returned = run_async(repository.add_episode_to_season(season_id, new_data))

    db.add.assert_not_called()
    assert returned.id == existing.id
    assert returned.overview == "Original"


def test_add_episodes_to_season_keeps_overview_and_air_time() -> None:
    show = make_show()
    season_id = show.seasons[0].id
    new_episodes = [
        Episode(
            id=EpisodeId(uuid.uuid4()),
            number=EpisodeNumber(2),
            title="Episode 2",
            overview="Part two.",
            air_date=date(2026, 2, 1),
            air_time=dt_time(21, 15),
        )
    ]
    db = MagicMock()
    db.get = AsyncMock(return_value=object())
    db.execute = AsyncMock(return_value=_existing_numbers_result([]))
    db.commit = AsyncMock(side_effect=_StopCommitError)
    repository = ShowRepository(db)

    with pytest.raises(_StopCommitError):
        run_async(
            repository.add_episodes_to_season(season_id, new_episodes, skipped=True)
        )

    saved_models = db.add_all.call_args.args[0]
    assert len(saved_models) == 1
    assert saved_models[0].overview == "Part two."
    assert saved_models[0].air_time == dt_time(21, 15)
    assert saved_models[0].skipped is True


def test_add_episodes_to_season_skips_existing_number() -> None:
    show = make_show(episode_number=1)
    season_id = show.seasons[0].id
    batch = [
        Episode(
            id=EpisodeId(uuid.uuid4()),
            number=EpisodeNumber(1),
            title="Duplicate",
            overview="Ignored",
        ),
        Episode(
            id=EpisodeId(uuid.uuid4()),
            number=EpisodeNumber(2),
            title="New",
            overview="Inserted once.",
            air_time=dt_time(18, 45),
        ),
    ]
    db = MagicMock()
    db.get = AsyncMock(return_value=object())
    db.execute = AsyncMock(return_value=_existing_numbers_result([1]))
    db.commit = AsyncMock(side_effect=_StopCommitError)
    repository = ShowRepository(db)

    with pytest.raises(_StopCommitError):
        run_async(repository.add_episodes_to_season(season_id, batch))

    saved_models = db.add_all.call_args.args[0]
    assert len(saved_models) == 1
    assert saved_models[0].number == EpisodeNumber(2)
    assert saved_models[0].overview == "Inserted once."


def test_save_show_existing_row_backfills_episode_air_date() -> None:
    expected = date(2026, 1, 15)
    show = make_show(air_date=expected)
    existing_episode = MagicMock(number=1, air_date=None)
    existing_season = MagicMock(number=1, episodes=[existing_episode])
    existing_show = MagicMock(seasons=[existing_season])
    result = _empty_result()
    result.unique.return_value.scalar_one_or_none.return_value = existing_show
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)
    db.commit = AsyncMock(side_effect=_StopCommitError)
    repository = ShowRepository(db)

    with pytest.raises(_StopCommitError):
        run_async(repository.save_show(show))

    assert existing_episode.air_date == expected
