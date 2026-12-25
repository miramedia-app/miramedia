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
    try:
        assert NativeDownloadClient.running() is client
        assert try_folder_lock(resume)[0] is FolderLockState.busy
    finally:
        client._release_resume_lock()
