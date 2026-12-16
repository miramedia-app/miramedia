"""DB-free contract tests: get_torrent_files returns None — never [] — when unknown."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from miramedia.torrents.backends.native import NativeDownloadClient
from miramedia.torrents.backends.qbittorrent import QbittorrentDownloadClient
from miramedia.torrents.backends.transmission import TransmissionDownloadClient
from miramedia.torrents.inspection import TorrentFile
from miramedia.torrents.models import Quality
from miramedia.torrents.schemas import Torrent, TorrentStatus


def _sample_torrent() -> Torrent:
    return Torrent(
        status=TorrentStatus.unknown,
        title="Test.Release.1080p",
        quality=Quality.unknown,
        hash="a" * 40,
    )


def _make_qb_client(api: MagicMock) -> QbittorrentDownloadClient:
    client = object.__new__(QbittorrentDownloadClient)
    client.api_client = api
    return client


def _make_transmission_client(rpc: MagicMock) -> TransmissionDownloadClient:
    client = object.__new__(TransmissionDownloadClient)
    client._client = rpc
    return client


def test_qb_lookup_error_returns_none() -> None:
    api = MagicMock()
    api.torrents_files.side_effect = RuntimeError

    assert _make_qb_client(api).get_torrent_files(_sample_torrent()) is None
    api.auth_log_out.assert_called_once()


def test_qb_login_error_returns_none() -> None:
    api = MagicMock()
    api.auth_log_in.side_effect = RuntimeError

    assert _make_qb_client(api).get_torrent_files(_sample_torrent()) is None


def test_qb_empty_list_returns_none() -> None:
    api = MagicMock()
    api.torrents_files.return_value = []

    assert _make_qb_client(api).get_torrent_files(_sample_torrent()) is None


def test_qb_only_nameless_entries_returns_none() -> None:
    api = MagicMock()
    api.torrents_files.return_value = [{"size": 5}]

    assert _make_qb_client(api).get_torrent_files(_sample_torrent()) is None


def test_qb_logout_error_is_swallowed() -> None:
    api = MagicMock()
    api.torrents_files.return_value = [{"name": "Rel/a.mkv", "size": 10}]
    api.auth_log_out.side_effect = RuntimeError

    assert _make_qb_client(api).get_torrent_files(_sample_torrent()) == [
        TorrentFile(Path("Rel/a.mkv"), 10)
    ]


def test_qb_files_are_mapped() -> None:
    api = MagicMock()
    api.torrents_files.return_value = [
        {"name": "Rel/a.mkv", "size": 10},
        {"name": "Rel/b.nfo", "size": "bad"},
    ]

    result = _make_qb_client(api).get_torrent_files(_sample_torrent())

    assert result == [
        TorrentFile(Path("Rel/a.mkv"), 10),
        TorrentFile(Path("Rel/b.nfo"), 0),
    ]
    api.torrents_files.assert_called_once_with(torrent_hash="a" * 40)


def test_tr_lookup_error_returns_none() -> None:
    rpc = MagicMock()
    rpc.get_torrent.side_effect = RuntimeError

    assert _make_transmission_client(rpc).get_torrent_files(_sample_torrent()) is None


def test_tr_missing_torrent_returns_none() -> None:
    rpc = MagicMock()
    rpc.get_torrent.return_value = None

    assert _make_transmission_client(rpc).get_torrent_files(_sample_torrent()) is None


def test_tr_get_files_error_returns_none() -> None:
    torrent = MagicMock()
    torrent.get_files.side_effect = RuntimeError
    rpc = MagicMock()
    rpc.get_torrent.return_value = torrent

    assert _make_transmission_client(rpc).get_torrent_files(_sample_torrent()) is None


def test_tr_empty_list_returns_none() -> None:
    torrent = MagicMock()
    torrent.get_files.return_value = []
    rpc = MagicMock()
    rpc.get_torrent.return_value = torrent

    assert _make_transmission_client(rpc).get_torrent_files(_sample_torrent()) is None


def test_tr_only_nameless_entries_returns_none() -> None:
    torrent = MagicMock()
    torrent.get_files.return_value = [SimpleNamespace(name="", size=1)]
    rpc = MagicMock()
    rpc.get_torrent.return_value = torrent

    assert _make_transmission_client(rpc).get_torrent_files(_sample_torrent()) is None


def test_tr_files_are_mapped() -> None:
    torrent = MagicMock()
    torrent.get_files.return_value = [
        SimpleNamespace(name="Rel/a.mkv", size=10),
        SimpleNamespace(name="Rel/b.nfo", size=None),
    ]
    rpc = MagicMock()
    rpc.get_torrent.return_value = torrent

    assert _make_transmission_client(rpc).get_torrent_files(_sample_torrent()) == [
        TorrentFile(Path("Rel/a.mkv"), 10),
        TorrentFile(Path("Rel/b.nfo"), 0),
    ]


def _native_client(handle: object | None) -> NativeDownloadClient:
    client = object.__new__(NativeDownloadClient)
    client._get_handle_by_hash = MagicMock(return_value=handle)
    return client


def _native_handle(*, num_files: int = 2) -> MagicMock:
    handle = MagicMock()
    handle.status.return_value = SimpleNamespace(has_metadata=True)
    handle.torrent_file.return_value.layout.return_value.num_files.return_value = (
        num_files
    )
    handle.torrent_file.return_value.layout.return_value.file_path.side_effect = (
        lambda i: ["Rel/a.mkv", "Rel/b.nfo"][i]
    )
    handle.torrent_file.return_value.layout.return_value.file_size.side_effect = (
        lambda i: [10, None][i]
    )
    return handle


def test_native_unknown_handle_returns_none() -> None:
    assert _native_client(None).get_torrent_files(_sample_torrent()) is None


def test_native_status_error_returns_none() -> None:
    handle = _native_handle()
    handle.status.side_effect = RuntimeError

    assert _native_client(handle).get_torrent_files(_sample_torrent()) is None


def test_native_no_metadata_returns_none() -> None:
    handle = _native_handle()
    handle.status.return_value = SimpleNamespace(has_metadata=False)

    assert _native_client(handle).get_torrent_files(_sample_torrent()) is None


def test_native_torrent_file_error_returns_none() -> None:
    handle = _native_handle()
    handle.torrent_file.side_effect = RuntimeError

    assert _native_client(handle).get_torrent_files(_sample_torrent()) is None


def test_native_torrent_file_none_returns_none() -> None:
    handle = _native_handle()
    handle.torrent_file.return_value = None

    assert _native_client(handle).get_torrent_files(_sample_torrent()) is None


def test_native_layout_error_returns_none() -> None:
    handle = _native_handle()
    handle.torrent_file.return_value.layout.side_effect = RuntimeError

    assert _native_client(handle).get_torrent_files(_sample_torrent()) is None


def test_native_files_are_mapped() -> None:
    result = _native_client(_native_handle()).get_torrent_files(_sample_torrent())

    assert result == [
        TorrentFile(Path("Rel/a.mkv"), 10),
        TorrentFile(Path("Rel/b.nfo"), 0),
    ]


def test_native_zero_files_returns_none() -> None:
    result = _native_client(_native_handle(num_files=0)).get_torrent_files(
        _sample_torrent()
    )

    assert result is None
