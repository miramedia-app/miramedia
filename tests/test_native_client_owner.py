"""Only one process can run the native torrent session."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from miramedia.folder_lock import FolderLockState, try_folder_lock
from miramedia.torrents.backends import native
from miramedia.torrents.backends.native import NativeDownloadClient


def test_client_starts_only_while_no_other_process_runs_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = SimpleNamespace(
        misc=SimpleNamespace(torrent_directory=tmp_path),
        torrents=SimpleNamespace(
            native=SimpleNamespace(
                listen_port_start=6881, max_download_rate=0, max_upload_rate=0
            )
        ),
    )
    session = MagicMock()
    monkeypatch.setattr(native, "MiraMediaConfig", lambda: config)
    monkeypatch.setattr(native.libtorrent, "session", session)
    monkeypatch.setattr(NativeDownloadClient, "_instance", None)
    resume = tmp_path / ".resume_data"
    resume.mkdir()
    _, other_process = try_folder_lock(resume)
    assert other_process is not None

    with pytest.raises(RuntimeError, match="Another MiraMedia process"):
        NativeDownloadClient()
    session.assert_not_called()
    assert NativeDownloadClient.running() is None

    os.close(other_process)
    client = NativeDownloadClient()
    assert NativeDownloadClient.running() is client
    assert try_folder_lock(resume)[0] is FolderLockState.busy

    # The settings page can change the port while the session runs.
    config.torrents.native.listen_port_start = 7000
    config.torrents.native.max_upload_rate = 2
    assert NativeDownloadClient() is client
    applied = session.return_value.apply_settings.call_args.args[0]
    assert applied["listen_interfaces"] == "0.0.0.0:7000"
    assert applied["upload_rate_limit"] == 2048

    session.return_value.get_torrents.return_value = []
    NativeDownloadClient.stop()
    session.return_value.pause.assert_called_once()
    assert NativeDownloadClient.running() is None
    state, lock = try_folder_lock(resume)
    assert state is FolderLockState.held
    assert lock is not None
    os.close(lock)
