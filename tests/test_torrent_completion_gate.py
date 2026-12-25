"""DB-free tests for TorrentService.reject_decoy_downloads.

The completion gate is the backstop that the post-add verifier is not: at
finish time the download client always knows the full file list, so a decoy
payload cannot slip through by resolving its metadata slowly.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from miramedia.torrents.inspection import TorrentFile
from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository, make_torrent

_MIN_MEANINGFUL_BYTES = 50 * 1024 * 1024


class _StubDownloadManager:
    """Returns a scripted value (or raises it) from ``get_torrent_files``."""

    def __init__(self, result: Any) -> None:
        self._result = result
        self.calls = 0

    def get_torrent_files(self, torrent: object) -> list[TorrentFile] | None:
        del torrent
        self.calls += 1
        if isinstance(self._result, BaseException):
            raise self._result
        return self._result


def _make_service(download_manager: object) -> TorrentService:
    return TorrentService(
        torrent_repository=FakeTorrentRepository(),  # type: ignore[arg-type]
        download_manager=download_manager,  # type: ignore[arg-type]
    )


def _run_gate(svc: TorrentService, torrents: list[Any]) -> tuple[list[Any], AsyncMock]:
    block_mock = AsyncMock()
    with patch.object(TorrentService, "_block_and_remove", block_mock):
        kept = asyncio.run(svc.reject_decoy_downloads(torrents))
    return kept, block_mock


def _real_video_files() -> list[TorrentFile]:
    return [TorrentFile(path=Path("Show.S01E01.mkv"), size=_MIN_MEANINGFUL_BYTES + 1)]


def _exe_only_files() -> list[TorrentFile]:
    """The real-world payload: one big renamed binary, no video at all."""
    return [
        TorrentFile(
            path=Path("Lioness S03E06 1080p WEBRip H264-KRAFT.exe"),
            size=1_074_581_504,
        )
    ]


def _decoy_files() -> list[TorrentFile]:
    """Tiny dummy video next to the payload, to defeat a naive 'any video?'."""
    return [
        TorrentFile(path=Path("setup.exe"), size=5_000_000),
        TorrentFile(path=Path("video.mkv"), size=1_000_000),
    ]


def test_real_release_is_kept() -> None:
    svc = _make_service(_StubDownloadManager(_real_video_files()))
    torrent = make_torrent()

    kept, block_mock = _run_gate(svc, [torrent])

    assert kept == [torrent]
    block_mock.assert_not_called()


def test_exe_only_payload_is_rejected_and_deny_listed() -> None:
    svc = _make_service(_StubDownloadManager(_exe_only_files()))
    torrent = make_torrent()

    kept, block_mock = _run_gate(svc, [torrent])

    assert kept == []
    block_mock.assert_awaited_once()
    args, kwargs = block_mock.await_args
    assert len(args) == 1
    assert args[0] is torrent
    assert kwargs == {"reason": "no_meaningful_video"}


def test_tiny_decoy_video_is_rejected() -> None:
    svc = _make_service(_StubDownloadManager(_decoy_files()))

    kept, block_mock = _run_gate(svc, [make_torrent()])

    assert kept == []
    block_mock.assert_awaited_once()


def test_missing_file_list_fails_open() -> None:
    """No data to judge on — keep the torrent; the import scan still screens it."""
    svc = _make_service(_StubDownloadManager(None))
    torrent = make_torrent()

    kept, block_mock = _run_gate(svc, [torrent])

    assert kept == [torrent]
    block_mock.assert_not_called()


def test_client_error_fails_open() -> None:
    svc = _make_service(_StubDownloadManager(RuntimeError("client unavailable")))
    torrent = make_torrent()

    kept, block_mock = _run_gate(svc, [torrent])

    assert kept == [torrent]
    block_mock.assert_not_called()


def test_gate_is_per_torrent() -> None:
    """One bad torrent must not take its healthy batch-mates down with it."""

    class _PerTitleManager:
        def get_torrent_files(self, torrent: Any) -> list[TorrentFile]:
            return _exe_only_files() if "exe" in torrent.title else _real_video_files()

    svc = _make_service(_PerTitleManager())
    good = make_torrent(title="Show S01E01 1080p WEB h264-GRP")
    bad = make_torrent(title="Show S01E02 1080p WEB h264-GRP exe")

    kept, block_mock = _run_gate(svc, [good, bad])

    assert [t.title for t in kept] == [good.title]
    assert block_mock.await_count == 1
    assert block_mock.await_args.args[0] is bad


def _finish_usenet(tmp_path: Path, files: dict[str, int]) -> tuple[list[Any], Any]:
    torrent = make_torrent(title="Movie.2024.1080p").model_copy(
        update={"usenet": True, "hash": "SABnzbd_nzo_1", "release_key": "b" * 40}
    )
    for name, size in files.items():
        path = tmp_path / torrent.title / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as handle:
            handle.truncate(size)
    config = SimpleNamespace(misc=SimpleNamespace(effective_completed_path=tmp_path))
    with patch("miramedia.torrents.paths.MiraMediaConfig", lambda: config):
        return _run_gate(_make_service(_StubDownloadManager(None)), [torrent])


@pytest.mark.parametrize(
    ("files", "kept"),
    [
        ({"movie.mkv": _MIN_MEANINGFUL_BYTES + 1}, True),
        ({"movie.exe": 900_000_000}, False),
        ({"movie.mkv": 1_000, "movie.exe": 900_000_000}, False),
        ({"movie.rar": 900_000_000, "movie.r00": 900_000_000}, True),
        ({"movie.rar": 900_000_000, "setup.exe": 5_000_000}, False),
        ({}, True),
    ],
)
def test_usenet_job_is_checked_on_the_disk(
    tmp_path: Path, files: dict[str, int], kept: bool
) -> None:
    result, block_mock = _finish_usenet(tmp_path, files)

    assert bool(result) is kept
    assert block_mock.await_count == (0 if kept else 1)


def test_disk_check_ignores_the_folder_of_a_similar_title(tmp_path: Path) -> None:
    """A rejection deletes the download, so a fuzzy match is not enough."""
    other = tmp_path / "Movie.2024.1080p-GROUP"
    other.mkdir()
    (other / "setup.exe").write_bytes(b"x")

    result, block_mock = _finish_usenet(tmp_path, {})

    assert len(result) == 1
    block_mock.assert_not_called()


_PROGRAM = b"MZ".ljust(60, b"\0") + (64).to_bytes(4, "little") + b"PE\0\0"


@pytest.mark.parametrize(
    ("head", "kept"),
    [
        (_PROGRAM, False),
        (b"Rar!\x1a\x07\x01\x00", False),
        (b"PK\x03\x04", False),
        (b"\x1a\x45\xdf\xa3", True),
        # Two bytes can be there by accident.
        (b"MZ" + bytes(100), True),
    ],
)
@pytest.mark.parametrize("client_has_list", [True, False])
def test_a_program_with_the_name_of_a_video_is_rejected(
    tmp_path: Path, head: bytes, kept: bool, client_has_list: bool
) -> None:
    torrent = make_torrent()
    folder = tmp_path / torrent.title
    folder.mkdir()
    with (folder / "movie.mkv").open("wb") as handle:
        handle.write(head)
        handle.truncate(_MIN_MEANINGFUL_BYTES + 1)
    files = _real_video_files() if client_has_list else None
    config = SimpleNamespace(misc=SimpleNamespace(effective_completed_path=tmp_path))
    with patch("miramedia.torrents.paths.MiraMediaConfig", lambda: config):
        result, block_mock = _run_gate(
            _make_service(_StubDownloadManager(files)), [torrent]
        )

    assert bool(result) is kept
    assert block_mock.await_count == (0 if kept else 1)


def test_one_disguised_file_does_not_reject_a_real_video(tmp_path: Path) -> None:
    torrent = make_torrent()
    folder = tmp_path / torrent.title
    folder.mkdir()
    for name, head in (("a.mkv", b"\x1a\x45\xdf\xa3"), ("b.mkv", _PROGRAM)):
        with (folder / name).open("wb") as handle:
            handle.write(head)
            handle.truncate(_MIN_MEANINGFUL_BYTES + 1)
    config = SimpleNamespace(misc=SimpleNamespace(effective_completed_path=tmp_path))
    with patch("miramedia.torrents.paths.MiraMediaConfig", lambda: config):
        result, _ = _run_gate(
            _make_service(_StubDownloadManager(_real_video_files())), [torrent]
        )

    assert result == [torrent]
