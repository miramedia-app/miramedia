"""DB-free tests for suspicious_payload_files."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

from miramedia.torrents.inspection import TorrentFile, suspicious_payload_files
from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository, make_torrent


def _file(name: str, size: int = 0) -> TorrentFile:
    return TorrentFile(path=Path(name), size=size)


def test_flags_case_folded_final_executable_suffix() -> None:
    files = [_file("movie.mkv", 60_000_000), _file("Setup.EXE")]
    assert [f.path.name for f in suspicious_payload_files(files)] == ["Setup.EXE"]


def test_flags_double_extension_executable() -> None:
    assert [
        f.path.name
        for f in suspicious_payload_files([_file("Movie.2020.1080p.mkv.exe")])
    ] == ["Movie.2020.1080p.mkv.exe"]


def test_flags_executable_and_script_suffixes_in_subdirectories() -> None:
    names = [
        "Release/Subs/readme.lnk",
        "run.bat",
        "x.scr",
        "a.ps1",
        "b.jar",
        "c.apk",
        "d.com",
    ]
    assert [
        f.path.name for f in suspicious_payload_files([_file(n) for n in names])
    ] == [Path(n).name for n in names]


def test_ignores_normal_media_and_document_suffixes() -> None:
    files = [
        _file(n)
        for n in ["movie.mkv", "movie.srt", "info.nfo", "cover.jpg", "notes.txt"]
    ]
    assert suspicious_payload_files(files) == []


def test_empty_input_returns_empty_list() -> None:
    assert suspicious_payload_files([]) == []


def test_requires_a_final_suspicious_suffix() -> None:
    assert suspicious_payload_files([_file("exe"), _file("my.exe.mkv")]) == []


class _Manager:
    def __init__(self, files: list[TorrentFile]) -> None:
        self.files = files

    def get_torrent_files(self, _torrent: object) -> list[TorrentFile]:
        return self.files


def _service(files: list[TorrentFile]) -> TorrentService:
    return TorrentService(
        torrent_repository=FakeTorrentRepository(),  # type: ignore[arg-type]
        download_manager=_Manager(files),  # type: ignore[arg-type]
    )


def test_completion_gate_keeps_video_and_warns_for_side_file(caplog) -> None:
    svc = _service([_file("movie.mkv", 60_000_000), _file("setup.exe")])
    torrent = make_torrent()
    block_mock = AsyncMock()
    with patch.object(TorrentService, "_block_and_remove", block_mock):
        kept = asyncio.run(svc.reject_decoy_downloads([torrent]))

    assert kept == [torrent]
    block_mock.assert_not_awaited()
    assert any(
        "setup.exe" in record.message
        for record in caplog.records
        if record.name == "miramedia.torrents.screening"
        and record.levelno == logging.WARNING
    )


def test_completion_gate_does_not_warn_without_side_file(caplog) -> None:
    svc = _service([_file("movie.mkv", 60_000_000)])
    torrent = make_torrent()
    with patch.object(TorrentService, "_block_and_remove", AsyncMock()):
        kept = asyncio.run(svc.reject_decoy_downloads([torrent]))

    assert kept == [torrent]
    assert not [
        record
        for record in caplog.records
        if record.name == "miramedia.torrents.screening"
        and record.levelno == logging.WARNING
    ]
