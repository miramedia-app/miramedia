"""DB-free tests for has_meaningful_video."""

from pathlib import Path

from miramedia.torrents.inspection import TorrentFile, has_meaningful_video

_BIG = 50 * 1024 * 1024 + 1
_SMALL = 1_000_000


def test_folder_named_trailer_with_big_video_is_meaningful() -> None:
    files = [
        TorrentFile(
            Path(
                "Trailer.Park.Boys.S12.1080p.WEBRip.x264-GRP/"
                "Trailer.Park.Boys.S12E01.mkv"
            ),
            _BIG,
        )
    ]

    assert has_meaningful_video(files) is True


def test_folder_named_extra_with_big_video_is_meaningful() -> None:
    files = [TorrentFile(Path("Extra.Ordinary.2019.1080p.BluRay/movie.mkv"), _BIG)]

    assert has_meaningful_video(files) is True


def test_bonus_in_file_name_with_big_video_is_meaningful() -> None:
    files = [TorrentFile(Path("The.Bonus.Family.S01E01.mkv"), _BIG)]

    assert has_meaningful_video(files) is True


def test_small_sample_only_is_not_meaningful() -> None:
    files = [TorrentFile(Path("Release/Sample/sample.mkv"), _SMALL)]

    assert has_meaningful_video(files) is False


def test_exe_plus_tiny_video_is_not_meaningful() -> None:
    files = [
        TorrentFile(Path("setup.exe"), 5_000_000),
        TorrentFile(Path("video.mkv"), _SMALL),
    ]

    assert has_meaningful_video(files) is False


def test_large_readme_video_does_not_validate_an_executable_payload() -> None:
    files = [
        TorrentFile(Path("Show.S01E01.EXE"), 1_201_588_661),
        TorrentFile(Path("readme/ReadMe.mkv"), 298_191_454),
    ]
    assert has_meaningful_video(files) is False

    files.append(TorrentFile(Path("Show.S01E01.mkv"), _BIG))
    assert has_meaningful_video(files) is True


def test_readme_video_without_executable_is_preserved() -> None:
    assert has_meaningful_video([TorrentFile(Path("Readme.mkv"), _BIG)]) is True


def test_unknown_size_non_sample_video_is_meaningful() -> None:
    files = [TorrentFile(Path("Show.S01E01.mkv"), 0)]

    assert has_meaningful_video(files) is True


def test_zero_size_video_beside_a_known_size_is_not_meaningful() -> None:
    files = [
        TorrentFile(Path("Show.S01E01.mkv"), 0),
        TorrentFile(Path("Show.S01E01.exe"), 1_201_588_661),
    ]

    assert has_meaningful_video(files) is False


def test_unknown_size_sample_only_is_not_meaningful() -> None:
    files = [TorrentFile(Path("Release/Sample/sample.mkv"), 0)]

    assert has_meaningful_video(files) is False


def test_no_video_at_all_is_not_meaningful() -> None:
    files = [TorrentFile(Path("payload.exe"), 1_000_000_000)]

    assert has_meaningful_video(files) is False
