"""Characterization tests for move_media_library and refresh_metadata_with_fallback."""

from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from miramedia.config import NamingConfig
from miramedia.core.schemas import LibraryMoveResult
from miramedia.exceptions import BadRequestError, MetadataProviderUnavailableError
from miramedia.imports.files import import_file as real_import_file
from miramedia.media_service import MediaService
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show
from tests.fakes import build_movie_service, build_show_service, run_async
from tests.fakes.repositories import FakeShowRepository, make_movie, make_show

MediaKind = Literal["show", "movie"]

_PATH_GUARD_SEPARATE = MediaService._MOVE_ROOTS_SEPARATE_MSG
_PATH_GUARD_VERIFY = MediaService._MOVE_ROOTS_VERIFY_MSG


def _config_stub(tmp_path: Path, kind: MediaKind) -> SimpleNamespace:
    show_root = tmp_path / "shows"
    movie_root = tmp_path / "movies"
    secondary_root = tmp_path / "secondary"
    show_root.mkdir()
    movie_root.mkdir()
    secondary_root.mkdir()
    misc: dict[str, object] = {
        "show_directory": show_root,
        "movie_directory": movie_root,
        "naming": NamingConfig(),
    }
    if kind == "show":
        misc["show_libraries"] = [
            SimpleNamespace(name="Secondary", path=str(secondary_root)),
        ]
        misc["movie_libraries"] = []
    else:
        misc["show_libraries"] = []
        misc["movie_libraries"] = [
            SimpleNamespace(name="Secondary", path=str(secondary_root)),
        ]
    return SimpleNamespace(misc=SimpleNamespace(**misc))


def _patch_config(
    monkeypatch: pytest.MonkeyPatch, config: SimpleNamespace, kind: MediaKind
) -> None:
    if kind == "show":
        monkeypatch.setattr("miramedia.shows.service.MiraMediaConfig", lambda: config)
    else:
        monkeypatch.setattr("miramedia.movies.service.MiraMediaConfig", lambda: config)
    monkeypatch.setattr("miramedia.naming.MiraMediaConfig", lambda: config)


def _file_tree(root: Path) -> dict[str, int]:
    if not root.exists():
        return {}
    return {
        str(path.relative_to(root)): path.stat().st_size
        for path in root.rglob("*")
        if path.is_file()
    }


def _build_media_tree(svc, media: Show | Movie, files: dict[str, str]) -> Path:
    root = svc.get_root_media_directory(media)
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


def _secondary_library_path(config: SimpleNamespace) -> Path:
    if config.misc.show_libraries:
        return Path(config.misc.show_libraries[0].path)
    return Path(config.misc.movie_libraries[0].path)


def _primary_library_path(config: SimpleNamespace, kind: MediaKind) -> Path:
    if kind == "show":
        return Path(config.misc.show_directory)
    return Path(config.misc.movie_directory)


def _file_bytes(root: Path) -> dict[str, bytes]:
    if not root.exists():
        return {}
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def _case_insensitive_filesystem(root: Path) -> bool:
    probe = root / "CaseAliasProbe"
    probe.mkdir()
    return (root / "casealiasprobe").exists()


def _case_swapped_path(path: Path) -> Path:
    parts = list(path.parts)
    for index, part in enumerate(parts):
        if part and part != part.swapcase():
            swapped = part.swapcase()
            if index == 0:
                return Path(swapped)
            return Path(*parts[:index], swapped, *parts[index + 1 :])
    return path


def _configure_library_alias(
    config: SimpleNamespace, kind: MediaKind, alias_kind: str
) -> None:
    primary = _primary_library_path(config, kind)
    libraries = (
        config.misc.show_libraries if kind == "show" else config.misc.movie_libraries
    )
    secondary_path = Path(libraries[0].path)
    if alias_kind == "same_path":
        libraries[0].path = str(primary)
    elif alias_kind == "dotdot":
        nested = primary / "alias-nested"
        nested.mkdir(parents=True, exist_ok=True)
        libraries[0].path = str(nested / "..")
    elif alias_kind == "symlink":
        if secondary_path.is_dir():
            secondary_path.rmdir()
        secondary_path.symlink_to(primary, target_is_directory=True)
    else:
        msg = f"unknown alias kind {alias_kind!r}"
        raise ValueError(msg)


def _assert_path_guard_rejected(
    move_env,
    set_library: AsyncMock,
    *,
    library_before: str,
    source_root: Path,
    bytes_before: dict[str, bytes],
    forbidden_paths: list[Path],
) -> None:
    _kind, _svc, media, _config, _move_fn, _unknown = move_env
    assert media.library == library_before
    assert _file_bytes(source_root) == bytes_before
    for path in forbidden_paths:
        assert not path.exists()
    set_library.assert_not_awaited()


@pytest.fixture(params=["show", "movie"])
def move_env(request, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    kind: MediaKind = request.param
    config = _config_stub(tmp_path, kind)
    _patch_config(monkeypatch, config, kind)
    if kind == "show":
        media = make_show(name="Move Test", year=2020)
        show_repo = FakeShowRepository()
        show_repo.add_show(media)
        svc, _repo, _torrent_repo = build_show_service(show_repo=show_repo)
        show_repo.db = MagicMock()
        move_fn = svc.move_show_library
        unknown_library = "Unknown show library"
    else:
        media = make_movie(name="Move Test", year=2020)
        movie_repo = build_movie_service()[1]
        movie_repo.add_movie(media)
        svc, movie_repo, _torrent_repo = build_movie_service(movie_repo=movie_repo)
        movie_repo.db = MagicMock()
        move_fn = svc.move_movie_library
        unknown_library = "Unknown movie library"

    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io",
        AsyncMock(),
    )
    return kind, svc, media, config, move_fn, unknown_library


def test_move_media_library_happy_path_removes_source_and_updates_library(
    move_env,
) -> None:
    _kind, svc, media, config, move_fn, _unknown = move_env
    files = {
        "Season 01/episode1.mkv": "ep1",
        "Season 02/episode2.mkv": "ep2",
    }
    source_root = _build_media_tree(svc, media, files)
    source_snapshot = _file_tree(source_root)

    set_library = AsyncMock()
    with patch.object(svc, "_set_media_library", set_library):
        result = run_async(move_fn(media, "Secondary"))

    dest_path = _secondary_library_path(config) / source_root.name
    assert result.library_changed is True
    assert result.moved == 2
    assert not result.errors
    assert not source_root.exists()
    assert _file_tree(dest_path) == source_snapshot
    set_library.assert_awaited_once_with(media.id, "Secondary")


def test_move_media_library_link_failure_keeps_source_intact(
    move_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _kind, svc, media, config, move_fn, _unknown = move_env
    files = {
        "Season 01/episode1.mkv": "ep1",
        "Season 02/episode2.mkv": "ep2",
    }
    source_root = _build_media_tree(svc, media, files)
    source_snapshot = _file_tree(source_root)
    calls = 0

    def flaky_import(target_file: Path, source_file: Path, **kwargs: object) -> None:
        nonlocal calls
        calls += 1
        if calls >= 2:
            msg = "injected link failure"
            raise OSError(msg)
        real_import_file(target_file, source_file, **kwargs)

    monkeypatch.setattr("miramedia.media_service.import_file", flaky_import)
    set_library = AsyncMock()
    with patch.object(svc, "_set_media_library", set_library):
        result = run_async(move_fn(media, "Secondary"))

    dest_path = _secondary_library_path(config) / source_root.name
    # The linked files stay, so a second move continues with them.
    dest_snapshot = {
        "Season 01/episode1.mkv": source_snapshot["Season 01/episode1.mkv"],
    }

    assert result.library_changed is False
    assert result.errors
    assert _file_tree(source_root) == source_snapshot
    assert _file_tree(dest_path) == dest_snapshot
    set_library.assert_not_awaited()

    monkeypatch.setattr("miramedia.media_service.import_file", real_import_file)
    # Links need no space, so a full disk does not stop the second move.
    monkeypatch.setattr(
        "miramedia.imports.files.shutil.disk_usage", lambda _p: SimpleNamespace(free=0)
    )
    with patch.object(svc, "_set_media_library", set_library):
        second = run_async(move_fn(media, "Secondary"))

    assert second.library_changed is True
    assert second.errors == []
    assert _file_tree(dest_path) == source_snapshot
    assert not source_root.exists()


def test_move_media_library_never_replaces_another_file(move_env) -> None:
    _kind, svc, media, config, move_fn, _unknown = move_env
    source_root = _build_media_tree(svc, media, {"a.mkv": "source", "b.mkv": "b"})
    dest = _secondary_library_path(config) / source_root.name
    dest.mkdir(parents=True)
    (dest / "a.mkv").write_text("a file of another title")

    with patch.object(svc, "_set_media_library", AsyncMock()) as set_library:
        result = run_async(move_fn(media, "Secondary"))

    assert result.library_changed is False
    assert [error.split(":")[0] for error in result.errors] == ["a.mkv"]
    assert (dest / "a.mkv").read_text() == "a file of another title"
    assert (source_root / "a.mkv").read_text() == "source"
    set_library.assert_not_awaited()


def test_move_media_library_delete_source_false_retains_source(
    move_env,
) -> None:
    _kind, svc, media, config, move_fn, _unknown = move_env
    files = {"Season 01/episode1.mkv": "ep1"}
    source_root = _build_media_tree(svc, media, files)
    source_snapshot = _file_tree(source_root)

    with patch.object(svc, "_set_media_library", AsyncMock()):
        result = run_async(move_fn(media, "Secondary", delete_source=False))

    dest_root = _secondary_library_path(config) / source_root.name
    assert result.library_changed is True
    assert _file_tree(source_root) == source_snapshot
    assert _file_tree(dest_root) == source_snapshot


def test_move_media_library_missing_source_short_circuits(move_env) -> None:
    _kind, svc, media, _config, move_fn, _unknown = move_env
    source_root = svc.get_root_media_directory(media)
    assert not source_root.exists()

    set_library = AsyncMock()
    with patch.object(svc, "_set_media_library", set_library):
        result = run_async(move_fn(media, "Secondary"))

    assert result == LibraryMoveResult(
        moved=0, skipped=True, reason="source directory missing"
    )
    set_library.assert_awaited_once_with(media.id, "Secondary")


def _stat_with_ino(
    st: os.stat_result, *, st_ino: int, st_dev: int | None = None
) -> os.stat_result:
    return os.stat_result(
        (
            st.st_mode,
            st_ino,
            st_dev if st_dev is not None else st.st_dev,
            st.st_nlink,
            st.st_uid,
            st.st_gid,
            st.st_size,
            st.st_atime,
            st.st_mtime,
            st.st_ctime,
        )
    )


def _patch_library_roots_stat_zero_ino(
    monkeypatch: pytest.MonkeyPatch,
    config: SimpleNamespace,
    kind: MediaKind,
) -> None:
    primary = _primary_library_path(config, kind)
    secondary = _secondary_library_path(config)
    real_stat = Path.stat
    shared_dev: int | None = None

    def stat_zero_ino(self: Path, *args, **kwargs):
        nonlocal shared_dev
        result = real_stat(self, *args, **kwargs)
        resolved = self.resolve()
        if resolved in {primary.resolve(), secondary.resolve()}:
            if shared_dev is None:
                shared_dev = result.st_dev
            return _stat_with_ino(result, st_ino=0, st_dev=shared_dev)
        return result

    monkeypatch.setattr(Path, "stat", stat_zero_ino)


def _find_move_root_probes(root: Path) -> list[Path]:
    return [
        path
        for path in root.rglob("*")
        if path.is_file() and path.name.startswith(".miramedia-move-probe-")
    ]


def _install_logical_library_resolve(
    monkeypatch: pytest.MonkeyPatch,
    primary: Path,
    secondary: Path,
) -> None:
    """Keep bind-style distinct resolved paths for the same on-disk tree."""

    real_resolve = MediaService._resolve_move_root
    primary_text = os.fsdecode(primary)
    secondary_text = os.fsdecode(secondary)

    def resolve(path: Path) -> Path:
        on_disk = path.resolve()
        primary_root = primary.resolve()
        try:
            rel = on_disk.relative_to(primary_root)
        except ValueError:
            return real_resolve(path)
        path_text = os.fsdecode(path)
        if path_text == secondary_text or path_text.startswith(secondary_text + os.sep):
            return secondary.joinpath(*rel.parts)
        if path_text == primary_text or path_text.startswith(primary_text + os.sep):
            return primary.joinpath(*rel.parts)
        return on_disk

    monkeypatch.setattr(MediaService, "_resolve_move_root", resolve)


def _patch_stat_zero_ino_for_paths(
    monkeypatch: pytest.MonkeyPatch, paths: frozenset[Path]
) -> None:
    real_stat = Path.stat
    targets = {path.resolve() for path in paths}
    shared_dev: int | None = None

    def stat_zero_ino(self: Path, *args, **kwargs):
        nonlocal shared_dev
        result = real_stat(self, *args, **kwargs)
        if self.resolve() in targets:
            if shared_dev is None:
                shared_dev = result.st_dev
            return _stat_with_ino(result, st_ino=0, st_dev=shared_dev)
        return result

    monkeypatch.setattr(Path, "stat", stat_zero_ino)


def test_move_path_guard_missing_source_case_distinct_library_paths(
    move_env, tmp_path: Path
) -> None:
    kind, svc, media, config, move_fn, _unknown = move_env
    media_root = tmp_path / "media"
    primary = media_root / "Movies"
    secondary = media_root / "movies"
    media_root.mkdir()
    if kind == "show":
        config.misc.show_directory = primary
        config.misc.show_libraries[0].path = str(secondary)
    else:
        config.misc.movie_directory = primary
        config.misc.movie_libraries[0].path = str(secondary)

    source_root = svc.get_root_media_directory(media)
    dest_root = svc.get_root_media_directory(
        media.model_copy(update={"library": "Secondary"})
    )
    assert not source_root.exists()
    assert not dest_root.exists()
    assert source_root != dest_root

    set_library = AsyncMock()
    with patch.object(svc, "_set_media_library", set_library):
        result = run_async(move_fn(media, "Secondary"))

    assert result == LibraryMoveResult(
        moved=0, skipped=True, reason="source directory missing"
    )
    set_library.assert_awaited_once_with(media.id, "Secondary")


def test_move_path_guard_allows_move_when_stat_ino_zero(move_env) -> None:
    _kind, svc, media, config, move_fn, _unknown = move_env
    files = {"zero-ino-guard.mkv": "zero-ino-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    secondary = _secondary_library_path(config)
    dest_root = secondary / source_root.name
    real_stat = Path.stat
    shared_dev: int | None = None
    primary = _primary_library_path(config, _kind)

    def stat_zero_ino(self: Path, *args, **kwargs):
        nonlocal shared_dev
        result = real_stat(self, *args, **kwargs)
        resolved = self.resolve()
        if resolved in {primary.resolve(), secondary.resolve()}:
            if shared_dev is None:
                shared_dev = result.st_dev
            return _stat_with_ino(result, st_ino=0, st_dev=shared_dev)
        return result

    set_library = AsyncMock()
    with (
        patch.object(Path, "stat", stat_zero_ino),
        patch.object(svc, "_set_media_library", set_library),
    ):
        result = run_async(move_fn(media, "Secondary"))

    assert result.library_changed is True
    assert result.moved == 1
    assert _file_bytes(dest_root) == bytes_before
    set_library.assert_awaited_once_with(media.id, "Secondary")
    assert _find_move_root_probes(secondary.parent) == []


@pytest.mark.parametrize("delete_source", [True, False])
def test_move_path_guard_rejects_distinct_resolved_alias_when_stat_ino_zero(
    move_env,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    delete_source: bool,
) -> None:
    kind, svc, media, config, move_fn, _unknown = move_env
    _configure_library_alias(config, kind, "symlink")
    files = {"Season 01/episode1.mkv": "alias-ino-zero-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    library_before = media.library
    primary = _primary_library_path(config, kind)
    secondary = _secondary_library_path(config)
    dest_root = secondary / source_root.name
    assert dest_root.resolve() == source_root.resolve()

    _install_logical_library_resolve(monkeypatch, primary, secondary)
    assert MediaService._resolve_move_root(
        source_root
    ) != MediaService._resolve_move_root(dest_root)
    _patch_stat_zero_ino_for_paths(monkeypatch, frozenset({source_root, dest_root}))

    real_probe_get = MediaService._MoveRootProbe.get
    probe_ran = False

    def tracked_probe_get(self: MediaService._MoveRootProbe) -> str | None:
        nonlocal probe_ran
        probe_ran = True
        return real_probe_get(self)

    monkeypatch.setattr(MediaService._MoveRootProbe, "get", tracked_probe_get)
    set_library = AsyncMock()
    tripwire = RuntimeError("path_guard tripwire: copy must not run")
    with (
        patch.object(svc, "_set_media_library", set_library),
        patch.object(MediaService, "_link_tree", side_effect=tripwire),
        pytest.raises(ValueError, match=_PATH_GUARD_SEPARATE),
    ):
        run_async(move_fn(media, "Secondary", delete_source=delete_source))

    assert probe_ran
    _assert_path_guard_rejected(
        move_env,
        set_library,
        library_before=library_before,
        source_root=source_root,
        bytes_before=bytes_before,
        forbidden_paths=[],
    )
    assert _find_move_root_probes(tmp_path) == []

    monkeypatch.setattr(
        MediaService._MoveRootProbe,
        "get",
        lambda _self: None,
    )
    set_library_unverified = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library_unverified),
        patch.object(MediaService, "_link_tree", side_effect=tripwire),
        pytest.raises(ValueError, match=_PATH_GUARD_VERIFY),
    ):
        run_async(move_fn(media, "Secondary", delete_source=delete_source))
    set_library_unverified.assert_not_awaited()


def test_move_path_guard_reassigns_missing_source_when_probe_cannot_be_created(
    move_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    kind, svc, media, config, move_fn, _unknown = move_env
    source_root = svc.get_root_media_directory(media)
    assert not source_root.exists()
    _patch_library_roots_stat_zero_ino(monkeypatch, config, kind)
    real_open = os.open

    def open_wrapper(path, flags, mode=0o777, *, dir_fd=None):
        if ".miramedia-move-probe-" in os.fsdecode(path):
            msg = "read-only share"
            raise PermissionError(msg)
        if dir_fd is not None:
            return real_open(path, flags, mode, dir_fd=dir_fd)
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", open_wrapper)
    set_library = AsyncMock()
    with patch.object(svc, "_set_media_library", set_library):
        result = run_async(move_fn(media, "Secondary"))

    assert result.reason == "source directory missing"
    set_library.assert_awaited_once_with(media.id, "Secondary")
    assert _find_move_root_probes(tmp_path) == []


def test_move_path_guard_refuses_when_probe_cannot_be_created(
    move_env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _kind, svc, media, config, move_fn, _unknown = move_env
    files = {"probe-fallback.mkv": "probe-fallback-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    dest_root = _secondary_library_path(config) / source_root.name
    _patch_library_roots_stat_zero_ino(monkeypatch, config, _kind)
    real_open = os.open

    def open_wrapper(path, flags, mode=0o777, *, dir_fd=None):
        if ".miramedia-move-probe-" in os.fsdecode(path):
            msg = "read-only share"
            raise PermissionError(msg)
        if dir_fd is not None:
            return real_open(path, flags, mode, dir_fd=dir_fd)
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", open_wrapper)
    set_library = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library),
        pytest.raises(ValueError, match=_PATH_GUARD_VERIFY),
    ):
        run_async(move_fn(media, "Secondary"))

    assert _file_bytes(source_root) == bytes_before
    assert not dest_root.exists()
    set_library.assert_not_awaited()
    assert _find_move_root_probes(tmp_path) == []


def test_move_path_guard_missing_source_disjoint_library_parents(
    move_env, tmp_path: Path
) -> None:
    kind, svc, media, config, move_fn, _unknown = move_env
    media_root = tmp_path / "media"
    primary = media_root / "primary"
    secondary = media_root / "secondary"
    media_root.mkdir()
    primary.mkdir()
    secondary.mkdir()
    if kind == "show":
        config.misc.show_directory = primary
        config.misc.show_libraries[0].path = str(secondary)
    else:
        config.misc.movie_directory = primary
        config.misc.movie_libraries[0].path = str(secondary)

    source_root = svc.get_root_media_directory(media)
    dest_root = svc.get_root_media_directory(
        media.model_copy(update={"library": "Secondary"})
    )
    assert not source_root.exists()
    assert not dest_root.exists()
    assert source_root.parent != dest_root.parent

    set_library = AsyncMock()
    with patch.object(svc, "_set_media_library", set_library):
        result = run_async(move_fn(media, "Secondary"))

    assert result == LibraryMoveResult(
        moved=0, skipped=True, reason="source directory missing"
    )
    set_library.assert_awaited_once_with(media.id, "Secondary")


def test_move_path_guard_samefile_inspection_error(move_env) -> None:
    _kind, svc, media, _config, move_fn, _unknown = move_env
    source_root = svc.get_root_media_directory(media)
    assert not source_root.exists()
    library_before = media.library

    def boom(*_args: object) -> bool:
        msg = "injected samefile failure"
        raise PermissionError(msg)

    set_library = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library),
        patch.object(MediaService, "_move_root_samefile", side_effect=boom),
        pytest.raises(ValueError, match=_PATH_GUARD_VERIFY),
    ):
        run_async(move_fn(media, "Secondary"))

    assert media.library == library_before
    set_library.assert_not_awaited()


def test_move_media_library_unknown_library_raises_value_error(move_env) -> None:
    _kind, _svc, media, _config, move_fn, unknown_library = move_env
    with pytest.raises(ValueError, match=unknown_library):
        run_async(move_fn(media, "NoSuchLibrary"))


@pytest.mark.parametrize("delete_source", [True, False])
@pytest.mark.parametrize("alias_kind", ["same_path", "dotdot", "symlink"])
def test_move_path_guard_rejects_alias(
    move_env, delete_source: bool, alias_kind: str
) -> None:
    kind, svc, media, config, move_fn, _unknown = move_env
    _configure_library_alias(config, kind, alias_kind)
    files = {"Season 01/episode1.mkv": "alias-guard-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    library_before = media.library

    set_library = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library),
        pytest.raises(ValueError, match=_PATH_GUARD_SEPARATE),
    ):
        run_async(move_fn(media, "Secondary", delete_source=delete_source))

    _assert_path_guard_rejected(
        move_env,
        set_library,
        library_before=library_before,
        source_root=source_root,
        bytes_before=bytes_before,
        forbidden_paths=[],
    )


@pytest.mark.parametrize("delete_source", [True, False])
@pytest.mark.parametrize(
    "nesting", ["source_contains_target", "target_contains_source"]
)
def test_move_path_guard_rejects_nested_roots(
    move_env,
    delete_source: bool,
    nesting: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _kind, svc, media, _config, move_fn, _unknown = move_env
    files = {"nested-guard.mkv": "nested-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    library_before = media.library
    real_get = svc.get_root_media_directory

    if nesting == "source_contains_target":
        forbidden = source_root / "nested-target"

        def fake_get(m, *, write: bool = False):
            if m.library == "Secondary":
                return forbidden
            return real_get(m, write=write)

        forbidden_paths = [forbidden]
    else:
        outer = source_root.parent

        def fake_get(m, *, write: bool = False):
            if m.library == "Secondary":
                return outer
            return real_get(m, write=write)

        forbidden_paths = []

    monkeypatch.setattr(svc, "get_root_media_directory", fake_get)
    set_library = AsyncMock()
    tripwire = RuntimeError("path_guard tripwire: copy must not run")

    with (
        patch.object(svc, "_set_media_library", set_library),
        patch.object(MediaService, "_link_tree", side_effect=tripwire),
        pytest.raises(ValueError, match=_PATH_GUARD_SEPARATE),
    ):
        run_async(move_fn(media, "Secondary", delete_source=delete_source))

    _assert_path_guard_rejected(
        move_env,
        set_library,
        library_before=library_before,
        source_root=source_root,
        bytes_before=bytes_before,
        forbidden_paths=forbidden_paths,
    )


@pytest.mark.parametrize("delete_source", [True, False])
def test_move_path_guard_rejects_case_alias_nested(
    move_env,
    tmp_path: Path,
    delete_source: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not _case_insensitive_filesystem(tmp_path):
        pytest.skip("case-sensitive filesystem")
    _kind, svc, media, _config, move_fn, _unknown = move_env
    files = {"case-nested.mkv": "case-nested-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    library_before = media.library
    nested_target = _case_swapped_path(source_root) / "nested-target"
    real_get = svc.get_root_media_directory

    def fake_get(m, *, write: bool = False):
        if m.library == "Secondary":
            return nested_target
        return real_get(m, write=write)

    monkeypatch.setattr(svc, "get_root_media_directory", fake_get)
    set_library = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library),
        pytest.raises(ValueError, match=_PATH_GUARD_SEPARATE),
    ):
        run_async(move_fn(media, "Secondary", delete_source=delete_source))

    _assert_path_guard_rejected(
        move_env,
        set_library,
        library_before=library_before,
        source_root=source_root,
        bytes_before=bytes_before,
        forbidden_paths=[nested_target],
    )


def test_move_path_guard_rejects_same_inode(move_env) -> None:
    _kind, svc, media, config, move_fn, _unknown = move_env
    files = {"inode-guard.mkv": "inode-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    library_before = media.library
    dest_root = _secondary_library_path(config) / source_root.name
    dest_root.mkdir(parents=True, exist_ok=True)
    (dest_root / "other.mkv").write_bytes(b"other")

    set_library = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library),
        patch.object(
            MediaService,
            "_move_root_samefile",
            return_value=True,
        ),
        pytest.raises(ValueError, match=_PATH_GUARD_SEPARATE),
    ):
        run_async(move_fn(media, "Secondary"))

    _assert_path_guard_rejected(
        move_env,
        set_library,
        library_before=library_before,
        source_root=source_root,
        bytes_before=bytes_before,
        forbidden_paths=[],
    )
    assert _file_bytes(dest_root) == {"other.mkv": b"other"}


def test_move_path_guard_rejects_uninspectable_resolved_target(
    move_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _kind, svc, media, _config, move_fn, _unknown = move_env
    blocker = tmp_path / "CLAUDE.md"
    blocker.write_text("blocker")
    bad_target = tmp_path / "absent" / ".." / "CLAUDE.md" / "title"
    source_root = svc.get_root_media_directory(media)
    assert not source_root.exists()
    library_before = media.library
    real_get = svc.get_root_media_directory

    def fake_get(m, *, write: bool = False):
        if m.library == "Secondary":
            return bad_target
        return real_get(m, write=write)

    monkeypatch.setattr(svc, "get_root_media_directory", fake_get)
    set_library = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library),
        pytest.raises(ValueError, match=_PATH_GUARD_VERIFY),
    ):
        run_async(move_fn(media, "Secondary"))

    assert media.library == library_before
    assert not bad_target.exists()
    set_library.assert_not_awaited()


def test_move_path_guard_rejects_inspection_error(move_env, tmp_path: Path) -> None:
    _kind, svc, media, _config, move_fn, _unknown = move_env
    files = {"inspect-guard.mkv": "inspect-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    library_before = media.library

    def boom(_path: Path) -> Path:
        msg = "injected inspection failure"
        raise PermissionError(msg)

    set_library = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library),
        patch.object(MediaService, "_resolve_move_root", side_effect=boom),
        pytest.raises(ValueError, match=_PATH_GUARD_VERIFY),
    ):
        run_async(move_fn(media, "Secondary"))

    _assert_path_guard_rejected(
        move_env,
        set_library,
        library_before=library_before,
        source_root=source_root,
        bytes_before=bytes_before,
        forbidden_paths=[],
    )

    loop_a = tmp_path / "loop_a"
    loop_b = tmp_path / "loop_b"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)
    set_library_loop = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library_loop),
        patch.object(
            svc, "get_root_media_directory", side_effect=[loop_a, tmp_path / "disjoint"]
        ),
        pytest.raises(ValueError, match=_PATH_GUARD_VERIFY),
    ):
        run_async(move_fn(media, "Secondary"))

    set_library_loop.assert_not_awaited()
    assert _file_bytes(source_root) == bytes_before


def test_move_path_guard_missing_source_alias(move_env) -> None:
    kind, svc, media, config, move_fn, _unknown = move_env
    _configure_library_alias(config, kind, "same_path")
    source_root = svc.get_root_media_directory(media)
    assert not source_root.exists()

    set_library = AsyncMock()
    with (
        patch.object(svc, "_set_media_library", set_library),
        pytest.raises(ValueError, match=_PATH_GUARD_SEPARATE),
    ):
        run_async(move_fn(media, "Secondary"))

    assert not source_root.exists()
    set_library.assert_not_awaited()


@pytest.mark.parametrize("delete_source", [True, False])
def test_move_path_guard_allows_disjoint_siblings(
    move_env, delete_source: bool
) -> None:
    _kind, svc, media, config, move_fn, _unknown = move_env
    files = {"sibling-guard.mkv": "sibling-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    dest_root = _secondary_library_path(config) / source_root.name

    set_library = AsyncMock()
    with patch.object(svc, "_set_media_library", set_library):
        result = run_async(move_fn(media, "Secondary", delete_source=delete_source))

    assert result.library_changed is True
    assert result.moved == 1
    assert _file_bytes(dest_root) == bytes_before
    set_library.assert_awaited_once_with(media.id, "Secondary")
    if delete_source:
        assert not source_root.exists()
    else:
        assert _file_bytes(source_root) == bytes_before


def test_move_path_guard_preserves_same_library_skip(move_env) -> None:
    _kind, svc, media, _config, move_fn, _unknown = move_env
    files = {"skip-guard.mkv": "skip-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    current_library = media.library

    set_library = AsyncMock()
    with patch.object(svc, "_set_media_library", set_library):
        result = run_async(move_fn(media, current_library))

    assert result == LibraryMoveResult(
        moved=0, skipped=True, reason="already in target library"
    )
    assert _file_bytes(source_root) == bytes_before
    set_library.assert_not_awaited()


def test_move_source_created_after_validation_is_not_copied(move_env) -> None:
    """A source that appears after the guard ran must not be copied unvalidated."""
    _kind, svc, media, config, move_fn, _unknown = move_env
    source_root = svc.get_root_media_directory(media)
    assert not source_root.exists()
    dest_root = _secondary_library_path(config) / source_root.name
    real_validate = MediaService._validate_move_roots.__func__

    def validate_then_create_source(cls, old_root: Path, new_root: Path) -> bool:
        source_exists = real_validate(cls, old_root, new_root)
        old_root.mkdir(parents=True)
        (old_root / "late.mkv").write_bytes(b"late-bytes")
        return source_exists

    set_library = AsyncMock()
    tripwire = RuntimeError("copy must not run for a source missing at validation")
    with (
        patch.object(
            MediaService,
            "_validate_move_roots",
            classmethod(validate_then_create_source),
        ),
        patch.object(MediaService, "_link_tree", side_effect=tripwire),
        patch.object(svc, "_set_media_library", set_library),
    ):
        result = run_async(move_fn(media, "Secondary"))

    assert result.reason == "source directory missing"
    set_library.assert_awaited_once_with(media.id, "Secondary")
    assert (source_root / "late.mkv").read_bytes() == b"late-bytes"
    assert not dest_root.exists()


def test_move_path_guard_cancellation_keeps_files(move_env) -> None:
    _kind, svc, media, config, move_fn, _unknown = move_env
    files = {"cancel-guard.mkv": "cancel-bytes"}
    source_root = _build_media_tree(svc, media, files)
    bytes_before = _file_bytes(source_root)
    dest_root = _secondary_library_path(config) / source_root.name

    entered = threading.Event()
    release = threading.Event()

    def blocking_validate(_cls, _old_root: Path, _new_root: Path) -> bool:
        entered.set()
        assert release.wait(timeout=5.0)
        return True

    set_library = AsyncMock()

    async def main() -> None:
        with (
            patch.object(MediaService, "_validate_move_roots", blocking_validate),
            patch.object(svc, "_set_media_library", set_library),
        ):
            task = asyncio.create_task(move_fn(media, "Secondary"))
            try:
                assert await asyncio.to_thread(entered.wait, 5.0)
                task.cancel()
                await asyncio.sleep(0)
                release.set()
                with pytest.raises(asyncio.CancelledError):
                    await task
            finally:
                release.set()

    run_async(main())

    assert not dest_root.exists()
    assert _file_bytes(source_root) == bytes_before
    set_library.assert_not_awaited()


@pytest.fixture
def show_move_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    config = _config_stub(tmp_path, "show")
    _patch_config(monkeypatch, config, "show")
    show = make_show(name="Move Test", year=2020)
    show_repo = FakeShowRepository()
    show_repo.add_show(show)
    svc, show_repo, _ = build_show_service(show_repo=show_repo)
    show_repo.db = MagicMock()
    monkeypatch.setattr(
        "miramedia.database.release_session_before_external_io",
        AsyncMock(),
    )
    return svc, show, config


def test_refresh_metadata_with_fallback_uses_configured_provider(show_move_env) -> None:
    svc, show, _config = show_move_env
    provider = MagicMock()
    refresh = AsyncMock()

    with (
        patch(
            "miramedia.media_service._metadata_provider_for",
            return_value=provider,
        ),
        patch.object(svc, "_refresh_update_metadata", refresh),
    ):
        run_async(svc.refresh_metadata_with_fallback(show))

    refresh.assert_awaited_once_with(show, provider, fresh_data=None)


def test_a_manual_refresh_without_data_is_an_error(show_move_env) -> None:
    svc, show, _config = show_move_env
    with (
        patch("miramedia.media_service._metadata_provider_for"),
        patch.object(svc, "_refresh_update_metadata", AsyncMock(return_value=None)),
        pytest.raises(MetadataProviderUnavailableError),
    ):
        run_async(svc.refresh_metadata_with_fallback(show))


def test_refresh_metadata_with_fallback_raises_when_no_provider_matches(
    show_move_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, show, _config = show_move_env
    show = show.model_copy(
        update={"metadata_provider": "invalid", "imdb_id": None, "name": "Missing"}
    )

    monkeypatch.setattr(
        "miramedia.media_service._metadata_provider_for",
        MagicMock(side_effect=RuntimeError("disabled")),
    )
    monkeypatch.setattr(
        "miramedia.metadata.dependencies.get_all_enabled_providers",
        list,
    )

    with pytest.raises(BadRequestError, match="Cannot refresh metadata"):
        run_async(svc.refresh_metadata_with_fallback(show))
