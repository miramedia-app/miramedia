from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from miramedia.imports.files import delete_files_matching_stems
from miramedia.movies.service import MovieService
from miramedia.shows.schemas import Episode, PublicShow
from miramedia.shows.service import ShowService

_strict_delete = partial(delete_files_matching_stems, strict=True)


def test_strict_movie_delete_enumeration_failure_keeps_repository_file_row(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia import database
    from miramedia.movies import service as movie_module

    file_id = uuid4()
    movie = SimpleNamespace(id=uuid4())
    row = SimpleNamespace(
        movie_id=movie.id, torrent_id=None, source_info_hash=None, quality=None
    )
    repository = SimpleNamespace(
        db=object(),
        get_movie_file_by_id=AsyncMock(return_value=row),
        delete_movie_file=AsyncMock(),
    )
    service = MovieService(repository, None, None, None)
    (tmp_path / "title.mkv").write_bytes(b"video")
    monkeypatch.setattr(service, "get_movie_root_path", lambda **_kwargs: tmp_path)
    monkeypatch.setattr(
        movie_module, "movie_file_stem_candidates", lambda *_args: ["title"]
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())
    real_iterdir = Path.iterdir

    def _iterdir(self: Path):
        if self == tmp_path:
            msg = "denied"
            raise PermissionError(msg)
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", _iterdir)

    with pytest.raises(PermissionError, match="denied"):
        asyncio.run(
            service.delete_movie_file(movie, file_id, remove_files=_strict_delete)
        )

    repository.delete_movie_file.assert_not_awaited()
    assert (tmp_path / "title.mkv").exists()


def test_native_prune_enumeration_failure_does_not_set_skipped(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia import database
    from miramedia.config import MiraMediaConfig
    from miramedia.movies import service as movie_module
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend
    from miramedia.prune.config import PruneConfig

    file_id = uuid4()
    media_id = uuid4()
    row = SimpleNamespace(
        movie_id=media_id, torrent_id=None, source_info_hash=None, quality=None
    )
    movie = SimpleNamespace(id=media_id)
    repository = SimpleNamespace(
        db=object(),
        get_movie_file_by_id=AsyncMock(return_value=row),
        delete_movie_file=AsyncMock(),
        update_movie_skipped=AsyncMock(),
    )
    movie_service = MovieService(repository, None, None, None)
    (tmp_path / "title.mkv").write_bytes(b"video")
    monkeypatch.setattr(
        movie_service, "get_movie_root_path", lambda **_kwargs: tmp_path
    )
    monkeypatch.setattr(
        movie_module, "movie_file_stem_candidates", lambda *_args: ["title"]
    )
    monkeypatch.setattr(movie_service, "get_movie_by_id", AsyncMock(return_value=movie))
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())
    real_iterdir = Path.iterdir

    def _iterdir(self: Path):
        if self == tmp_path:
            msg = "denied"
            raise PermissionError(msg)
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", _iterdir)

    candidate = SimpleNamespace(
        title="Film",
        kind="movie",
        media_id=media_id,
        file_ids=(file_id,),
        library="Default",
        volume_path=str(tmp_path),
    )

    @asynccontextmanager
    async def movie_context():
        yield movie_service

    monkeypatch.setattr(backends.native, "bg_movie_service", movie_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(return_value=[candidate]),
    )
    monkeypatch.setattr(
        backends.native, "_require_fresh_candidate", lambda *_args: candidate
    )
    backend = NativePruneBackend(
        MiraMediaConfig(
            prune=PruneConfig(
                enabled=True, apply=True, watched_days=30, expiry_enabled=True
            )
        )
    )

    with pytest.raises(PermissionError, match="denied"):
        asyncio.run(backend.apply(candidate))

    repository.delete_movie_file.assert_not_awaited()
    repository.update_movie_skipped.assert_not_awaited()
    assert (tmp_path / "title.mkv").exists()


def test_strict_movie_delete_failure_keeps_repository_file_row(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia import database
    from miramedia.movies import service as movie_module

    file_id = uuid4()
    movie = SimpleNamespace(id=uuid4())
    row = SimpleNamespace(
        movie_id=movie.id, torrent_id=None, source_info_hash=None, quality=None
    )
    repository = SimpleNamespace(
        db=object(),
        get_movie_file_by_id=AsyncMock(return_value=row),
        delete_movie_file=AsyncMock(),
    )
    service = MovieService(repository, None, None, None)
    monkeypatch.setattr(service, "get_movie_root_path", lambda **_kwargs: tmp_path)
    monkeypatch.setattr(
        movie_module, "movie_file_stem_candidates", lambda *_args: ["title"]
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    with pytest.raises(PermissionError, match="denied"):
        asyncio.run(
            service.delete_movie_file(movie, file_id, remove_files=_fail_unlink)
        )

    repository.delete_movie_file.assert_not_awaited()


def test_native_prune_propagates_strict_delete_failure_without_skipping(
    monkeypatch,
) -> None:
    from miramedia.config import MiraMediaConfig
    from miramedia.prune import backends
    from miramedia.prune.backends.native import NativePruneBackend
    from miramedia.prune.config import PruneConfig

    candidate = SimpleNamespace(
        title="Film",
        kind="movie",
        media_id=uuid4(),
        file_ids=(uuid4(),),
        library="Default",
        volume_path="/missing",
    )
    movie_service = SimpleNamespace(
        movie_repository=SimpleNamespace(db=object(), update_movie_skipped=AsyncMock()),
        get_movie_by_id=AsyncMock(return_value=SimpleNamespace(id=candidate.media_id)),
        delete_movie_file=AsyncMock(side_effect=PermissionError("denied")),
    )

    @asynccontextmanager
    async def movie_context():
        yield movie_service

    monkeypatch.setattr(backends.native, "bg_movie_service", movie_context)
    monkeypatch.setattr(
        backends.native.PruneRepository,
        "load_candidates",
        AsyncMock(return_value=[candidate]),
    )
    monkeypatch.setattr(
        backends.native, "_require_fresh_candidate", lambda *_args: candidate
    )
    backend = NativePruneBackend(
        MiraMediaConfig(
            prune=PruneConfig(
                enabled=True, apply=True, watched_days=30, expiry_enabled=True
            )
        )
    )

    with pytest.raises(PermissionError, match="denied"):
        asyncio.run(backend.apply(candidate))

    remove = movie_service.delete_movie_file.await_args.kwargs["remove_files"]
    assert remove.keywords == {"strict": True}
    movie_service.movie_repository.update_movie_skipped.assert_not_awaited()


def test_strict_episode_delete_failure_keeps_repository_file_row(
    tmp_path: Path, monkeypatch
) -> None:
    from miramedia import database
    from miramedia.shows import files as show_module

    file_id, episode_id, show_id = uuid4(), uuid4(), uuid4()
    row = SimpleNamespace(
        episode_id=episode_id,
        torrent_id=None,
        source_info_hash=None,
        quality=None,
    )
    repository = SimpleNamespace(
        db=object(),
        get_episode_file_by_id=AsyncMock(return_value=row),
        get_episode=AsyncMock(return_value=SimpleNamespace(number=1)),
        get_season_by_episode=AsyncMock(
            return_value=SimpleNamespace(id=uuid4(), number=1, show_id=show_id)
        ),
        get_show_by_season_id=AsyncMock(return_value=SimpleNamespace(id=show_id)),
        delete_episode_file=AsyncMock(),
    )
    service = ShowService(repository, None, None, None)
    monkeypatch.setattr(
        service, "get_root_season_directory", lambda **_kwargs: tmp_path
    )
    monkeypatch.setattr(
        show_module,
        "episode_file_stem_candidates",
        lambda *_args, **_kwargs: ["title"],
    )
    monkeypatch.setattr(database, "release_session_before_external_io", AsyncMock())

    with pytest.raises(PermissionError, match="denied"):
        asyncio.run(service.delete_episode_file(file_id, remove_files=_fail_unlink))

    repository.delete_episode_file.assert_not_awaited()


def test_only_show_schemas_expose_prune_exempt() -> None:
    assert "prune_exempt" in PublicShow.model_fields
    assert PublicShow.model_fields["prune_exempt"].default is False
    assert "prune_exempt" not in Episode.model_fields


def _fail_unlink(*_args, **_kwargs):
    message = "denied"
    raise PermissionError(message)
