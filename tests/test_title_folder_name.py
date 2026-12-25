"""The folder of a title stays the same after new metadata or a new template."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from miramedia.config import NamingConfig
from tests.fakes import build_movie_service, run_async
from tests.fakes.repositories import make_movie


@pytest.fixture
def config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SimpleNamespace:
    config = SimpleNamespace(
        misc=SimpleNamespace(
            movie_directory=tmp_path, movie_libraries=[], naming=NamingConfig()
        )
    )
    monkeypatch.setattr("miramedia.naming.MiraMediaConfig", lambda: config)
    monkeypatch.setattr("miramedia.movies.service.MiraMediaConfig", lambda: config)

    async def _release(_db: object) -> None: ...

    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io", _release
    )
    return config


def test_the_files_stay_reachable(config: SimpleNamespace, tmp_path: Path) -> None:
    service, repo, _ = build_movie_service()
    movie = make_movie(name="Nosferatu", year=1921)
    missing = make_movie(name="Metropolis", year=1927)
    repo.movies = {movie.id: movie, missing.id: missing}
    folder = service.get_root_media_directory(movie, write=True)
    folder.mkdir()

    run_async(service.store_folder_names())
    assert movie.folder_name == folder.name
    assert missing.folder_name is None

    movie.year = 1922
    config.misc.naming.movie_folder_format = "{title}"
    assert service.get_root_media_directory(movie) == folder
    assert service.get_root_media_directory(movie, write=True) == folder

    # The owner renamed the folder by hand to the name of the new template.
    renamed = folder.rename(tmp_path / "Nosferatu")
    assert service.get_root_media_directory(movie) == renamed
    assert service.get_root_media_directory(movie, write=True) == renamed


def test_a_template_with_a_bad_format_uses_the_default(config: SimpleNamespace) -> None:
    service, _, _ = build_movie_service()
    movie = make_movie(name="Nosferatu").model_copy(update={"year": None})
    default = service.get_root_media_directory(movie)
    for template in ("{title} {year:04d}", "{title.missing}"):
        config.misc.naming.movie_folder_format = template
        assert service.get_root_media_directory(movie) == default
