"""DB-free tests for the sample/extra filter in get_files_for_import"""

from pathlib import Path

from miramedia.imports.files import get_files_for_import

_BIG = 50 * 1024 * 1024 + 1
_SMALL = 1_000_000


def _touch(path: Path, size: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.truncate(size)
    return path


def test_release_folder_named_extra_is_imported(tmp_path: Path) -> None:
    release_dir = tmp_path / "Extra.Ordinary.2019.1080p"
    _touch(release_dir / "movie.mkv", _BIG)

    video_files, _, _ = get_files_for_import(release_dir)

    assert {path.name for path in video_files} == {"movie.mkv"}


def test_title_with_trailer_in_name_is_imported(tmp_path: Path) -> None:
    release_dir = tmp_path / "Trailer.Park.Boys.S12.1080p"
    _touch(release_dir / "Trailer.Park.Boys.S12E01.mkv", _BIG)

    video_files, _, _ = get_files_for_import(release_dir)

    assert {path.name for path in video_files} == {"Trailer.Park.Boys.S12E01.mkv"}


def test_word_in_path_above_release_dir_is_ignored(tmp_path: Path) -> None:
    release_dir = tmp_path / "extras" / "completed" / "Show.S01"
    _touch(release_dir / "Show.S01E01.mkv", _SMALL)

    video_files, _, _ = get_files_for_import(release_dir)

    assert {path.name for path in video_files} == {"Show.S01E01.mkv"}


def test_extras_subfolder_is_skipped_even_when_big(tmp_path: Path) -> None:
    release_dir = tmp_path / "Show.S01"
    _touch(release_dir / "Extras" / "Making.Of.mkv", _BIG)
    _touch(release_dir / "Show.S01E01.mkv", _BIG)

    video_files, _, _ = get_files_for_import(release_dir)

    assert {path.name for path in video_files} == {"Show.S01E01.mkv"}


def test_small_sample_file_is_skipped(tmp_path: Path) -> None:
    release_dir = tmp_path / "Movie.2020"
    _touch(release_dir / "movie-sample.mkv", _SMALL)
    _touch(release_dir / "movie.mkv", _BIG)

    video_files, _, _ = get_files_for_import(release_dir)

    assert {path.name for path in video_files} == {"movie.mkv"}


def test_sample_subfolder_is_skipped(tmp_path: Path) -> None:
    release_dir = tmp_path / "Movie.2020"
    _touch(release_dir / "Sample" / "clip.mkv", _SMALL)

    video_files, _, _ = get_files_for_import(release_dir)

    assert video_files == []


def test_subtitle_of_kept_name_matched_video_is_imported(tmp_path: Path) -> None:
    release_dir = tmp_path / "Trailer.Park.Boys.S12"
    _touch(release_dir / "Trailer.Park.Boys.S12E01.mkv", _BIG)
    subtitle = _touch(release_dir / "Trailer.Park.Boys.S12E01.en.srt")

    _, subtitle_files, _ = get_files_for_import(release_dir)

    assert subtitle_files == [subtitle]


def test_orphan_name_matched_subtitle_is_skipped(tmp_path: Path) -> None:
    release_dir = tmp_path / "Movie.2020"
    _touch(release_dir / "movie.mkv", _BIG)
    _touch(release_dir / "trailer.en.srt")

    _, subtitle_files, _ = get_files_for_import(release_dir)

    assert subtitle_files == []
