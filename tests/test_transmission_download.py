"""Regression tests for Transmission download_torrent (Plan 672)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.backends.transmission import TransmissionDownloadClient
from miramedia.torrents.models import Quality
from miramedia.torrents.schemas import Torrent, TorrentStatus

TEST_HASH = "0123456789abcdef0123456789abcdef01234567"
DEFAULT_MAGNET = f"magnet:?xt=urn:btih:{TEST_HASH}"


def _make_transmission_client(rpc: object) -> TransmissionDownloadClient:
    client = object.__new__(TransmissionDownloadClient)
    client._client = rpc
    return client


def _indexer(title: str, *, download_url: str | None = None) -> IndexerQueryResult:
    return IndexerQueryResult(
        title=title,
        download_url=download_url or DEFAULT_MAGNET,
        flags=[],
        size=0,
        usenet=False,
        age=0,
        indexer="test",
    )


def _transmission_status_stub(**overrides: object) -> SimpleNamespace:
    fields: dict[str, object] = {
        "status": "downloading",
        "progress": 12.34,
        "peers_connected": 2,
        "peers_sending_to_us": 1,
        "rate_download": 5000,
        "error": 0,
        "error_string": "",
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


class StatefulTransmissionRpc:
    """Fake RPC matching transmission-rpc: absent torrent raises KeyError."""

    def __init__(self, *, present: bool = False) -> None:
        self._present = present
        self._status = _transmission_status_stub()
        self.add_calls: list[tuple[str, str]] = []
        self._add_side_effect: BaseException | None = None
        self._lookup_side_effects: list[BaseException] = []
        self._call_count = 0
        self._errors_by_call: dict[int, BaseException] = {}

    def queue_lookup_error(self, exc: BaseException) -> None:
        self._lookup_side_effects.append(exc)

    def queue_lookup_error_on_call(self, call_number: int, exc: BaseException) -> None:
        self._errors_by_call[call_number] = exc

    def set_add_side_effect(self, exc: BaseException) -> None:
        self._add_side_effect = exc

    def get_torrent(self, torrent_id: str) -> SimpleNamespace:
        _ = torrent_id
        self._call_count += 1
        if err := self._errors_by_call.pop(self._call_count, None):
            raise err
        if self._lookup_side_effects:
            raise self._lookup_side_effects.pop(0)
        if not self._present:
            msg = "Torrent not found in result"
            raise KeyError(msg)
        return self._status

    def add_torrent(self, *, torrent: str, download_dir: str, **kwargs: object) -> None:
        _ = kwargs
        if self._add_side_effect is not None:
            raise self._add_side_effect
        self.add_calls.append((torrent, download_dir))
        self._present = True


def _fake_hash(*_args, **_kwargs):
    return TEST_HASH


@pytest.fixture
def torrent_roots(tmp_path, monkeypatch):
    completed = tmp_path / "completed"
    incomplete = tmp_path / "incomplete"
    completed.mkdir()
    incomplete.mkdir()

    def config():
        return SimpleNamespace(
            misc=SimpleNamespace(
                effective_completed_path=completed,
                incomplete_torrent_path=str(incomplete),
                torrent_directory=str(completed),
            ),
            torrents=SimpleNamespace(
                transmission=SimpleNamespace(
                    host="localhost",
                    port=9091,
                    username="",
                    password="",
                    https_enabled=False,
                    path="/transmission/rpc",
                ),
            ),
        )

    import miramedia.torrents.backends.transmission as transmission_backend

    monkeypatch.setattr(transmission_backend, "MiraMediaConfig", config)
    return SimpleNamespace(completed=completed, incomplete=incomplete, root=tmp_path)


def test_transmission_download_new_torrent_sets_created_in_client(
    torrent_roots, monkeypatch
) -> None:
    rpc = StatefulTransmissionRpc(present=False)

    def fake_hash(torrent, **_kwargs):
        _ = torrent
        return TEST_HASH

    monkeypatch.setattr(
        "miramedia.torrents.backends.transmission.get_torrent_hash",
        fake_hash,
    )
    client = _make_transmission_client(rpc)
    title = "New.Release.1080p"
    expected_dir = (torrent_roots.completed / title).resolve()

    result = client.download_torrent(_indexer(title))

    assert result.created_in_client is True
    assert result.torrent.hash == TEST_HASH
    assert result.torrent.title == title
    assert result.torrent.status == TorrentStatus.downloading
    assert rpc.add_calls == [(DEFAULT_MAGNET, str(expected_dir))]
    added_dir = rpc.add_calls[0][1]
    assert Path(added_dir).is_relative_to(torrent_roots.completed.resolve())


def test_transmission_download_existing_torrent_reused_without_add(
    torrent_roots, monkeypatch
) -> None:
    _ = torrent_roots
    rpc = StatefulTransmissionRpc(present=True)

    def fake_hash(torrent, **_kwargs):
        _ = torrent
        return TEST_HASH

    monkeypatch.setattr(
        "miramedia.torrents.backends.transmission.get_torrent_hash",
        fake_hash,
    )
    client = _make_transmission_client(rpc)

    result = client.download_torrent(_indexer("Existing.Release.1080p"))

    assert result.created_in_client is False
    assert result.torrent.hash == TEST_HASH
    assert rpc.add_calls == []


def test_transmission_download_lookup_failure_propagates_without_add(
    torrent_roots, monkeypatch
) -> None:
    _ = torrent_roots
    rpc = StatefulTransmissionRpc(present=False)
    rpc.queue_lookup_error(OSError("rpc down"))
    monkeypatch.setattr(
        "miramedia.torrents.backends.transmission.get_torrent_hash",
        _fake_hash,
    )
    client = _make_transmission_client(rpc)

    with pytest.raises(OSError, match="rpc down"):
        client.download_torrent(_indexer("Fail.Lookup.1080p"))

    assert rpc.add_calls == []


def test_transmission_download_add_failure_propagates(
    torrent_roots, monkeypatch
) -> None:
    _ = torrent_roots
    rpc = StatefulTransmissionRpc(present=False)
    rpc.set_add_side_effect(RuntimeError("add rejected"))
    monkeypatch.setattr(
        "miramedia.torrents.backends.transmission.get_torrent_hash",
        _fake_hash,
    )
    client = _make_transmission_client(rpc)

    with pytest.raises(RuntimeError, match="add rejected"):
        client.download_torrent(_indexer("Fail.Add.1080p"))

    assert rpc.add_calls == []


def test_transmission_download_add_keyerror_propagates(
    torrent_roots, monkeypatch
) -> None:
    _ = torrent_roots
    rpc = StatefulTransmissionRpc(present=False)
    rpc.set_add_side_effect(KeyError("duplicate id"))
    monkeypatch.setattr(
        "miramedia.torrents.backends.transmission.get_torrent_hash",
        _fake_hash,
    )
    client = _make_transmission_client(rpc)

    with pytest.raises(KeyError, match="duplicate id"):
        client.download_torrent(_indexer("Fail.Add.Key.1080p"))


def test_transmission_get_torrent_status_missing_returns_unknown() -> None:
    rpc = StatefulTransmissionRpc(present=False)
    client = _make_transmission_client(rpc)
    torrent = Torrent(
        status=TorrentStatus.unknown,
        title="Removed.Release.1080p",
        quality=Quality.unknown,
        hash=TEST_HASH,
    )

    result = client.get_torrent_status(torrent)

    assert result == (TorrentStatus.unknown, 0.0, 0, 0, 0)
    assert result[0] is not TorrentStatus.error


def _status_torrent(title: str = "Status.Check.1080p") -> Torrent:
    return Torrent(
        status=TorrentStatus.unknown,
        title=title,
        quality=Quality.unknown,
        hash=TEST_HASH,
    )


def test_transmission_get_torrent_status_transport_error_returns_error_tuple(
    torrent_roots, monkeypatch
) -> None:
    _ = torrent_roots
    rpc = StatefulTransmissionRpc(present=True)
    rpc.queue_lookup_error(OSError("rpc down"))
    client = _make_transmission_client(rpc)

    result = client.get_torrent_status(_status_torrent())

    assert result == (TorrentStatus.error, 0.0, 0, 0, 0)

    rpc_after_add = StatefulTransmissionRpc(present=False)
    rpc_after_add.queue_lookup_error_on_call(2, OSError("rpc down"))
    monkeypatch.setattr(
        "miramedia.torrents.backends.transmission.get_torrent_hash",
        _fake_hash,
    )
    client_after_add = _make_transmission_client(rpc_after_add)

    add_result = client_after_add.download_torrent(_indexer("Added.Then.Status.Fail"))

    assert add_result.created_in_client is True
    assert add_result.torrent.status == TorrentStatus.error
