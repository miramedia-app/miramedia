"""DB-free identity contract for SABnzbd jobs (add, store, poll, remove)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx2
import pytest

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.backends.sabnzbd import SabnzbdDownloadClient
from miramedia.torrents.backends.sabnzbd_http import SabnzbdHttpClient
from miramedia.torrents.schemas import Quality, Torrent, TorrentStatus
from miramedia.torrents.service import TorrentService
from tests.fakes.sabnzbd import form

API_URL = "http://localhost:8080/api"
TEST_API_KEY = "test-api-key"
LONG_NZO_ID = "SABnzbd_nzo_" + ("x" * 200)


def _json_response(payload: dict[str, Any]) -> httpx2.Response:
    request = httpx2.Request("GET", API_URL)
    return httpx2.Response(200, json=payload, request=request)


def _make_backend(handler: httpx2.MockTransport) -> SabnzbdDownloadClient:
    backend = SabnzbdDownloadClient.__new__(SabnzbdDownloadClient)
    backend.client = SabnzbdHttpClient(
        host="http://localhost",
        port=8080,
        api_key=TEST_API_KEY,
        base_path="/api",
        http_client=httpx2.Client(transport=handler),
    )
    return backend


def _indexer() -> IndexerQueryResult:
    return IndexerQueryResult(
        title="Example.Usenet",
        download_url="https://example.test/nzb",
        flags=[],
        size=1,
        usenet=True,
        age=0,
        indexer="test",
    )


def test_torrent_schema_rejects_empty_usenet_job_id() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        Torrent(
            status=TorrentStatus.unknown,
            title="x",
            quality=Quality.hd,
            hash="   ",
            usenet=True,
        )


def test_torrent_schema_requires_40_char_hash_for_bittorrent() -> None:
    with pytest.raises(ValueError, match="40 characters"):
        Torrent(
            status=TorrentStatus.unknown,
            title="x",
            quality=Quality.hd,
            hash="short",
            usenet=False,
        )


def test_usenet_job_id_is_no_deny_key() -> None:
    torrent = Torrent(
        status=TorrentStatus.unknown,
        title="x",
        quality=Quality.hd,
        hash=LONG_NZO_ID,
        usenet=True,
    )
    assert torrent.deny_key is None


@pytest.mark.parametrize(
    "reply", [{"status": False, "error": "Rejected"}, {"status": False, "nzo_ids": []}]
)
def test_explicit_refusal_without_a_job_is_a_definite_failure(reply) -> None:
    from miramedia.torrents.recovery import ClientRejectedError

    backend = _make_backend(
        httpx2.MockTransport(lambda _request: _json_response(reply))
    )
    with pytest.raises(ClientRejectedError):
        backend.download_torrent(_indexer())


def test_add_rejects_empty_nzo_id() -> None:
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return _json_response({"status": True, "nzo_ids": [""]})

    backend = _make_backend(httpx2.MockTransport(handler))
    with pytest.raises(RuntimeError, match="no nzo_id"):
        backend.download_torrent(_indexer())


def test_accepted_job_survives_a_failed_initial_poll() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if form(request)["mode"] == "addurl":
            return _json_response({"status": True, "nzo_ids": [LONG_NZO_ID]})
        raise TimeoutError

    backend = _make_backend(httpx2.MockTransport(handler))
    outcome = backend.download_torrent(_indexer())
    assert outcome.torrent.hash == LONG_NZO_ID
    assert outcome.torrent.status == TorrentStatus.unknown


def test_add_preserves_long_nzo_id_through_poll_and_remove() -> None:
    removed: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        mode = form(request)["mode"]
        if mode == "addurl":
            return _json_response({"status": True, "nzo_ids": [LONG_NZO_ID]})
        if mode == "queue" and form(request).get("name") == "delete":
            removed.append(form(request)["value"])
            return _json_response({"status": True})
        if mode == "queue":
            return _json_response(
                {
                    "queue": {
                        "status": "Downloading",
                        "kbpersec": "0",
                        "slots": [
                            {
                                "nzo_id": LONG_NZO_ID,
                                "status": "Downloading",
                                "percentage": "10",
                            }
                        ],
                    }
                }
            )
        if mode == "history":
            return _json_response({"history": {"slots": []}})
        msg = f"unexpected mode={mode!r}"
        raise AssertionError(msg)

    backend = _make_backend(httpx2.MockTransport(handler))
    outcome = backend.download_torrent(_indexer())
    assert outcome.torrent.hash == LONG_NZO_ID
    assert outcome.created_in_client is True

    status, progress, *_ = backend.get_torrent_status(outcome.torrent)
    assert status == TorrentStatus.downloading
    assert progress == 10.0

    backend.remove_torrent(outcome.torrent, delete_data=True)
    assert removed == [LONG_NZO_ID]


@pytest.mark.anyio
async def test_save_reply_lost_must_keep_the_client_job_for_reconciliation() -> None:
    indexer = _indexer()
    nzo_id = "SABnzbd_nzo_persist_fail"
    torrent = Torrent(
        status=TorrentStatus.unknown,
        title=indexer.title,
        quality=indexer.quality,
        hash=nzo_id,
        usenet=True,
    )

    download_manager = MagicMock()
    download_manager.download.return_value = MagicMock(
        torrent=torrent, created_in_client=True
    )
    removed: list[tuple[Torrent, bool]] = []
    download_manager.remove_torrent.side_effect = lambda t, delete_data=False: (
        removed.append((t, delete_data))
    )

    from uuid import uuid4

    from miramedia.torrents.recovery import AcquisitionOutcomeUnknownError
    from miramedia.torrents.schemas import MediaType
    from tests.fakes.acquisitions import MemoryAttempts

    repo = MagicMock()
    repo.acquisitions = MemoryAttempts()
    download_manager.client_identity.return_value = "test-client"
    repo.db = AsyncMock()
    repo.is_hash_blocked = AsyncMock(return_value=False)
    repo.save_torrent_outcome = AsyncMock(side_effect=RuntimeError("db down"))

    service = TorrentService.__new__(TorrentService)
    service.download_manager = download_manager
    service.torrent_repository = repo

    with pytest.raises(AcquisitionOutcomeUnknownError):
        await service.download(indexer, media_type=MediaType.movie, media_id=uuid4())

    assert not removed
    pending = next(iter(repo.acquisitions.rows.values()))
    assert pending.state == "outcome_unknown"
    assert pending.job_id == nzo_id
    assert pending.operation_key
