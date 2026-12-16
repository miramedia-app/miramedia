"""Title delete must release the DB session before filesystem work."""

from __future__ import annotations

import asyncio
import shutil
import types
from pathlib import Path
from typing import Literal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from miramedia.config import NamingConfig
from miramedia.movies.schemas import Movie, MovieId
from miramedia.shows.schemas import Show, ShowId
from miramedia.torrents.schemas import TorrentId
from tests.fakes import build_movie_service, build_show_service, run_async
from tests.fakes.repositories import (
    FakeMovieRepository,
    FakeShowRepository,
    make_movie,
    make_show,
    make_torrent,
)

MediaKind = Literal["show", "movie"]


class _TrackingSession:
    """Simulates an implicit BEGIN opened by the torrent snapshot query."""

    def __init__(self) -> None:
        self.transaction_open = False
        self.commit_count = 0
        self.close_count = 0

    async def commit(self) -> None:
        self.commit_count += 1
        self.transaction_open = False

    async def rollback(self) -> None:
        self.transaction_open = False

    async def close(self) -> None:
        self.close_count += 1
        self.transaction_open = False


def _config_stub(tmp_path: Path, _kind: MediaKind) -> types.SimpleNamespace:
    show_root = tmp_path / "shows"
    movie_root = tmp_path / "movies"
    show_root.mkdir()
    movie_root.mkdir()
    misc = types.SimpleNamespace(
        show_directory=show_root,
        movie_directory=movie_root,
        show_libraries=(),
        movie_libraries=(),
        naming=NamingConfig(),
    )
    return types.SimpleNamespace(misc=misc)


def _patch_config(
    monkeypatch: pytest.MonkeyPatch, config: types.SimpleNamespace, kind: MediaKind
) -> None:
    if kind == "show":
        monkeypatch.setattr("miramedia.shows.service.MiraMediaConfig", lambda: config)
    else:
        monkeypatch.setattr("miramedia.movies.service.MiraMediaConfig", lambda: config)
    monkeypatch.setattr("miramedia.naming.MiraMediaConfig", lambda: config)


def _wire_repo(kind: MediaKind, media: Show | Movie) -> tuple[object, _TrackingSession]:
    session = _TrackingSession()
    if kind == "show":
        repo = FakeShowRepository()
        repo.add_show(media)

        async def get_torrents_by_show_id(*, show_id: ShowId):
            session.transaction_open = True
            return list(repo.torrents_by_show.get(show_id, []))

        async def delete_show(show_id: ShowId) -> None:
            repo.shows.pop(show_id, None)

        repo.get_torrents_by_show_id = get_torrents_by_show_id  # type: ignore[method-assign]
        repo.delete_show = delete_show  # type: ignore[attr-defined]
    else:
        repo = FakeMovieRepository()
        repo.add_movie(media)

        async def get_torrents_by_movie_id(*, movie_id: MovieId):
            session.transaction_open = True
            return list(repo.torrents_by_movie.get(movie_id, []))

        async def delete_movie(movie_id: MovieId) -> None:
            repo.movies.pop(movie_id, None)

        repo.get_torrents_by_movie_id = get_torrents_by_movie_id  # type: ignore[method-assign]
        repo.delete_movie = delete_movie  # type: ignore[attr-defined]

    repo.db = session
    return repo, session


def _build_svc(kind: MediaKind, repo: object):
    if kind == "show":
        return build_show_service(show_repo=repo)  # type: ignore[arg-type]
    return build_movie_service(movie_repo=repo)  # type: ignore[arg-type]


def _media_root(svc, media: Show | Movie) -> Path:
    if isinstance(media, Show):
        return svc.get_root_show_directory(show=media)
    return svc.get_movie_root_path(movie=media)


def _delete(
    kind: MediaKind, svc, media: Show | Movie, *, delete_files_on_disk: bool
) -> None:
    if kind == "show":
        run_async(
            svc.delete_show(media, delete_files_on_disk=delete_files_on_disk)  # type: ignore[arg-type]
        )
    else:
        run_async(
            svc.delete_movie(media, delete_files_on_disk=delete_files_on_disk)  # type: ignore[arg-type]
        )


def _assert_transaction_idle_during_disk_work(
    monkeypatch: pytest.MonkeyPatch,
    session: _TrackingSession,
    *,
    kind: MediaKind,
) -> None:
    module = "miramedia.shows.service" if kind == "show" else "miramedia.movies.service"
    import importlib

    service_module = importlib.import_module(module)
    real_to_thread = asyncio.to_thread

    async def guarded_to_thread(func, *args, **kwargs):
        if func is shutil.rmtree:
            assert not session.transaction_open, (
                "DB transaction still open during recursive delete"
            )
        result = await real_to_thread(func, *args, **kwargs)
        if func is not shutil.rmtree and callable(func):
            name = getattr(func, "__name__", "")
            if name.startswith("_delete_"):
                assert not session.transaction_open, (
                    "DB transaction still open during title directory disk work"
                )
        return result

    monkeypatch.setattr(service_module.asyncio, "to_thread", guarded_to_thread)


@pytest.fixture(params=["show", "movie"])
def media_kind(request: pytest.FixtureRequest) -> MediaKind:
    return request.param


def test_disk_delete_off_skips_filesystem_and_still_deletes_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, media_kind: MediaKind
) -> None:
    config = _config_stub(tmp_path, media_kind)
    _patch_config(monkeypatch, config, media_kind)
    media = make_show() if media_kind == "show" else make_movie()
    repo, session = _wire_repo(media_kind, media)
    tid = TorrentId(uuid4())
    torrent = make_torrent().model_copy(update={"id": tid})
    if media_kind == "show":
        repo.torrents_by_show[media.id] = [torrent]
    else:
        repo.torrents_by_movie[media.id] = [torrent]

    svc, repo, _torrent_repo = _build_svc(media_kind, repo)
    cleanup = AsyncMock()
    svc.torrent_service.cleanup_torrent_if_orphaned = cleanup  # type: ignore[method-assign]

    root = _media_root(svc, media)
    root.mkdir(parents=True, exist_ok=True)
    (root / "keep.txt").write_text("data")

    _delete(media_kind, svc, media, delete_files_on_disk=False)

    assert (root / "keep.txt").exists()
    if media_kind == "show":
        assert media.id not in repo.shows
    else:
        assert media.id not in repo.movies
    cleanup.assert_awaited_once_with(tid)
    assert session.commit_count == 0


def test_missing_directory_deletes_row_without_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, media_kind: MediaKind
) -> None:
    config = _config_stub(tmp_path, media_kind)
    _patch_config(monkeypatch, config, media_kind)
    media = make_show() if media_kind == "show" else make_movie()
    repo, session = _wire_repo(media_kind, media)
    svc, repo, _ = _build_svc(media_kind, repo)
    svc.torrent_service.cleanup_torrent_if_orphaned = AsyncMock()  # type: ignore[method-assign]
    _assert_transaction_idle_during_disk_work(monkeypatch, session, kind=media_kind)

    _delete(media_kind, svc, media, delete_files_on_disk=True)

    if media_kind == "show":
        assert media.id not in repo.shows
    else:
        assert media.id not in repo.movies
    assert session.commit_count >= 1


def test_successful_disk_delete_removes_directory_and_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, media_kind: MediaKind
) -> None:
    config = _config_stub(tmp_path, media_kind)
    _patch_config(monkeypatch, config, media_kind)
    media = make_show() if media_kind == "show" else make_movie()
    repo, session = _wire_repo(media_kind, media)
    tid = TorrentId(uuid4())
    torrent = make_torrent().model_copy(update={"id": tid})
    if media_kind == "show":
        repo.torrents_by_show[media.id] = [torrent]
    else:
        repo.torrents_by_movie[media.id] = [torrent]

    svc, repo, _ = _build_svc(media_kind, repo)
    cleanup = AsyncMock()
    svc.torrent_service.cleanup_torrent_if_orphaned = cleanup  # type: ignore[method-assign]
    _assert_transaction_idle_during_disk_work(monkeypatch, session, kind=media_kind)

    root = _media_root(svc, media)
    root.mkdir(parents=True, exist_ok=True)
    (root / "episode.mkv").write_text("video")

    _delete(media_kind, svc, media, delete_files_on_disk=True)

    assert not root.exists()
    if media_kind == "show":
        assert media.id not in repo.shows
    else:
        assert media.id not in repo.movies
    cleanup.assert_awaited_once_with(tid)


def test_show_disk_oserror_propagates_and_skips_repository_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_stub(tmp_path, "show")
    _patch_config(monkeypatch, config, "show")
    media = make_show()
    repo, session = _wire_repo("show", media)
    svc, repo, _ = _build_svc("show", repo)
    svc.torrent_service.cleanup_torrent_if_orphaned = AsyncMock()  # type: ignore[method-assign]
    _assert_transaction_idle_during_disk_work(monkeypatch, session, kind="show")

    root = _media_root(svc, media)
    root.mkdir(parents=True, exist_ok=True)

    def _rmtree_fail(_path: Path, *_args: object, **_kwargs: object) -> None:
        msg = "permission denied"
        raise OSError(msg)

    monkeypatch.setattr("miramedia.shows.service.shutil.rmtree", _rmtree_fail)

    with pytest.raises(OSError, match="permission denied"):
        _delete("show", svc, media, delete_files_on_disk=True)

    assert media.id in repo.shows


def test_movie_disk_oserror_is_logged_and_repository_delete_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_stub(tmp_path, "movie")
    _patch_config(monkeypatch, config, "movie")
    media = make_movie()
    repo, session = _wire_repo("movie", media)
    tid = TorrentId(uuid4())
    repo.torrents_by_movie[media.id] = [make_torrent().model_copy(update={"id": tid})]
    svc, repo, _ = _build_svc("movie", repo)
    cleanup = AsyncMock()
    svc.torrent_service.cleanup_torrent_if_orphaned = cleanup  # type: ignore[method-assign]
    _assert_transaction_idle_during_disk_work(monkeypatch, session, kind="movie")

    root = _media_root(svc, media)
    root.mkdir(parents=True, exist_ok=True)

    def _rmtree_fail(_path: Path, *_args: object, **_kwargs: object) -> None:
        msg = "permission denied"
        raise OSError(msg)

    monkeypatch.setattr("miramedia.movies.service.shutil.rmtree", _rmtree_fail)

    _delete("movie", svc, media, delete_files_on_disk=True)

    assert media.id not in repo.movies
    assert root.exists()
    cleanup.assert_awaited_once_with(tid)


def test_release_clears_transaction_before_path_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, media_kind: MediaKind
) -> None:
    """Regression: torrent read opens a TX; disk probe must not run until release."""
    config = _config_stub(tmp_path, media_kind)
    _patch_config(monkeypatch, config, media_kind)
    media = make_show() if media_kind == "show" else make_movie()
    repo, session = _wire_repo(media_kind, media)
    svc, repo, _ = _build_svc(media_kind, repo)
    svc.torrent_service.cleanup_torrent_if_orphaned = AsyncMock()  # type: ignore[method-assign]

    root = _media_root(svc, media)
    root.mkdir(parents=True, exist_ok=True)
    probe_hits: list[bool] = []
    real_exists = Path.exists

    def exists_probe(self: Path) -> bool:
        if self == root:
            probe_hits.append(session.transaction_open)
        return real_exists(self)

    monkeypatch.setattr(Path, "exists", exists_probe)

    _delete(media_kind, svc, media, delete_files_on_disk=True)

    assert probe_hits, "expected a filesystem existence probe on the title directory"
    assert all(not tx_open for tx_open in probe_hits)
