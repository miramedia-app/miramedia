"""Tests for blocking source-directory resolution used by the imports queue."""

import asyncio
import threading
from pathlib import Path
from unittest.mock import AsyncMock

from miramedia.torrents.schemas import ImportProgress, ImportStatusEntry, TorrentStatus
from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository, make_torrent


def test_resolve_source_dirs_keeps_resolving_after_a_path_error(monkeypatch) -> None:
    import miramedia.torrents.paths as paths

    good = make_torrent(title="Good")
    bad = make_torrent(title="Bad")

    def resolve(torrent):
        if torrent.title == "Bad":
            message = "missing"
            raise OSError(message)
        return Path("/completed") / torrent.title

    monkeypatch.setattr(paths, "get_torrent_filepath", resolve)
    result = TorrentService._resolve_source_dirs([good, bad])

    assert result[good.id] == "/completed/Good"
    assert result[bad.id] == ""


def test_resolve_source_dirs_returns_resolved_paths(monkeypatch) -> None:
    import miramedia.torrents.paths as paths

    torrent = make_torrent(title="Finished")
    monkeypatch.setattr(
        paths, "get_torrent_filepath", lambda _torrent: Path("/completed/Finished")
    )

    assert TorrentService._resolve_source_dirs([torrent]) == {
        torrent.id: "/completed/Finished"
    }


def _batch_service(torrents):
    repo = FakeTorrentRepository()
    repo.torrents = {torrent.id: torrent for torrent in torrents}
    repo.movie_files = {torrent.id: [object()] for torrent in torrents}
    service = TorrentService(repo)
    service._prefetch_import_status_data = AsyncMock(
        return_value=(
            {},
            {torrent.id: [object()] for torrent in torrents},
            {},
            {},
            {},
        )
    )
    service._fetch_live_torrent_statuses = AsyncMock(side_effect=lambda items: items)
    service._compose_import_status_entry = lambda torrent, **kwargs: ImportStatusEntry(
        torrent_id=torrent.id,
        torrent_title=torrent.title,
        torrent_status=torrent.status,
        source_dir=kwargs["source_dir"],
        progress=ImportProgress(),
        files=[],
    )
    return service


def test_batch_resolves_paths_once_off_loop_and_passes_results(monkeypatch) -> None:
    import miramedia.database as database
    import miramedia.torrents.paths as paths
    import miramedia.torrents.service as service_module

    torrents = [make_torrent(title=f"Finished {i}") for i in range(3)]
    service = _batch_service(torrents)
    on_main_thread = []
    monkeypatch.setattr(
        paths,
        "get_torrent_filepath",
        lambda torrent: (
            on_main_thread.append(threading.current_thread() is threading.main_thread())
            or Path("/completed") / torrent.title
        ),
    )
    release = AsyncMock()
    monkeypatch.setattr(database, "release_session_before_external_io", release)
    real_to_thread = asyncio.to_thread
    calls = []

    async def to_thread_spy(func, *args, **kwargs):
        calls.append((func, args))
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(service_module.asyncio, "to_thread", to_thread_spy)
    entries = asyncio.run(service.build_all_import_status_entries())

    assert len(calls) == 1
    assert calls[0][0] is TorrentService._resolve_source_dirs
    assert calls[0][1] == (torrents,)
    assert on_main_thread == [False, False, False]
    release.assert_awaited_once_with(service.torrent_repository.db)
    assert [entry.source_dir for entry in entries] == [
        str(Path("/completed") / torrent.title) for torrent in torrents
    ]


def test_batch_skips_filesystem_work_when_no_torrent_is_ready(monkeypatch) -> None:
    import miramedia.torrents.paths as paths
    import miramedia.torrents.service as service_module

    torrent = make_torrent(title="Still downloading").model_copy(
        update={"status": TorrentStatus.downloading}
    )
    service = _batch_service([torrent])
    calls = []
    monkeypatch.setattr(paths, "get_torrent_filepath", lambda item: calls.append(item))
    resolved = []
    original = service_module.asyncio.to_thread

    async def to_thread_spy(func, *args, **kwargs):
        resolved.append(func)
        return await original(func, *args, **kwargs)

    monkeypatch.setattr(service_module.asyncio, "to_thread", to_thread_spy)
    entries = asyncio.run(service.build_all_import_status_entries())

    assert entries == []
    assert resolved == []
    assert calls == []


def test_single_entry_releases_session_before_resolving_source_dir(monkeypatch) -> None:
    import miramedia.torrents.paths as paths

    class Session:
        def __init__(self) -> None:
            self.events = []

        async def commit(self) -> None:
            self.events.append("commit")

        async def close(self) -> None:
            self.events.append("close")

    torrent = make_torrent(title="Single finished")
    service = _batch_service([torrent])
    session = Session()
    service.torrent_repository.db = session

    def resolve_source_dir(_torrent):
        session.events.append("filesystem")
        return Path("/completed/Single finished")

    monkeypatch.setattr(paths, "get_torrent_filepath", resolve_source_dir)
    entry = asyncio.run(service._build_import_status_entry(torrent))

    assert session.events == ["commit", "close", "filesystem"]
    assert entry.source_dir == "/completed/Single finished"
