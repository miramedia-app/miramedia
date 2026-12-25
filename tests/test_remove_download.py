"""A download row goes away only together with its client job."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from miramedia.exceptions import DownloadClientUnavailableError
from miramedia.torrents.manager import DownloadClientNotConfiguredError
from miramedia.torrents.schemas import TorrentStatus
from tests.fakes import build_torrent_service, run_async
from tests.fakes.repositories import make_torrent


def _service(manager: MagicMock):
    service, repo = build_torrent_service()
    service.download_manager = manager
    service.delete_torrent = AsyncMock()
    return service, repo


def test_the_row_stays_when_the_client_refuses() -> None:
    manager = MagicMock()
    service, _ = _service(manager)
    torrent = make_torrent()

    manager.remove_torrent.side_effect = RuntimeError("refused")
    with pytest.raises(DownloadClientUnavailableError, match="did not remove"):
        run_async(service.remove_download(torrent))
    service.delete_torrent.assert_not_awaited()

    # Without a client there is no job to remove.
    manager.remove_torrent.side_effect = DownloadClientNotConfiguredError("none")
    run_async(service.remove_download(torrent))
    service.delete_torrent.assert_awaited_once_with(torrent_id=torrent.id)


def test_a_retry_ends_the_pause_of_the_user() -> None:
    manager = MagicMock()
    manager.get_torrent_status.return_value = (TorrentStatus.downloading, 1.0, 0, 0, 0)
    service, repo = _service(manager)
    torrent = make_torrent()
    torrent.status = TorrentStatus.paused
    repo.torrents[torrent.id] = torrent
    assert (
        run_async(service.retry_download(torrent)).status is TorrentStatus.downloading
    )
