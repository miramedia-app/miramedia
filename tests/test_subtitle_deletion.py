"""DB-free regression tests for subtitle file deletion safety."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from miramedia.exceptions import NotFoundError
from miramedia.movies.schemas import MovieId
from miramedia.naming import episode_file_stem_candidates, movie_file_stem_candidates
from miramedia.shows.schemas import EpisodeId
from miramedia.subtitles.service import SubtitleService
from miramedia.torrents.quality_naming import NameParts
from miramedia.torrents.schemas import Quality

_SHOW = SimpleNamespace(
    name="Breaking Bad",
    year=2008,
    external_id="tt0903747",
    metadata_provider="imdb",
    imdb_id="tt0903747",
    subtitle_languages=None,
)

_MOVIE = SimpleNamespace(
    name="The Dark Knight",
    year=2008,
    external_id="tt0468569",
    metadata_provider="imdb",
    imdb_id="tt0468569",
    subtitle_languages=None,
)

_MOVIE_STEM = movie_file_stem_candidates(_MOVIE, Quality.unknown, NameParts())[0]


def _movie_service(tmp_path: Path) -> MagicMock:
    svc = MagicMock()
    svc.get_movie_by_id = AsyncMock(return_value=_MOVIE)
    svc.get_movie_root_path = MagicMock(return_value=tmp_path)
    return svc


def _show_service(
    tmp_path: Path,
    *,
    season_number: int,
    episode_number: int,
) -> tuple[MagicMock, EpisodeId]:
    episode_id = EpisodeId(uuid.uuid4())
    season = SimpleNamespace(id=uuid.uuid4(), number=season_number)
    episode = SimpleNamespace(id=episode_id, number=episode_number)
    show_svc = MagicMock()
    show_svc.get_episode = AsyncMock(return_value=episode)
    show_svc.get_season_by_episode = AsyncMock(return_value=season)
    show_svc.show_repository.get_show_by_season_id = AsyncMock(return_value=_SHOW)
    show_svc.get_root_season_directory = MagicMock(return_value=tmp_path)
    return show_svc, episode_id


def _svc(
    *,
    movie_service: MagicMock | None = None,
    show_service: MagicMock | None = None,
) -> SubtitleService:
    return SubtitleService(
        show_service=show_service,
        movie_service=movie_service,
    )


def test_movie_deletes_matching_subtitle(tmp_path: Path) -> None:
    name = f"{_MOVIE_STEM}.en.srt"
    path = tmp_path / name
    path.write_text("subs")
    svc = _svc(movie_service=_movie_service(tmp_path))

    asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), name))

    assert not path.exists()


def test_movie_second_delete_is_not_found(tmp_path: Path) -> None:
    name = f"{_MOVIE_STEM}.en.srt"
    path = tmp_path / name
    path.write_text("subs")
    svc = _svc(movie_service=_movie_service(tmp_path))
    movie_id = MovieId(uuid.uuid4())

    asyncio.run(svc.delete_movie_subtitle_file(movie_id, name))
    with pytest.raises(NotFoundError):
        asyncio.run(svc.delete_movie_subtitle_file(movie_id, name))

    assert not path.exists()


def test_movie_rejects_video_basename(tmp_path: Path) -> None:
    video = tmp_path / f"{_MOVIE_STEM}.mkv"
    video.write_bytes(b"video")
    svc = _svc(movie_service=_movie_service(tmp_path))

    with pytest.raises(NotFoundError):
        asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), video.name))

    assert video.read_bytes() == b"video"


def test_movie_rejects_unsupported_text_file(tmp_path: Path) -> None:
    text = tmp_path / f"{_MOVIE_STEM}.en.txt"
    text.write_text("nope")
    svc = _svc(movie_service=_movie_service(tmp_path))

    with pytest.raises(NotFoundError):
        asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), text.name))

    assert text.read_text() == "nope"


def test_movie_rejects_subtitle_for_distinct_stem(tmp_path: Path) -> None:
    other = tmp_path / "Totally Different Title (1999).en.srt"
    other.write_text("other")
    svc = _svc(movie_service=_movie_service(tmp_path))

    with pytest.raises(NotFoundError):
        asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), other.name))

    assert other.read_text() == "other"


def test_movie_rejects_empty_and_dot_basenames(tmp_path: Path) -> None:
    marker = tmp_path / f"{_MOVIE_STEM}.en.srt"
    marker.write_text("keep")
    svc = _svc(movie_service=_movie_service(tmp_path))
    movie_id = MovieId(uuid.uuid4())

    for bad in ("", ".", ".."):
        with pytest.raises(NotFoundError):
            asyncio.run(svc.delete_movie_subtitle_file(movie_id, bad))

    assert marker.read_text() == "keep"


def test_movie_rejects_path_traversal(tmp_path: Path) -> None:
    outside = tmp_path.parent / "escaped.en.srt"
    outside.write_text("outside")
    svc = _svc(movie_service=_movie_service(tmp_path))

    with pytest.raises(NotFoundError):
        asyncio.run(
            svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), "../escaped.en.srt")
        )

    assert outside.read_text() == "outside"


def test_movie_rejects_directory_with_subtitle_suffix(tmp_path: Path) -> None:
    name = f"{_MOVIE_STEM}.en.srt"
    dir_path = tmp_path / name
    dir_path.mkdir()
    svc = _svc(movie_service=_movie_service(tmp_path))

    with pytest.raises(NotFoundError):
        asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), name))

    assert dir_path.is_dir()


def test_movie_rejects_symlink_and_preserves_target(tmp_path: Path) -> None:
    external = tmp_path.parent / "external_sub.srt"
    external.write_text("keep")
    link_name = f"{_MOVIE_STEM}.en.srt"
    link = tmp_path / link_name
    link.symlink_to(external)
    svc = _svc(movie_service=_movie_service(tmp_path))

    with pytest.raises(NotFoundError):
        asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), link_name))

    assert link.is_symlink()
    assert external.read_text() == "keep"


def test_movie_deletes_uppercase_subtitle_extension(tmp_path: Path) -> None:
    name = f"{_MOVIE_STEM}.EN.SRT"
    path = tmp_path / name
    path.write_text("subs")
    svc = _svc(movie_service=_movie_service(tmp_path))

    asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), name))

    assert not path.exists()


def test_movie_deletes_quality_variant_subtitle(tmp_path: Path) -> None:
    name = f"{_MOVIE_STEM} - 1080p.en.srt"
    path = tmp_path / name
    path.write_text("subs")
    svc = _svc(movie_service=_movie_service(tmp_path))

    asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), name))

    assert not path.exists()


def test_episode_deletes_matching_subtitle(tmp_path: Path) -> None:
    show_svc, episode_id = _show_service(tmp_path, season_number=1, episode_number=5)
    stem = episode_file_stem_candidates(
        _SHOW,
        season_number=1,
        episode_number=5,
        quality=Quality.unknown,
        parts=NameParts(),
    )[0]
    name = f"{stem}.en.srt"
    path = tmp_path / name
    path.write_text("subs")
    svc = _svc(show_service=show_svc)

    asyncio.run(svc.delete_episode_subtitle_file(episode_id, name))

    assert not path.exists()


def test_episode_rejects_video_basename(tmp_path: Path) -> None:
    show_svc, episode_id = _show_service(tmp_path, season_number=1, episode_number=5)
    stem = episode_file_stem_candidates(
        _SHOW,
        season_number=1,
        episode_number=5,
        quality=Quality.unknown,
        parts=NameParts(),
    )[0]
    video = tmp_path / f"{stem}.mkv"
    video.write_bytes(b"video")
    svc = _svc(show_service=show_svc)

    with pytest.raises(NotFoundError):
        asyncio.run(svc.delete_episode_subtitle_file(episode_id, video.name))

    assert video.read_bytes() == b"video"


def test_episode_rejects_subtitle_for_other_episode_in_season(tmp_path: Path) -> None:
    show_svc, episode_id = _show_service(tmp_path, season_number=1, episode_number=10)
    other_stem = episode_file_stem_candidates(
        _SHOW,
        season_number=1,
        episode_number=5,
        quality=Quality.unknown,
        parts=NameParts(),
    )[0]
    other = tmp_path / f"{other_stem}.en.srt"
    other.write_text("e05")
    svc = _svc(show_service=show_svc)

    with pytest.raises(NotFoundError):
        asyncio.run(svc.delete_episode_subtitle_file(episode_id, other.name))

    assert other.read_text() == "e05"


def test_episode_ten_does_not_own_the_files_of_episode_one_hundred(
    tmp_path: Path,
) -> None:
    show_svc, episode_id = _show_service(tmp_path, season_number=1, episode_number=10)
    stem_e10 = episode_file_stem_candidates(
        _SHOW,
        season_number=1,
        episode_number=10,
        quality=Quality.unknown,
        parts=NameParts(),
    )[0]
    other = tmp_path / f"{stem_e10}0.en.srt"
    other.write_text("e100")
    svc = _svc(show_service=show_svc)

    assert asyncio.run(svc.get_episode_subtitle_files(episode_id)) == []
    with pytest.raises(NotFoundError):
        asyncio.run(svc.delete_episode_subtitle_file(episode_id, other.name))

    assert other.exists()


def test_release_session_before_filesystem_work(tmp_path: Path) -> None:
    name = f"{_MOVIE_STEM}.en.srt"
    (tmp_path / name).write_text("subs")
    svc = _svc(movie_service=_movie_service(tmp_path))
    order: list[str] = []

    async def track_release() -> None:
        order.append("release")

    svc._release_sessions = track_release  # type: ignore[method-assign]

    real_to_thread = asyncio.to_thread

    async def track_to_thread(fn, /, *args, **kwargs):
        order.append("thread")
        return await real_to_thread(fn, *args, **kwargs)

    with patch("miramedia.subtitles.service.asyncio.to_thread", track_to_thread):
        asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), name))

    assert order == ["release", "thread", "thread"]


def test_permission_error_propagates_from_unlink(tmp_path: Path) -> None:
    name = f"{_MOVIE_STEM}.en.srt"
    path = tmp_path / name
    path.write_text("subs")
    svc = _svc(movie_service=_movie_service(tmp_path))

    original_unlink = Path.unlink

    def failing_unlink(self: Path, *args, **kwargs):
        if self == path:
            msg = "denied"
            raise PermissionError(msg)
        return original_unlink(self, *args, **kwargs)

    with patch.object(Path, "unlink", failing_unlink):
        with pytest.raises(PermissionError, match="denied"):
            asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), name))

    assert path.exists()


def test_unlink_race_gives_not_found(tmp_path: Path) -> None:
    name = f"{_MOVIE_STEM}.en.srt"
    path = tmp_path / name
    path.write_text("subs")
    other = tmp_path / f"{_MOVIE_STEM}.es.srt"
    other.write_text("keep")
    svc = _svc(movie_service=_movie_service(tmp_path))

    original_unlink = Path.unlink

    def race_unlink(self: Path, *args, **kwargs):
        if self == path:
            msg = name
            raise FileNotFoundError(msg)
        return original_unlink(self, *args, **kwargs)

    with patch.object(Path, "unlink", race_unlink), pytest.raises(NotFoundError):
        asyncio.run(svc.delete_movie_subtitle_file(MovieId(uuid.uuid4()), name))

    assert path.read_text() == "subs"
    assert other.read_text() == "keep"
