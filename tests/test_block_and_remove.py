"""DB-free tests for the automatic torrent eviction contract."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from miramedia.torrents.service import TorrentService
from tests.fakes.repositories import FakeTorrentRepository, make_torrent


def _run(*, fail: set[str] = frozenset(), session_available: bool = True):
    calls: list[str] = []

    def _step(name: str) -> AsyncMock:
        async def _impl(*_args: object, **_kwargs: object) -> None:
            calls.append(name)
            if name in fail:
                raise RuntimeError(name)

        return AsyncMock(side_effect=_impl)

    torrent_repo = MagicMock()
    torrent_repo.add_blocked_hash = _step("block")
    torrent_repo.delete_torrent = _step("delete_row")
    show_repo = MagicMock()
    show_repo.remove_episode_files_by_torrent_id = _step("episode_files")
    movie_repo = MagicMock()
    movie_repo.remove_movie_files_by_torrent_id = _step("movie_files")
    db = MagicMock()
    db.commit = _step("commit")
    db.close = _step("close")
    db.rollback = _step("rollback")

    manager = MagicMock()

    def _remove(_torrent: object, _delete_data: bool) -> None:
        calls.append("client_remove")
        if "client_remove" in fail:
            message = "client_remove"
            raise RuntimeError(message)

    manager.remove_torrent = MagicMock(side_effect=_remove)
    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=db)
    session_cm.__aexit__ = AsyncMock(return_value=None)
    bus = MagicMock()
    svc = TorrentService(
        torrent_repository=FakeTorrentRepository(),  # type: ignore[arg-type]
        download_manager=manager,  # type: ignore[arg-type]
    )
    torrent = make_torrent()
    session = (
        patch("miramedia.database.SessionLocalBackground", return_value=session_cm)
        if session_available
        else patch("miramedia.database.SessionLocalBackground", None)
    )
    with (
        session,
        patch(
            "miramedia.torrents.screening.TorrentRepository", return_value=torrent_repo
        ),
        patch("miramedia.shows.repository.ShowRepository", return_value=show_repo),
        patch("miramedia.movies.repository.MovieRepository", return_value=movie_repo),
        patch("miramedia.torrents.screening.get_event_bus", return_value=bus),
        patch("miramedia.notifications.service.notify_administrators", AsyncMock()),
    ):
        asyncio.run(svc._block_and_remove(torrent, reason="no_meaningful_video"))
    return calls, torrent, torrent_repo, show_repo, movie_repo, manager, bus


def test_harness_runs() -> None:
    _run()


def test_steps_run_in_order() -> None:
    calls, *_ = _run()
    assert calls == [
        "block",
        "episode_files",
        "movie_files",
        "commit",
        "close",
        "client_remove",
        "delete_row",
        "commit",
    ]


def test_block_receives_hash_title_reason() -> None:
    _, torrent, torrent_repo, *_ = _run()
    torrent_repo.add_blocked_hash.assert_awaited_once_with(
        torrent.hash, title=torrent.title, reason="no_meaningful_video"
    )


def test_client_removal_deletes_data() -> None:
    _, torrent, _, _, _, manager, *_ = _run()
    manager.remove_torrent.assert_called_once_with(torrent, True)


def test_linked_rows_and_torrent_row_use_torrent_id() -> None:
    _, torrent, torrent_repo, show_repo, movie_repo, *_ = _run()
    show_repo.remove_episode_files_by_torrent_id.assert_awaited_once_with(torrent.id)
    movie_repo.remove_movie_files_by_torrent_id.assert_awaited_once_with(torrent.id)
    torrent_repo.delete_torrent.assert_awaited_once_with(torrent_id=torrent.id)


def test_publishes_torrent_deleted_event() -> None:
    _, torrent, _, _, _, _, bus = _run()
    events = [call.args[0] for call in bus.publish.call_args_list]
    assert any(
        event.type == "torrent.deleted" and event.data == {"id": str(torrent.id)}
        for event in events
    )


@pytest.mark.parametrize(
    "failing",
    ["block", "episode_files", "movie_files", "client_remove", "delete_row", "commit"],
)
def test_each_failing_step_does_not_stop_later_steps(failing: str) -> None:
    calls, _, _, _, _, _, bus = _run(fail={failing})
    expected = [
        "block",
        "episode_files",
        "movie_files",
        "commit",
        "close",
        "client_remove",
        "delete_row",
        "commit",
    ]
    if failing == "commit":
        expected.insert(4, "rollback")
    assert calls == expected
    assert bus.publish.call_count == 2


def test_no_background_session_is_a_noop() -> None:
    calls, _, _, _, _, manager, bus = _run(session_available=False)
    assert calls == []
    manager.remove_torrent.assert_not_called()
    bus.publish.assert_not_called()


def _run_with_session(*, client_fails: bool = False) -> list[str]:
    events: list[str] = []

    class FakeSession:
        async def commit(self) -> None:
            events.append("commit")

        async def close(self) -> None:
            events.append("close")

        async def rollback(self) -> None:
            events.append("rollback")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

    class Manager:
        def remove_torrent(self, _torrent: object, _delete_data: bool) -> None:
            events.append("client_remove")
            if client_fails:
                message = "client removal failed"
                raise RuntimeError(message)

    torrent_repo = MagicMock()

    async def delete_torrent(*_args: object, **_kwargs: object) -> None:
        events.append("delete_row")

    torrent_repo.add_blocked_hash = AsyncMock()
    torrent_repo.delete_torrent = AsyncMock(side_effect=delete_torrent)
    show_repo = MagicMock()
    show_repo.remove_episode_files_by_torrent_id = AsyncMock()
    movie_repo = MagicMock()
    movie_repo.remove_movie_files_by_torrent_id = AsyncMock()
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(
            "miramedia.database.SessionLocalBackground", lambda: FakeSession()
        )
        monkeypatch.setattr(
            "miramedia.torrents.screening.TorrentRepository", lambda _db: torrent_repo
        )
        monkeypatch.setattr(
            "miramedia.shows.repository.ShowRepository", lambda _db: show_repo
        )
        monkeypatch.setattr(
            "miramedia.movies.repository.MovieRepository", lambda _db: movie_repo
        )
        monkeypatch.setattr("miramedia.torrents.screening.get_event_bus", MagicMock())
        svc = TorrentService(
            torrent_repository=FakeTorrentRepository(),  # type: ignore[arg-type]
            download_manager=Manager(),  # type: ignore[arg-type]
        )
        asyncio.run(svc._block_and_remove(make_torrent(), reason="no_meaningful_video"))
    finally:
        monkeypatch.undo()
    return events


def test_session_is_released_before_client_removal() -> None:
    events = _run_with_session()
    client_remove = events.index("client_remove")
    assert "commit" in events[:client_remove]
    assert "close" in events[:client_remove]


def test_final_delete_and_commit_follow_client_removal() -> None:
    events = _run_with_session()
    remove_index = events.index("client_remove")
    delete_index = events.index("delete_row")
    assert remove_index < delete_index
    assert events.index("commit", delete_index) > delete_index


def test_client_removal_failure_still_deletes_row_and_commits() -> None:
    events = _run_with_session(client_fails=True)
    remove_index = events.index("client_remove")
    delete_index = events.index("delete_row")
    assert remove_index < delete_index
    assert events.index("commit", delete_index) > delete_index
