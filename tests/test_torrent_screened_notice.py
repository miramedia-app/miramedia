"""DB-free tests for the automatic screening notice."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository, make_torrent


def _service() -> TorrentService:
    return TorrentService(
        torrent_repository=FakeTorrentRepository(),  # type: ignore[arg-type]
        download_manager=MagicMock(),  # type: ignore[arg-type]
    )


def test_notice_publishes_screened_event() -> None:
    svc = _service()
    torrent = make_torrent()
    bus = MagicMock()
    with patch("miramedia.torrents.screening.get_event_bus", return_value=bus):
        asyncio.run(svc._announce_screened(torrent, reason="no_meaningful_video"))

    bus.publish.assert_called_once()
    event = bus.publish.call_args.args[0]
    assert event.type == "torrent.screened"
    assert event.data == {
        "id": str(torrent.id),
        "title": torrent.title,
        "hash": torrent.hash,
        "reason": "no_meaningful_video",
    }


def test_notice_sends_one_notification() -> None:
    svc = _service()
    torrent = make_torrent()
    notification = MagicMock()
    with patch(
        "miramedia.notifications.manager.notification_manager.send_notification",
        notification,
    ):
        asyncio.run(svc._announce_screened(torrent, reason="no_meaningful_video"))

    notification.assert_called_once()
    title, message = notification.call_args.args
    assert title == "Download removed by screening"
    assert torrent.title in message
    assert "Blocked Releases" in message


def test_notice_survives_notification_failure() -> None:
    svc = _service()
    torrent = make_torrent()
    bus = MagicMock()
    notification = MagicMock(side_effect=RuntimeError("provider failure"))
    with (
        patch("miramedia.torrents.screening.get_event_bus", return_value=bus),
        patch(
            "miramedia.notifications.manager.notification_manager.send_notification",
            notification,
        ),
    ):
        asyncio.run(svc._announce_screened(torrent, reason="no_meaningful_video"))

    bus.publish.assert_called_once()
    notification.assert_called_once()


def test_block_and_remove_returns_early_without_notice_when_no_session(
    monkeypatch,
) -> None:
    monkeypatch.setattr("miramedia.database.SessionLocalBackground", None)
    svc = _service()
    notice = AsyncMock()
    with patch.object(TorrentService, "_announce_screened", notice):
        asyncio.run(svc._block_and_remove(make_torrent(), reason="no_meaningful_video"))
    notice.assert_not_awaited()
