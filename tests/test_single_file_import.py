"""The import of one video file. An episode and a movie must behave the same."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from miramedia.file_status import ImportOutcome
from miramedia.movies.schemas import MovieFile
from miramedia.shows.schemas import EpisodeFile
from miramedia.torrents.mediainfo import MediaFileInfo
from miramedia.torrents.schemas import Quality
from tests.fakes import build_movie_service, build_show_service, run_async
from tests.fakes.config import fake_config
from tests.fakes.repositories import (
    FakeMovieRepository,
    FakeShowRepository,
    make_movie,
    make_show,
)

SLOT = "miramedia.imports.single_file"


@dataclass
class Title:
    """One episode or one movie with its service, seen in the same way."""

    service: Any
    names: dict[str, Any]
    incoming: Path
    folder: Path
    stem: str
    rows: dict
    owner: dict
    source_name: str
    subtitle_search: AsyncMock
    bazarr: AsyncMock

    def source(self, content: bytes = b"video", name: str | None = None) -> Path:
        return _write(self.incoming / (name or self.source_name), content)

    def row(self, **values: Any) -> Any:
        kind = EpisodeFile if "episode_id" in self.owner else MovieFile
        row = kind(
            **self.owner,
            **{"quality": Quality.fullhd, "torrent_id": None, "variant": ""} | values,
        )
        self.rows[row.id] = row
        return row

    def run(self, source: Path, **values: Any) -> tuple[ImportOutcome, str | None]:
        call = getattr(
            self.service,
            "import_episode_from_file"
            if "episode_id" in self.owner
            else "import_movie_from_file",
        )
        return run_async(
            call(**self.names, source_file=source, **{"torrent_id": None} | values)
        )

    def files(self) -> list[str]:
        return (
            sorted(p.name for p in self.folder.iterdir())
            if self.folder.exists()
            else []
        )


@pytest.fixture(params=["episode", "movie"])
def title(request, tmp_path: Path, monkeypatch) -> Title:
    config = fake_config(
        show_directory=tmp_path / "shows", movie_directory=tmp_path / "movies"
    )
    for module in (
        "miramedia.config",
        "miramedia.naming",
        "miramedia.shows.service",
        "miramedia.movies.service",
    ):
        monkeypatch.setattr(f"{module}.MiraMediaConfig", Mock(return_value=config))
    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io", AsyncMock()
    )
    monkeypatch.setattr("miramedia.media_state.refresh_media_state", AsyncMock())
    monkeypatch.setattr(
        f"{SLOT}.analyze_async",
        AsyncMock(
            return_value=MediaFileInfo(quality=Quality.fullhd, video_codec="h264")
        ),
    )
    if request.param == "episode":
        show = make_show(name="Title", year=2020)
        season = show.seasons[0]
        episode = season.episodes[0]
        repo = FakeShowRepository()
        repo.add_show(show)
        service, _, _ = build_show_service(show_repo=repo)
        search, bazarr = (
            "_trigger_subtitle_search_for_episode",
            "_trigger_bazarr_notify_for_episode",
        )
        made = Title(
            service=service,
            names={"show": show, "season": season, "episode": episode},
            incoming=tmp_path / "incoming",
            folder=service.get_root_season_directory(show, 1),
            stem="Title S01E01",
            rows=repo.episode_files,
            owner={"episode_id": episode.id},
            source_name="Title.S01E01.1080p.mkv",
            subtitle_search=AsyncMock(),
            bazarr=AsyncMock(),
        )

        async def rows(**_: object) -> list[EpisodeFile]:
            return list(repo.episode_files.values())

        monkeypatch.setattr(repo, "get_episode_files_by_season_id", rows)
    else:
        movie = make_movie(name="Title", year=2020)
        repo = FakeMovieRepository()
        repo.add_movie(movie)
        service, _, _ = build_movie_service(movie_repo=repo)
        search, bazarr = (
            "_trigger_subtitle_search_for_movie",
            "_trigger_bazarr_notify_for_movie",
        )
        made = Title(
            service=service,
            names={"movie": movie},
            incoming=tmp_path / "incoming",
            folder=service.get_movie_root_path(movie),
            stem="Title (2020)",
            rows=repo.movie_files,
            owner={"movie_id": movie.id},
            source_name="Title.2020.1080p.mkv",
            subtitle_search=AsyncMock(),
            bazarr=AsyncMock(),
        )
    monkeypatch.setattr(service, search, made.subtitle_search)
    monkeypatch.setattr(service, bazarr, made.bazarr)
    return made


def _write(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_new_file_gets_a_link_and_a_row(title: Title) -> None:
    source = title.source()

    assert title.run(source, source_info_hash="ab", variant="Cut") == (
        ImportOutcome.imported,
        None,
    )

    [name] = title.files()
    assert name.startswith(title.stem)
    assert (title.folder / name).samefile(source)
    [row] = title.rows.values()
    assert (row.quality, row.codec, row.variant, row.extra) == (
        Quality.fullhd,
        "h264",
        "Cut",
        "",
    )
    assert (row.import_status, row.source_info_hash) == (ImportOutcome.imported, "ab")
    assert row.attempt_count == 1
    title.subtitle_search.assert_awaited_once()
    title.bazarr.assert_awaited_once_with(row.id, next(iter(title.owner.values())))


def test_a_waiting_row_is_completed(title: Title) -> None:
    row = title.row(quality=Quality.sd, import_status=ImportOutcome.pending)

    assert title.run(title.source(), existing_file_id=row.id)[0] == (
        ImportOutcome.imported
    )

    [done] = title.rows.values()
    assert done.id == row.id
    assert (done.quality, done.import_status) == (
        Quality.fullhd,
        ImportOutcome.imported,
    )
    assert title.bazarr.await_args.args[0] == row.id


def test_a_second_file_of_the_same_kind_gets_a_number(title: Title) -> None:
    title.run(title.source(b"one"))
    title.run(title.source(b"other", "second " + title.source_name))

    assert sorted(row.extra for row in title.rows.values()) == ["", "2"]
    assert len(title.files()) == 2


def test_the_same_content_with_an_old_name_is_renamed(title: Title) -> None:
    source = title.source()
    title.row(import_status=ImportOutcome.imported)
    _write(title.folder / f"{title.stem} - 1080p.mkv", b"video")
    _write(title.folder / f"{title.stem} - 1080p.en.srt", b"text")

    assert title.run(source)[0] == ImportOutcome.imported

    assert [name.rsplit("[h264]")[1] for name in title.files()] == [".en.srt", ".mkv"]
    [row] = title.rows.values()
    assert row.codec == "h264"
    title.bazarr.assert_awaited_once()


def test_a_name_of_another_row_is_refused(title: Title, monkeypatch) -> None:
    monkeypatch.setattr(
        f"{SLOT}.find_slot_conflict", lambda *_: title.folder / "other.mkv"
    )

    outcome, error = title.run(title.source())

    assert outcome == ImportOutcome.failed_io
    assert error is not None
    assert error.startswith("other.mkv already belongs to another quality")
    assert not title.rows
    title.subtitle_search.assert_not_awaited()


def test_a_file_in_the_library_folder_is_renamed_in_place(title: Title) -> None:
    source = _write(title.folder / title.source_name, b"video")
    subtitle = _write(title.folder / f"{source.stem}.en.srt", b"text")

    assert title.run(source, subtitle_files=[subtitle])[0] == ImportOutcome.imported

    assert not source.exists()
    videos = [name for name in title.files() if name.endswith(".mkv")]
    assert len(videos) == 1
    assert videos[0].startswith(title.stem)


def test_the_row_of_a_file_in_the_library_folder_stays_the_same(title: Title) -> None:
    row = title.row(import_status=ImportOutcome.imported)
    source = _write(title.folder / f"{title.stem} - 1080p.mkv", b"video")

    assert title.run(source)[0] == ImportOutcome.imported

    [done] = title.rows.values()
    assert (done.id, done.codec, done.extra) == (row.id, "h264", "")
    assert len(title.files()) == 1


def test_a_second_file_in_the_library_folder_stays_a_second_file(title: Title) -> None:
    title.row(import_status=ImportOutcome.imported)
    _write(title.folder / f"{title.stem} - 1080p.mkv", b"first")
    source = _write(title.folder / title.source_name, b"other")

    assert title.run(source)[0] == ImportOutcome.imported

    assert len(title.rows) == 2
    assert len(title.files()) == 2


def test_subtitles_get_the_name_of_the_video(title: Title) -> None:
    source = title.source()
    subtitle = _write(source.with_suffix(".en.srt"), b"text")

    title.run(source, subtitle_files=[subtitle])

    names = title.files()
    assert len({name.split(".")[0] for name in names}) == 1
    assert any(name.endswith(".en.srt") for name in names)


@pytest.mark.parametrize("at", ["folder", "link"])
def test_a_disk_error_is_an_outcome(title: Title, at: str, monkeypatch) -> None:
    from miramedia.imports.files import DiskSpaceError

    if at == "folder":
        _write(title.folder, b"a file with the name of the folder")
    else:

        def full(*_: object, **__: object) -> None:
            raise DiskSpaceError

        monkeypatch.setattr(f"{SLOT}.link_video", full)

    outcome, error = title.run(title.source())

    assert outcome == ImportOutcome.failed_io
    assert error is not None
    assert not title.rows
