"""The selection of the files that a client downloads."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import libtorrent
import pytest

from miramedia.config import MiraMediaConfig
from miramedia.torrents.backends.native import NativeDownloadClient
from miramedia.torrents.backends.qbittorrent import QbittorrentDownloadClient
from miramedia.torrents.backends.transmission import TransmissionDownloadClient
from miramedia.torrents.inspection import TorrentFile, unneeded_files
from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository, make_torrent

MB = 1024 * 1024


def _files(**sizes: int) -> list[TorrentFile]:
    return [TorrentFile(Path(name), size) for name, size in sizes.items()]


PACK = _files(
    **{
        "Show/Show.S01E01.mkv": 900 * MB,
        "Show/Show.S01E02.mkv": 900 * MB,
        "Show/Subs/Show.S01E01.en.srt": 1000,
        "Show/Sample/show.sample.mkv": 20 * MB,
        "Show/Extras/Making.Of.mkv": 400 * MB,
        "Show/info.nfo": 10,
        "Show/cover.jpg": 10,
        "Show/setup.exe": 5 * MB,
    }
)
PACK_SKIPPED = {
    Path("Show/Sample/show.sample.mkv"),
    Path("Show/info.nfo"),
    Path("Show/cover.jpg"),
    Path("Show/setup.exe"),
}


def test_a_pack_keeps_all_episodes_and_subtitles() -> None:
    assert {f.path for f in unneeded_files(PACK)} == PACK_SKIPPED


def test_an_archive_release_keeps_all_parts() -> None:
    files = _files(**{"M/m.rar": 50 * MB, "M/m.r00": 50 * MB, "M/m.sfv": 10})
    assert [f.path.name for f in unneeded_files(files)] == ["m.sfv"]


@pytest.mark.parametrize(
    "files",
    [
        [],
        _files(**{"a.exe": 700 * MB, "b.txt": 1}),
        _files(**{"M/sample.mkv": 5 * MB, "M/b.srt": 1}),
    ],
)
def test_nothing_is_skipped_when_no_video_or_archive_stays(
    files: list[TorrentFile],
) -> None:
    assert unneeded_files(files) == []


class _Manager:
    def __init__(self, error: Exception | None = None) -> None:
        self.skipped: list[set[Path]] = []
        self.error = error

    def get_torrent_files(self, _torrent: object) -> list[TorrentFile]:
        return PACK

    def skip_files(self, _torrent: object, paths: set[Path]) -> None:
        if self.error:
            raise self.error
        self.skipped.append(paths)


def _verify(manager: _Manager, *, enabled: bool) -> None:
    service = TorrentService(
        torrent_repository=FakeTorrentRepository(),  # type: ignore[arg-type]
        download_manager=manager,  # type: ignore[arg-type]
    )
    with patch.object(MiraMediaConfig().torrents, "skip_unneeded_files", enabled):
        asyncio.run(service._verify_torrent_has_video_files(make_torrent()))


def test_the_check_after_the_add_selects_only_with_the_setting() -> None:
    off, on = _Manager(), _Manager()
    _verify(off, enabled=False)
    _verify(on, enabled=True)
    assert off.skipped == []
    assert on.skipped == [PACK_SKIPPED]


def test_a_client_that_refuses_the_selection_keeps_the_download() -> None:
    _verify(_Manager(RuntimeError("busy")), enabled=True)


def test_transmission_gets_the_positions_of_the_files() -> None:
    calls: list[tuple[str, list[int]]] = []
    rpc = SimpleNamespace(
        get_torrent=lambda _hash: SimpleNamespace(
            get_files=lambda: [SimpleNamespace(name=n) for n in ("a.mkv", "b.nfo")]
        ),
        change_torrent=lambda ids, files_unwanted: calls.append((ids, files_unwanted)),
    )
    client: Any = object.__new__(TransmissionDownloadClient)
    client._client = rpc
    torrent = make_torrent()
    client.skip_files(torrent, {Path("b.nfo")})
    # An empty list would mean "all files".
    client.skip_files(torrent, {Path("other")})
    assert calls == [(torrent.hash, [1])]


def test_qbittorrent_gets_the_index_of_the_files() -> None:
    calls: list[dict[str, object]] = []
    api = SimpleNamespace(
        auth_log_in=lambda: None,
        auth_log_out=lambda: None,
        torrents_files=lambda **_: [
            {"name": "a.mkv", "index": 4},
            {"name": "b.nfo", "index": 7},
        ],
        torrents_file_priority=lambda **kwargs: calls.append(kwargs),
    )
    client: Any = object.__new__(QbittorrentDownloadClient)
    client.api_client = api
    torrent = make_torrent()
    client.skip_files(torrent, {Path("b.nfo")})
    client.skip_files(torrent, {Path("other")})
    assert calls == [{"torrent_hash": torrent.hash, "file_ids": [7], "priority": 0}]


def test_the_native_client_does_not_want_the_skipped_files(tmp_path: Path) -> None:
    metainfo = {
        b"info": {
            b"name": b"R",
            b"piece length": 16384,
            b"pieces": bytes(range(20)) * 5,
            b"files": [
                {b"length": 40000, b"path": [b"a.mkv"]},
                {b"length": 40000, b"path": [b"b.nfo"]},
            ],
        }
    }
    session = libtorrent.session(
        {
            "listen_interfaces": "",
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
        }
    )
    params = libtorrent.add_torrent_params()
    params.ti = libtorrent.torrent_info(metainfo)
    params.save_path = str(tmp_path)
    handle = session.add_torrent(params)

    client: Any = object.__new__(NativeDownloadClient)
    client._get_handle_by_hash = lambda _hash: handle
    client.skip_files(make_torrent(), {Path("R/b.nfo")})

    deadline = time.monotonic() + 5
    while handle.get_file_priorities() != [4, 0] and time.monotonic() < deadline:
        time.sleep(0.02)
    assert handle.get_file_priorities() == [4, 0]
