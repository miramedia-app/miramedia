"""Unit tests for the SABnzbd download client backend."""

from __future__ import annotations

import asyncio
from typing import Any, NoReturn
from unittest.mock import AsyncMock, MagicMock

import httpx2
import pytest

from miramedia.exceptions import (
    DownloadClientUnavailableError,
    UnsafeTorrentTitleError,
)
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.backends.sabnzbd import SabnzbdDownloadClient
from miramedia.torrents.backends.sabnzbd_http import SabnzbdApiError, SabnzbdHttpClient
from miramedia.torrents.router import delete_torrent
from miramedia.torrents.schemas import Quality, Torrent, TorrentStatus
from miramedia.torrents.service import TorrentService
from tests.fakes.sabnzbd import form

NZO_ID = "SABnzbd_nzo_x"
API_URL = "http://localhost:8080/api"
TEST_API_KEY = "test-api-key"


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


def _make_torrent() -> Torrent:
    return Torrent(
        status=TorrentStatus.unknown,
        title="Example.Release",
        quality=Quality.hd,
        hash=NZO_ID,
        usenet=True,
    )


def _unexpected_mode(mode: str) -> NoReturn:
    msg = f"unexpected mode={mode!r}"
    raise AssertionError(msg)


def test_queue_hit_downloading() -> None:
    history_called = False

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal history_called
        mode = form(request)["mode"]
        if mode == "queue":
            return _json_response(
                {
                    "queue": {
                        "status": "Downloading",
                        "kbpersec": "100",
                        "slots": [
                            {
                                "nzo_id": NZO_ID,
                                "status": "Downloading",
                                "percentage": "42",
                            }
                        ],
                    }
                }
            )
        if mode == "history":
            history_called = True
            return _json_response({"history": {"slots": []}})
        _unexpected_mode(mode)

    backend = _make_backend(httpx2.MockTransport(handler))
    status, progress, num_peers, num_seeds, dl_speed = backend.get_torrent_status(
        _make_torrent()
    )

    assert status == TorrentStatus.downloading
    assert progress == 42.0
    assert num_peers == 0
    assert num_seeds == 0
    assert dl_speed == 102400
    assert history_called is False


def test_queue_hit_extracting() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        mode = form(request)["mode"]
        if mode == "queue":
            return _json_response(
                {
                    "queue": {
                        "status": "Downloading",
                        "kbpersec": "0",
                        "slots": [
                            {
                                "nzo_id": NZO_ID,
                                "status": "Extracting",
                                "percentage": "99",
                            }
                        ],
                    }
                }
            )
        _unexpected_mode(mode)

    backend = _make_backend(httpx2.MockTransport(handler))
    status, progress, *_ = backend.get_torrent_status(_make_torrent())

    assert status == TorrentStatus.downloading
    assert progress == 99.0


def test_queue_miss_history_completed() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        mode = form(request)["mode"]
        if mode == "queue":
            return _json_response({"queue": {"status": "Idle", "slots": []}})
        if mode == "history":
            assert form(request)["nzo_ids"] == NZO_ID
            return _json_response(
                {"history": {"slots": [{"nzo_id": NZO_ID, "status": "Completed"}]}}
            )
        _unexpected_mode(mode)

    backend = _make_backend(httpx2.MockTransport(handler))
    status, progress, num_peers, num_seeds, dl_speed = backend.get_torrent_status(
        _make_torrent()
    )

    assert status == TorrentStatus.finished
    assert progress == 100.0
    assert num_peers == 0
    assert num_seeds == 0
    assert dl_speed == 0


def test_queue_miss_history_failed() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        mode = form(request)["mode"]
        if mode == "queue":
            return _json_response({"queue": {"status": "Idle", "slots": []}})
        if mode == "history":
            return _json_response(
                {"history": {"slots": [{"nzo_id": NZO_ID, "status": "Failed"}]}}
            )
        _unexpected_mode(mode)

    backend = _make_backend(httpx2.MockTransport(handler))
    status, progress, *_ = backend.get_torrent_status(_make_torrent())

    assert status == TorrentStatus.error
    assert progress == 0.0


def test_both_miss_returns_unknown() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        mode = form(request)["mode"]
        if mode == "queue":
            return _json_response({"queue": {"status": "Idle", "slots": []}})
        if mode == "history":
            return _json_response({"history": {"slots": []}})
        _unexpected_mode(mode)

    backend = _make_backend(httpx2.MockTransport(handler))
    status, progress, *_ = backend.get_torrent_status(_make_torrent())

    assert status == TorrentStatus.unknown
    assert progress == 0.0


def test_history_error_returns_unknown() -> None:
    connect_error = "connection refused"

    def handler(request: httpx2.Request) -> httpx2.Response:
        mode = form(request)["mode"]
        if mode == "queue":
            return _json_response({"queue": {"status": "Idle", "slots": []}})
        if mode == "history":
            raise httpx2.ConnectError(connect_error)
        _unexpected_mode(mode)

    backend = _make_backend(httpx2.MockTransport(handler))
    status, progress, *_ = backend.get_torrent_status(_make_torrent())

    assert status == TorrentStatus.unknown
    assert progress == 0.0


class _FakeSabnzbd:
    """The queue and history rules of SABnzbd that a delete depends on."""

    def __init__(
        self,
        *,
        queue: dict[str, str] | None = None,
        history: dict[str, str] | None = None,
    ) -> None:
        self.queue = queue or {}
        self.history = history or {}
        self.deletes: list[tuple[str, str, str]] = []
        self.added_names: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        params = form(request)
        mode = params["mode"]
        if mode == "addurl":
            self.added_names.append(params["nzbname"])
            self.queue[NZO_ID] = "Queued"
            return _json_response({"status": True, "nzo_ids": [NZO_ID]})
        if params.get("name") == "delete":
            nzo_id = params["value"]
            self.deletes.append((mode, nzo_id, params["del_files"]))
            if mode == "queue":
                removed = [nzo_id] if self.queue.pop(nzo_id, None) else []
                return _json_response({"status": bool(removed), "nzo_ids": removed})
            # SABnzbd answers "true" but keeps a job that it still processes.
            if self.history.get(nzo_id) in ("Completed", "Failed"):
                del self.history[nzo_id]
            return _json_response({"status": True})
        jobs = self.queue if mode == "queue" else self.history
        slots = [{"nzo_id": k, "status": v} for k, v in jobs.items()]
        return _json_response({mode: {"slots": slots}})


def _indexer_result(title: str) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url="https://example.test/nzb",
        flags=[],
        size=1,
        usenet=True,
        age=0,
        indexer="test",
    )


@pytest.mark.parametrize("title", ["../../etc/Example.Release", "..\\Example", ".."])
def test_add_refuses_title_that_is_not_one_path_component(title: str) -> None:
    server = _FakeSabnzbd()
    backend = _make_backend(httpx2.MockTransport(server))

    with pytest.raises(UnsafeTorrentTitleError):
        backend.download_torrent(_indexer_result(title))

    assert server.added_names == []


def test_add_sends_safe_job_name_and_keeps_display_title() -> None:
    server = _FakeSabnzbd()
    backend = _make_backend(httpx2.MockTransport(server))

    outcome = backend.download_torrent(_indexer_result("Example: Release 2024"))

    assert server.added_names == ["Example Release 2024"]
    assert outcome.torrent.title == "Example: Release 2024"


def test_remove_queued_job_leaves_history_alone() -> None:
    server = _FakeSabnzbd(queue={NZO_ID: "Downloading", "other": "Queued"})
    backend = _make_backend(httpx2.MockTransport(server))

    backend.remove_torrent(_make_torrent(), delete_data=True)

    assert server.queue == {"other": "Queued"}
    assert server.deletes == [("queue", NZO_ID, "1")]


@pytest.mark.parametrize("job_status", ["Completed", "Failed"])
@pytest.mark.parametrize(("delete_data", "del_files"), [(True, "1"), (False, "0")])
def test_remove_finished_job_deletes_it_from_history(
    job_status: str, delete_data: bool, del_files: str
) -> None:
    server = _FakeSabnzbd(history={NZO_ID: job_status, "other": "Completed"})
    backend = _make_backend(httpx2.MockTransport(server))

    backend.remove_torrent(_make_torrent(), delete_data=delete_data)

    assert server.history == {"other": "Completed"}
    assert server.deletes[-1] == ("history", NZO_ID, del_files)


def test_remove_job_that_is_already_gone_succeeds() -> None:
    server = _FakeSabnzbd(history={"other": "Completed"})
    backend = _make_backend(httpx2.MockTransport(server))

    backend.remove_torrent(_make_torrent(), delete_data=True)

    assert server.history == {"other": "Completed"}


def test_remove_job_in_post_processing_raises() -> None:
    server = _FakeSabnzbd(history={NZO_ID: "Extracting"})
    backend = _make_backend(httpx2.MockTransport(server))

    with pytest.raises(SabnzbdApiError, match="post-processing"):
        backend.remove_torrent(_make_torrent(), delete_data=True)


def test_delete_route_keeps_row_when_sabnzbd_refuses_delete() -> None:
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return _json_response({"status": False, "error": "API Key Incorrect"})

    backend = _make_backend(httpx2.MockTransport(handler))
    torrent = _make_torrent()

    repository = MagicMock(delete_torrent=AsyncMock())
    service = TorrentService(
        torrent_repository=repository,
        download_manager=MagicMock(remove_torrent=backend.remove_torrent),
    )
    repo = MagicMock(get_torrent_by_id=AsyncMock(return_value=torrent))

    with pytest.raises(DownloadClientUnavailableError):
        asyncio.run(delete_torrent(service=service, repo=repo, torrent_id=torrent.id))

    repository.delete_torrent.assert_not_awaited()


def test_status_ignores_queue_slot_of_another_job() -> None:
    server = _FakeSabnzbd(queue={"other": "Downloading"})
    backend = _make_backend(httpx2.MockTransport(server))

    assert backend.get_torrent_status(_make_torrent()) == (
        TorrentStatus.unknown,
        0.0,
        0,
        0,
        0,
    )
