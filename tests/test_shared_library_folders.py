"""A delete or an import must not touch library files of another owner."""

from __future__ import annotations

import types
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from miramedia.config import NamingConfig
from miramedia.exceptions import NotFoundError
from miramedia.file_status import ImportOutcome
from miramedia.imports.files import find_slot_conflict
from miramedia.movies.schemas import Movie, MovieFile
from miramedia.naming import NameParts, episode_file_stem, movie_file_stem
from miramedia.shows.schemas import (
    Episode,
    EpisodeFile,
    EpisodeId,
    EpisodeNumber,
    Season,
    SeasonId,
    SeasonNumber,
    Show,
)
from miramedia.torrents.schemas import Quality
from tests.fakes import build_movie_service, build_show_service, run_async
from tests.fakes.repositories import (
    FakeMovieRepository,
    FakeShowRepository,
    make_movie,
    make_show,
)


@pytest.fixture
def naming(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> NamingConfig:
    config = types.SimpleNamespace(
        misc=types.SimpleNamespace(
            show_directory=tmp_path / "shows",
            movie_directory=tmp_path / "movies",
            show_libraries=(),
            movie_libraries=(),
            naming=NamingConfig(),
        )
    )
    for module in ("shows.service", "movies.service", "naming"):
        monkeypatch.setattr(f"miramedia.{module}.MiraMediaConfig", lambda: config)
    monkeypatch.setattr("miramedia.media_state.refresh_media_state", AsyncMock())
    return config.misc.naming


def _write(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")
    return path


def _season(show: Show, number: int) -> tuple[Season, EpisodeFile]:
    episode = Episode(
        id=EpisodeId(uuid.uuid4()), number=EpisodeNumber(1), title="Pilot"
    )
    season = Season(
        id=SeasonId(uuid.uuid4()),
        show_id=show.id,
        number=SeasonNumber(number),
        episodes=[episode],
    )
    row = EpisodeFile(
        episode_id=episode.id,
        quality=Quality.fullhd,
        torrent_id=None,
        import_status=ImportOutcome.imported,
    )
    return season, row


def _episode_path(svc, show: Show, number: int) -> Path:
    stem = episode_file_stem(
        show,
        season_number=number,
        episode_number=1,
        quality=Quality.fullhd,
        parts=NameParts(),
    )
    return svc.get_root_season_directory(show, number, write=True) / f"{stem}.mkv"


def _show_library(show: Show) -> tuple[FakeShowRepository, list[EpisodeFile]]:
    seasons, rows = zip(*(_season(show, n) for n in (1, 2)), strict=True)
    show = show.model_copy(update={"seasons": list(seasons)})
    repo = FakeShowRepository()
    repo.add_show(show)
    for row in rows:
        repo.episode_files[row.id] = row
    return repo, list(rows)


@pytest.mark.parametrize("season_format", ["All", "Season {season_number}"])
def test_season_delete_keeps_the_files_of_other_seasons(
    naming: NamingConfig, season_format: str
) -> None:
    naming.season_folder_format = season_format
    repo, rows = _show_library(make_show())
    svc, _, _ = build_show_service(show_repo=repo)
    show = next(iter(repo.shows.values()))
    first = _write(_episode_path(svc, show, 1))
    second = _write(_episode_path(svc, show, 2))

    run_async(svc.delete_season_files(show.seasons[0]))

    assert not first.exists()
    assert second.exists()
    assert list(repo.episode_files) == [rows[1].id]


def test_season_delete_removes_extra_files_from_an_unshared_folder(
    naming: NamingConfig,  # noqa: ARG001
) -> None:
    repo, _ = _show_library(make_show())
    svc, _, _ = build_show_service(show_repo=repo)
    show = next(iter(repo.shows.values()))
    extra = _write(_episode_path(svc, show, 1).with_name("poster.jpg"))

    run_async(svc.delete_season_files(show.seasons[0]))

    assert not extra.parent.exists()


def _two_movies(naming: NamingConfig, *, file_format: str) -> tuple:
    naming.movie_folder_format = "{title}"
    naming.movie_file_format = file_format
    repo = FakeMovieRepository()
    repo.delete_movie = AsyncMock()  # type: ignore[attr-defined]
    movies: list[Movie] = []
    for year in (1979, 2024):
        movie = repo.add_movie(make_movie(name="Same Title", year=year))
        row = MovieFile(
            movie_id=movie.id,
            quality=Quality.fullhd,
            import_status=ImportOutcome.imported,
        )
        repo.movie_files[row.id] = row
        movies.append(movie)
    svc, _, _ = build_movie_service(movie_repo=repo)
    return svc, movies


def _movie_path(svc, movie: Movie) -> Path:
    stem = movie_file_stem(movie, Quality.fullhd, NameParts())
    return svc.get_movie_root_path(movie, write=True) / f"{stem}.mkv"


def test_movie_delete_keeps_the_files_of_a_movie_in_the_same_folder(
    naming: NamingConfig,
) -> None:
    svc, (old, new) = _two_movies(naming, file_format="{title} {year}{suffix}")
    old_file, new_file = (_write(_movie_path(svc, m)) for m in (old, new))

    run_async(svc.delete_movie(old, delete_files_on_disk=True))

    assert not old_file.exists()
    assert new_file.exists()


def test_movie_delete_keeps_a_file_that_both_movies_name(
    naming: NamingConfig,
) -> None:
    svc, (old, new) = _two_movies(naming, file_format="{title}")
    shared = _write(_movie_path(svc, new))

    run_async(svc.delete_movie(old, delete_files_on_disk=True))

    assert shared.exists()


def test_show_delete_keeps_the_files_of_a_show_in_the_same_folder(
    naming: NamingConfig,
) -> None:
    naming.show_folder_format = "{title}"
    naming.episode_file_format = (
        "{title} {year} S{season_number_00}E{episode_number_00}"
    )
    repo, _ = _show_library(make_show(name="Same Show", year=1990))
    other_repo, _ = _show_library(make_show(name="Same Show", year=2020))
    repo.add_show(next(iter(other_repo.shows.values())))
    repo.episode_files.update(other_repo.episode_files)
    repo.delete_show = AsyncMock()  # type: ignore[attr-defined]
    svc, _, _ = build_show_service(show_repo=repo)
    old, new = repo.shows.values()
    old_file, new_file = (_write(_episode_path(svc, s, 1)) for s in (old, new))

    run_async(svc.delete_show(old, delete_files_on_disk=True))

    assert not old_file.exists()
    assert new_file.exists()


def test_movie_file_delete_refuses_the_file_of_another_movie(
    naming: NamingConfig,
) -> None:
    svc, (old, new) = _two_movies(naming, file_format="{title} {year}{suffix}")
    repo = svc.movie_repository
    foreign = next(f for f in repo.movie_files.values() if f.movie_id == new.id)
    foreign.source_info_hash = "a" * 40

    with pytest.raises(NotFoundError):
        run_async(svc.delete_movie_file(old, foreign.id, block_source=True))

    assert foreign.id in repo.movie_files
    assert svc.torrent_service.torrent_repository.blocked_hashes == set()


def test_slot_conflict_names_the_file_of_another_row(tmp_path: Path) -> None:
    library = _write(tmp_path / "library" / "Movie.mkv")
    source = tmp_path / "Movie.2160p.mkv"
    source.write_bytes(b"other content")

    def conflict(stem: str, owners: list[list[str]], src: Path = source) -> Path | None:
        return find_slot_conflict(library.parent, src, stem, owners)

    assert conflict("Movie", [["Movie"]]) == library
    assert conflict("Movie", []) is None
    assert conflict("Movie 2160p", [["Movie"]]) is None
    # The row really uses its first name, so its fallback name owns nothing.
    _write(library.with_name("Custom.mkv"))
    assert conflict("Movie", [["Custom", "Movie"]]) is None
    # The same physical file is a repeated import, not a loss.
    assert conflict("Movie", [["Movie"]], library) is None


def test_import_of_a_second_quality_keeps_the_older_copy(
    naming: NamingConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, (movie, _) = _two_movies(naming, file_format="{title} {year}")
    old_copy = _write(_movie_path(svc, movie))
    source = tmp_path / "incoming" / "Same.Title.2160p.mkv"
    source.parent.mkdir()
    source.write_bytes(b"better video")
    info = types.SimpleNamespace(quality=Quality.uhd, video_codec=None, hdr=False)
    monkeypatch.setattr(
        "miramedia.imports.single_file.analyze_async", AsyncMock(return_value=info)
    )
    rows_before = dict(svc.movie_repository.movie_files)

    outcome, error = run_async(
        svc.import_movie_from_file(movie=movie, source_file=source, torrent_id=None)
    )

    assert outcome == ImportOutcome.failed_io
    assert error is not None
    assert old_copy.name in error
    assert old_copy.read_bytes() == b"video"
    assert svc.movie_repository.movie_files == rows_before


@pytest.mark.parametrize(
    ("provider", "expected"),
    [("tmdb", {"content_rating": None, "runtime": 90}), ("native", {"runtime": 90})],
)
def test_only_the_own_provider_can_clear_a_metadata_field(
    provider: str, expected: dict[str, object]
) -> None:
    svc, _, _ = build_movie_service()
    stored = make_movie().model_copy(update={"metadata_provider": "tmdb"})
    fresh = stored.model_copy(
        update={"metadata_provider": provider, "content_rating": None, "runtime": 90}
    )

    assert (
        svc._refreshed_optional_fields(stored, fresh, ("content_rating", "runtime"))
        == expected
    )
