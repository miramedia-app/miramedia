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


def test_unknown_size_non_sample_video_is_meaningful() -> None:
    files = [TorrentFile(Path("Show.S01E01.mkv"), 0)]

    assert has_meaningful_video(files) is True


def test_unknown_size_sample_only_is_not_meaningful() -> None:
    files = [TorrentFile(Path("Release/Sample/sample.mkv"), 0)]

    assert has_meaningful_video(files) is False


def test_no_video_at_all_is_not_meaningful() -> None:
    files = [TorrentFile(Path("payload.exe"), 1_000_000_000)]

    assert has_meaningful_video(files) is False
