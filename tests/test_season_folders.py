"""A season keeps its folder, and its files count, after a template change."""

from __future__ import annotations

from pathlib import Path

import pytest

from miramedia.naming import find_season_directory
from miramedia.shows.service import ShowService
from miramedia.torrents.schemas import Quality
from tests.test_season_skip_scan_hoist import _season_with_episodes


@pytest.fixture
def template(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "miramedia.naming.season_folder_name", lambda number: f"Staffel {number}"
    )


@pytest.mark.usefixtures("template")
def test_an_old_season_folder_is_found(tmp_path: Path) -> None:
    assert find_season_directory(tmp_path, 1).name == "Staffel 1"
    (tmp_path / "S01").mkdir()
    (tmp_path / "Disc 1").mkdir()
    (tmp_path / "S11").mkdir()
    assert find_season_directory(tmp_path, 1).name == "S01"
    assert find_season_directory(tmp_path, 2).name == "Staffel 2"
    # Two folders fit, so neither is a safe answer.
    (tmp_path / "Series 1").mkdir()
    assert find_season_directory(tmp_path, 1).name == "Staffel 1"


def test_a_file_name_without_the_episode_token_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    show, season, _ = _season_with_episodes()
    episode = season.episodes[0]
    monkeypatch.setattr(
        "miramedia.shows.service.episode_file_stem_candidates",
        lambda _show, *, episode_number, quality, **_: [
            f"1x{episode_number:02d} {Quality(quality).name}"
        ],
    )

    def downloaded(name: str) -> bool:
        return ShowService._episode_downloaded_from_cache(
            show=show,
            episode=episode,
            season_number=season.number,
            season_files={name.lower()},
        )

    quality = Quality(episode.episode_files[0].quality).name
    assert downloaded(f"1x{episode.number:02d} {quality}.mkv")
    assert not downloaded(f"1x{episode.number + 1:02d} {quality}.mkv")
