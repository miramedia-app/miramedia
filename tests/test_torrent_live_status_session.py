"""Regression: live torrent-status fan-out releases the DB session first."""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from miramedia.torrents.manager import DownloadManager
from miramedia.torrents.schemas import Quality, TorrentStatus
from miramedia.torrents.schemas import Torrent as TorrentSchema
from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository


def _run(coro):
    return asyncio.run(coro)


def test_fetch_live_torrent_statuses_releases_session_before_rpc(
    monkeypatch,
) -> None:
    torrent = TorrentSchema(
        id=uuid.uuid4(),
        status=TorrentStatus.downloading,
        title="Active",
        quality=Quality.hd,
        hash="a" * 40,
        usenet=False,
    )
    repo = FakeTorrentRepository()
    repo.torrents[torrent.id] = torrent
    repo.db = MagicMock()
    dm = MagicMock(spec=DownloadManager)
    dm._torrent_client = MagicMock()
    svc = TorrentService(torrent_repository=repo, download_manager=dm)  # type: ignore[arg-type]

    order: list[str] = []

    async def _release(_db: object) -> None:
        order.append("release")

    def _get_status(_torrent: TorrentSchema) -> tuple:
        order.append("get_torrent_status")
        return TorrentStatus.downloading, 1.0, 0, 0, 0

    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io",
        _release,
    )
    dm.get_torrent_status = _get_status

    result = _run(svc._fetch_live_torrent_statuses([torrent]))

    assert [t.id for t in result] == [torrent.id]
    assert order.index("release") < order.index("get_torrent_status")


def test_fetch_live_torrent_statuses_skips_release_when_empty(monkeypatch) -> None:
    release = AsyncMock()
    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io",
        release,
    )
    repo = FakeTorrentRepository()
    svc = TorrentService(torrent_repository=repo)  # type: ignore[arg-type]

    assert _run(svc._fetch_live_torrent_statuses([])) == []
    release.assert_not_awaited()


def _service_with_live_status(
    stored: TorrentStatus, live: TorrentStatus
) -> tuple[TorrentService, FakeTorrentRepository, TorrentSchema]:
    torrent = TorrentSchema(
        id=uuid.uuid4(),
        status=stored,
        title="Active",
        quality=Quality.hd,
        hash="b" * 40,
        usenet=False,
    )
    repo = FakeTorrentRepository()
    saved: list[TorrentStatus] = []

    async def _save(*, torrent: TorrentSchema) -> TorrentSchema:
        saved.append(torrent.status)
        return torrent

    repo.save_torrent = _save  # type: ignore[method-assign]
    repo.saved_statuses = saved  # type: ignore[attr-defined]
    dm = MagicMock(spec=DownloadManager)
    dm.get_torrent_status.return_value = (live, 1.0, 0, 0, 0)
    svc = TorrentService(torrent_repository=repo, download_manager=dm)  # type: ignore[arg-type]
    return svc, repo, torrent


def test_status_read_shows_finished_but_leaves_the_stored_state_active() -> None:
    svc, repo, torrent = _service_with_live_status(
        TorrentStatus.downloading, TorrentStatus.finished
    )

    result = _run(svc.get_torrent_status(torrent))

    assert result.status == TorrentStatus.finished
    assert repo.saved_statuses == [TorrentStatus.downloading]  # type: ignore[attr-defined]


def test_status_read_keeps_a_finished_row_finished() -> None:
    svc, repo, torrent = _service_with_live_status(
        TorrentStatus.finished, TorrentStatus.finished
    )

    _run(svc.get_torrent_status(torrent))

    assert repo.saved_statuses == [TorrentStatus.finished]  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "action",
    ["get_torrent_status", "cancel_download", "pause_download", "resume_download"],
)
def test_each_client_call_releases_the_session_first(monkeypatch, action: str) -> None:
    service, _repo, torrent = _service_with_live_status(
        TorrentStatus.downloading, TorrentStatus.downloading
    )
    order: list[str] = []

    async def _release(_db: object) -> None:
        order.append("release")

    def _client_call(*_args: object) -> tuple:
        order.append("client")
        return TorrentStatus.downloading, 1.0, 0, 0, 0

    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io", _release
    )
    for name in ("get_torrent_status", "remove_torrent", "pause_torrent"):
        setattr(service.download_manager, name, _client_call)
    service.download_manager.resume_torrent = _client_call
    _run(getattr(service, action)(torrent))
    assert order[:2] == ["release", "client"]
