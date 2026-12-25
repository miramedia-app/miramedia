"""Hardened imports ignore-torrent: session release, best-effort delete, queue prune."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from miramedia.exceptions import DownloadClientUnavailableError
from miramedia.imports.schemas import IgnoreRequest
from miramedia.imports.service import ImportsService

_RELEASE_PATCH = "miramedia.database.release_session_before_external_io"


@pytest.fixture(autouse=True)
def _mock_release_session() -> None:
    with patch(_RELEASE_PATCH, new_callable=AsyncMock):
        yield


def _service() -> ImportsService:
    repository = MagicMock()
    repository.db.execute = AsyncMock(return_value=MagicMock())
    repository.db.scalar = AsyncMock(return_value=1)
    repository.db.commit = AsyncMock()
    torrent_service = MagicMock()
    torrent_service.torrent_repository.get_torrent_by_id = AsyncMock()
    torrent_service.remove_download = AsyncMock()
    return ImportsService(
        repository=repository,
        torrent_service=torrent_service,
        show_service=MagicMock(),
        movie_service=MagicMock(),
    )


def _queue_rows_deleted(service: ImportsService) -> bool:
    return any(
        str(call.args[0]).startswith("DELETE FROM import_queue_item")
        for call in service.repository.db.execute.await_args_list
    )


@pytest.mark.anyio
async def test_ignore_torrent_releases_session_before_remove() -> None:
    call_order: list[str] = []

    async def _release(_db: object) -> None:
        call_order.append("release")

    async def _remove(_torrent: object, **_kwargs: object) -> None:
        call_order.append("remove")

    service = _service()
    torrent_id = uuid.uuid4()
    torrent = MagicMock(id=torrent_id)
    service.torrent_service.torrent_repository.get_torrent_by_id.return_value = torrent
    service.torrent_service.remove_download.side_effect = _remove

    with patch(_RELEASE_PATCH, side_effect=_release):
        result = await service.ignore(
            IgnoreRequest(kind="torrent", id=str(torrent_id), delete_files=False)
        )

    assert result.ok
    assert call_order == ["release", "remove"]


@pytest.mark.anyio
async def test_a_download_that_the_client_keeps_stays_in_the_queue() -> None:
    service = _service()
    torrent_id = uuid.uuid4()
    torrent = MagicMock(id=torrent_id)
    service.torrent_service.torrent_repository.get_torrent_by_id.return_value = torrent
    service.torrent_service.remove_download.side_effect = (
        DownloadClientUnavailableError("client down")
    )

    with pytest.raises(DownloadClientUnavailableError):
        await service.ignore(
            IgnoreRequest(kind="torrent", id=str(torrent_id), delete_files=True)
        )

    assert not _queue_rows_deleted(service)
