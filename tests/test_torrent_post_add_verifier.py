"""Characterization tests for TorrentService._verify_torrent_has_video_files.

Pins the post-add decoy verifier's destructive vs fail-open branches without
touching production code or requiring Postgres.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from miramedia.exceptions import NotFoundError
from miramedia.torrents.inspection import TorrentFile
from miramedia.torrents.schemas import TorrentStatus
from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository, make_torrent

_MIN_MEANINGFUL_BYTES = 50 * 1024 * 1024


class _ScriptedDownloadManager:
    """Sync fake whose ``get_torrent_files`` pops scripted responses per call."""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)

    def get_torrent_files(self, torrent: object) -> list[TorrentFile] | None:
        del torrent
        if not self._responses:
            return None
        item = self._responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class _AlwaysNoneDownloadManager:
    def get_torrent_files(self, torrent: object) -> None:
        del torrent


def _make_service(download_manager: object) -> TorrentService:
    torrent_repo = FakeTorrentRepository()
    return TorrentService(
        torrent_repository=torrent_repo,  # type: ignore[arg-type]
        download_manager=download_manager,  # type: ignore[arg-type]
    )


def _real_video_files() -> list[TorrentFile]:
    return [
        TorrentFile(
            path=Path("Movie.2020.1080p.mkv"),
            size=_MIN_MEANINGFUL_BYTES + 1,
        )
    ]


def _decoy_only_files() -> list[TorrentFile]:
    """Tiny non-sample video plus an exe — below the meaningful-size threshold."""
    return [
        TorrentFile(path=Path("setup.exe"), size=5_000_000),
        TorrentFile(path=Path("video.mkv"), size=1_000_000),
    ]


def test_harness_imports() -> None:
    svc = _make_service(_AlwaysNoneDownloadManager())
    assert svc.download_manager is not None


def test_real_video_present_skips_removal() -> None:
    svc = _make_service(_ScriptedDownloadManager([_real_video_files()]))
    block_mock = AsyncMock()
    with patch.object(TorrentService, "_block_and_remove", block_mock):
        asyncio.run(
            svc._verify_torrent_has_video_files(
                make_torrent(),
                timeout_seconds=0.2,
                poll_interval_seconds=0.01,
            )
        )
    block_mock.assert_not_called()


def test_decoy_only_payload_triggers_removal() -> None:
    svc = _make_service(_ScriptedDownloadManager([_decoy_only_files()]))
    block_mock = AsyncMock()
    with patch.object(TorrentService, "_block_and_remove", block_mock):
        asyncio.run(
            svc._verify_torrent_has_video_files(
                make_torrent(),
                timeout_seconds=0.2,
                poll_interval_seconds=0.01,
            )
        )
    block_mock.assert_awaited_once()
    _torrent, kwargs = block_mock.await_args
    assert kwargs == {"reason": "no_meaningful_video"}


def test_default_metadata_window_outlives_magnet_resolution() -> None:
    """Pin the window well clear of DHT metadata latency.

    The original 60s default expired before metadata arrived on every magnet
    seen in production, so this gate never once reached a verdict.
    """
    import inspect

    defaults = inspect.signature(
        TorrentService._verify_torrent_has_video_files
    ).parameters
    assert defaults["timeout_seconds"].default >= 600.0


class _PausingDownloadManager(_AlwaysNoneDownloadManager):
    def __init__(self) -> None:
        self.paused: list[object] = []

    def pause_torrent(self, torrent: object) -> None:
        self.paused.append(torrent)


@asynccontextmanager
async def _fake_session():
    yield AsyncMock()


def _time_out(status: TorrentStatus | None) -> tuple[int, list[Any], int]:
    """Let the verifier time out. Return the pauses, the saved rows, the messages."""
    manager = _PausingDownloadManager()
    repository = AsyncMock()
    torrent = make_torrent()
    if status is None:
        repository.get_torrent_by_id.side_effect = NotFoundError("gone")
    else:
        repository.get_torrent_by_id.return_value = torrent.model_copy(
            update={"status": status}
        )
    with (
        patch("miramedia.database.SessionLocalBackground", _fake_session),
        patch("miramedia.torrents.screening.TorrentRepository", lambda _db: repository),
        patch(
            "miramedia.notifications.manager.notification_manager.send_notification"
        ) as notify,
    ):
        asyncio.run(
            _make_service(manager)._verify_torrent_has_video_files(
                torrent, timeout_seconds=0.02, poll_interval_seconds=0.01
            )
        )
    saved = [
        call.kwargs.get("torrent") or call.args[0]
        for call in repository.save_torrent.await_args_list
    ]
    return len(manager.paused), saved, notify.call_count


def test_download_without_a_file_list_is_paused_and_reported() -> None:
    pauses, saved, messages = _time_out(TorrentStatus.downloading)

    assert pauses == 1
    assert [row.status for row in saved] == [TorrentStatus.paused]
    assert messages == 1


@pytest.mark.parametrize("status", [TorrentStatus.paused, TorrentStatus.finished, None])
def test_timeout_leaves_a_paused_finished_or_deleted_download(
    status: TorrentStatus | None,
) -> None:
    assert _time_out(status) == (0, [], 0)


def test_client_error_then_recovery_keeps_torrent() -> None:
    svc = _make_service(
        _ScriptedDownloadManager(
            [
                RuntimeError("client unavailable"),
                _real_video_files(),
            ]
        )
    )
    block_mock = AsyncMock()
    with patch.object(TorrentService, "_block_and_remove", block_mock):
        asyncio.run(
            svc._verify_torrent_has_video_files(
                make_torrent(),
                timeout_seconds=0.2,
                poll_interval_seconds=0.01,
            )
        )
    block_mock.assert_not_called()
