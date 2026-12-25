"""Import discovery policy for published archive containers."""

from __future__ import annotations

import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from miramedia.imports.archive_extraction import extract_archive_to_directory
from miramedia.imports.archive_publication import (
    ARCHIVE_CONTAINER_PREFIX,
    PAYLOAD_DIR_NAME,
    PRIVATE_BUILD_PREFIX,
    QUARANTINE_PREFIX,
    completion_marker_name,
    list_importable_files,
)
from miramedia.imports.archive_staging_io import STAGING_DIR_PREFIX
from miramedia.imports.files import get_files_for_import
from tests.archive_test_helpers import container_paths, payload_file


def _write_zip(path: Path, entries: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


def _publish_video(tmp_path: Path, name: str = "movie.mkv") -> Path:
    archive = tmp_path / "release.zip"
    _write_zip(archive, {name: b"video"})
    extract_archive_to_directory(archive, tmp_path)
    archive.unlink(missing_ok=True)
    return payload_file(tmp_path, name)


def _assert_paths_within_root(paths: list[Path], root: Path) -> None:
    resolved_root = root.resolve()
    for path in paths:
        assert path.resolve().is_relative_to(resolved_root)
        assert not path.is_symlink()


def _assert_bytes_unchanged(path: Path, expected: bytes) -> None:
    assert path.read_bytes() == expected


def _assert_no_paths_lexically_under(paths: list[Path], parent: Path) -> None:
    for path in paths:
        try:
            path.relative_to(parent)
        except ValueError:
            continue
        msg = f"{path} must not appear under rejected link {parent}"
        raise AssertionError(msg)


def _outside_search_root(tmp_path: Path, search_root: Path) -> Path:
    candidate = tmp_path / "outside"
    if not candidate.resolve().is_relative_to(search_root.resolve()):
        candidate.mkdir(exist_ok=True)
        return candidate
    outside = tmp_path.parent / f"outside-{search_root.name}-{id(search_root)}"
    outside.mkdir(exist_ok=True)
    return outside


@pytest.mark.parametrize("link_target", ["outside", "inside"])
@pytest.mark.parametrize("placement", ["top_level", "nested"])
def test_discovery_boundary_rejects_container_link(
    tmp_path: Path,
    link_target: str,
    placement: str,
) -> None:
    search_root = tmp_path / "import"
    search_root.mkdir()
    outside = _outside_search_root(tmp_path, search_root)
    sibling = search_root / "sibling.mkv"
    sibling.write_bytes(b"sibling")

    releases = search_root / "releases"
    releases.mkdir()
    keeper_path = _publish_video(releases, "keeper.mkv")
    valid = container_paths(releases)[0]
    container_name = valid.name
    digest = container_name.removeprefix(ARCHIVE_CONTAINER_PREFIX)

    evil_outside = outside / container_name / PAYLOAD_DIR_NAME / "evil.mkv"
    if link_target == "outside":
        target = outside / container_name
        target.mkdir(parents=True)
        payload = target / PAYLOAD_DIR_NAME
        payload.mkdir()
        (payload / "evil.mkv").write_bytes(b"evil-outside")
        (target / completion_marker_name(digest)).write_text(digest, encoding="ascii")
    else:
        inner_home = search_root / "real_container_home"
        inner_home.mkdir(exist_ok=True)
        valid.rename(inner_home / container_name)
        keeper_path = inner_home / container_name / PAYLOAD_DIR_NAME / "keeper.mkv"
        target = inner_home / container_name
        evil_outside = outside / "evil.mkv"
        evil_outside.write_bytes(b"evil-outside")

    if placement == "top_level":
        attack_path = search_root / container_name
    else:
        attack_path = search_root / "walk" / container_name
        attack_path.parent.mkdir(parents=True, exist_ok=True)
    attack_path.symlink_to(target, target_is_directory=True)

    discovered = list_importable_files(search_root)
    _video_files, _subtitle_files, all_files = get_files_for_import(search_root)

    assert evil_outside not in discovered
    assert evil_outside not in all_files
    _assert_no_paths_lexically_under(discovered, attack_path)
    _assert_no_paths_lexically_under(all_files, attack_path)
    assert keeper_path in discovered
    assert sibling in discovered
    _assert_paths_within_root(discovered, search_root)
    _assert_paths_within_root(all_files, search_root)


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("target_scope", ["outside", "inside"])
def test_discovery_boundary_rejects_payload_link(
    tmp_path: Path,
    nested: bool,
    target_scope: str,
) -> None:
    search_root = tmp_path / "import" if nested else tmp_path
    search_root.mkdir(exist_ok=True)
    outside = _outside_search_root(tmp_path, search_root)
    evil = outside / "evil.mkv"
    evil.write_bytes(b"evil")

    sibling = search_root / "sibling.mkv"
    sibling.write_bytes(b"sibling")

    if nested:
        subdir = search_root / "releases"
        subdir.mkdir()
        archive = subdir / "release.zip"
        _write_zip(archive, {"nested.mkv": b"nested"})
        extract_archive_to_directory(archive, subdir)
        archive.unlink(missing_ok=True)
        container = container_paths(subdir)[0]
    else:
        _publish_video(search_root, "keeper.mkv")
        container = container_paths(search_root)[0]

    payload = container / PAYLOAD_DIR_NAME
    if target_scope == "outside":
        linked_payload = outside / "linked_payload"
    else:
        linked_payload = search_root / "linked_payload"
    linked_payload.mkdir()
    for entry in list(payload.iterdir()):
        entry.rename(linked_payload / entry.name)
    payload.rmdir()
    payload.symlink_to(linked_payload, target_is_directory=True)
    rejected_payload = payload

    discovered = list_importable_files(search_root)
    all_via_import = get_files_for_import(search_root)[2]

    assert evil not in discovered
    assert evil not in all_via_import
    _assert_bytes_unchanged(evil, b"evil")
    _assert_no_paths_lexically_under(discovered, rejected_payload)
    _assert_no_paths_lexically_under(all_via_import, rejected_payload)
    assert sibling in discovered
    _assert_paths_within_root(discovered, search_root)
    _assert_paths_within_root(all_via_import, search_root)


def test_discovery_boundary_rejects_payload_link_top_level_via_list_importable(
    tmp_path: Path,
) -> None:
    search_root = tmp_path
    outside = _outside_search_root(tmp_path, search_root)
    evil = outside / "evil.mkv"
    evil.write_bytes(b"evil")
    keeper = _publish_video(tmp_path, "keeper.mkv")
    container = container_paths(tmp_path)[0]
    payload = container / PAYLOAD_DIR_NAME
    linked_payload = outside / "linked_payload"
    linked_payload.mkdir()
    for entry in list(payload.iterdir()):
        entry.rename(linked_payload / entry.name)
    payload.rmdir()
    payload.symlink_to(linked_payload, target_is_directory=True)

    discovered = list_importable_files(tmp_path)

    assert evil not in discovered
    assert keeper not in discovered
    loose = tmp_path / "loose.mkv"
    loose.write_bytes(b"loose")
    rediscovered = list_importable_files(tmp_path)
    assert loose in rediscovered
    assert keeper not in rediscovered


@pytest.mark.parametrize("nested", [False, True])
def test_discovery_boundary_rejects_marker_link(
    tmp_path: Path,
    nested: bool,
) -> None:
    search_root = tmp_path / "import" if nested else tmp_path
    search_root.mkdir(exist_ok=True)
    outside = _outside_search_root(tmp_path, search_root)
    evil = outside / "evil.mkv"
    evil.write_bytes(b"evil")

    sibling = search_root / "sibling.mkv"
    sibling.write_bytes(b"sibling")

    if nested:
        subdir = search_root / "releases"
        subdir.mkdir()
        archive = subdir / "release.zip"
        _write_zip(archive, {"nested.mkv": b"nested"})
        extract_archive_to_directory(archive, subdir)
        archive.unlink(missing_ok=True)
        container = container_paths(subdir)[0]
        published_name = "nested.mkv"
    else:
        _publish_video(search_root, "keeper.mkv")
        container = container_paths(search_root)[0]
        published_name = "keeper.mkv"

    published_video = container / PAYLOAD_DIR_NAME / published_name
    digest = container.name.removeprefix(ARCHIVE_CONTAINER_PREFIX)
    marker = container / completion_marker_name(digest)
    marker.unlink()
    marker_target = outside / "marker_body"
    marker_target.write_text(digest, encoding="ascii")
    marker.symlink_to(marker_target)

    discovered = list_importable_files(search_root)
    assert evil not in discovered
    assert sibling in discovered
    assert published_video not in discovered
    _assert_paths_within_root(discovered, search_root)

    marker.unlink()
    marker.symlink_to(outside / "missing")
    assert published_video not in list_importable_files(search_root)


def test_discovery_boundary_rejects_invalid_entries(tmp_path: Path) -> None:
    search_root = tmp_path / "import"
    search_root.mkdir()
    sibling = search_root / "sibling.mkv"
    sibling.write_bytes(b"sibling")
    outside = _outside_search_root(tmp_path, search_root)
    evil = outside / "evil.mkv"
    evil.write_bytes(b"evil")

    releases = search_root / "releases"
    releases.mkdir()
    keeper_path = _publish_video(releases, "keeper.mkv")

    missing_payload = search_root / f"{ARCHIVE_CONTAINER_PREFIX}{'cc' * 32}"
    missing_payload.mkdir()
    (missing_payload / completion_marker_name("cc" * 32)).write_text(
        "cc" * 32,
        encoding="ascii",
    )

    corrupt_marker_container = search_root / f"{ARCHIVE_CONTAINER_PREFIX}{'dd' * 32}"
    corrupt_marker_container.mkdir()
    corrupt_payload = corrupt_marker_container / PAYLOAD_DIR_NAME
    corrupt_payload.mkdir()
    skip_corrupt = corrupt_payload / "skip.mkv"
    skip_corrupt.write_bytes(b"skip")
    bad_digest = "dd" * 32
    (corrupt_marker_container / completion_marker_name(bad_digest)).write_bytes(
        b"\xff\xfe",
    )

    broken_dir = search_root / "broken-dir"
    broken_dir.symlink_to(outside / "missing-dir")
    media_link = search_root / "linked.mkv"
    media_link.symlink_to(evil)
    dir_link = search_root / "linked-dir"
    dir_link.mkdir()
    (dir_link / "inside.mkv").write_bytes(b"inside")
    nested_link = dir_link / "nested.mkv"
    nested_link.symlink_to(evil)

    unreadable = search_root / f"{ARCHIVE_CONTAINER_PREFIX}{'ee' * 32}"
    unreadable.mkdir()
    unreadable_payload = unreadable / PAYLOAD_DIR_NAME
    unreadable_payload.mkdir()
    (unreadable_payload / "skip.mkv").write_bytes(b"skip")
    unreadable_digest = "ee" * 32
    unreadable_marker = unreadable / completion_marker_name(unreadable_digest)
    unreadable_marker.write_text(unreadable_digest, encoding="ascii")

    original_read_text = Path.read_text

    def _patched_read_text(self: Path, *args, **kwargs):
        if self == unreadable_marker:
            msg = "simulated unreadable marker"
            raise OSError(msg)
        return original_read_text(self, *args, **kwargs)

    with patch.object(Path, "read_text", _patched_read_text):
        discovered = list_importable_files(search_root)

    skip_unreadable = unreadable_payload / "skip.mkv"
    expected = {
        sibling,
        dir_link / "inside.mkv",
        keeper_path,
    }
    assert set(discovered) == expected
    assert skip_corrupt not in discovered
    assert skip_unreadable not in discovered
    assert evil not in discovered
    assert media_link not in discovered
    assert nested_link not in discovered
    _assert_bytes_unchanged(evil, b"evil")
    _assert_paths_within_root(discovered, search_root)


def test_discovery_boundary_stat_error_preserves_sibling_discovery(
    tmp_path: Path,
) -> None:
    search_root = tmp_path / "import"
    search_root.mkdir()
    sibling = search_root / "sibling.mkv"
    sibling.write_bytes(b"sibling")
    releases = search_root / "releases"
    releases.mkdir()
    keeper_path = _publish_video(releases, "keeper.mkv")
    unreadable = search_root / f"{ARCHIVE_CONTAINER_PREFIX}{'ff' * 32}"
    unreadable.mkdir()

    original_is_symlink = Path.is_symlink

    def _patched_is_symlink(self: Path) -> bool:
        if self == unreadable:
            msg = "simulated permission denied"
            raise PermissionError(msg)
        return original_is_symlink(self)

    with patch.object(Path, "is_symlink", _patched_is_symlink):
        discovered = list_importable_files(search_root)

    assert keeper_path in discovered
    assert sibling in discovered
    assert unreadable not in discovered


def test_discovery_boundary_skips_malformed_container_name(tmp_path: Path) -> None:
    search_root = tmp_path / "import"
    search_root.mkdir()
    sibling = search_root / "sibling.mkv"
    sibling.write_bytes(b"sibling")
    malformed = search_root / f"{ARCHIVE_CONTAINER_PREFIX}deadbeef"
    malformed.mkdir()
    malformed_payload = malformed / PAYLOAD_DIR_NAME
    malformed_payload.mkdir()
    (malformed_payload / "attacker.mkv").write_bytes(b"evil")

    discovered = list_importable_files(search_root)

    assert discovered == [sibling]
    assert malformed_payload / "attacker.mkv" not in discovered


def test_discovery_boundary_preserves_root_alias(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = tmp_path / "real"
    alias = tmp_path / "alias"
    real.mkdir()
    alias.symlink_to(real)

    archive = real / "release.zip"
    _write_zip(archive, {"movie.mkv": b"video"})
    extract_archive_to_directory(archive, real)
    archive.unlink(missing_ok=True)
    container = container_paths(real)[0]
    published_alias = alias / container.name / PAYLOAD_DIR_NAME / "movie.mkv"

    alias_files = list_importable_files(alias)
    assert alias_files == [published_alias]
    _assert_paths_within_root(alias_files, alias)
    assert published_alias.resolve().is_relative_to(real.resolve())

    monkeypatch.chdir(tmp_path)
    rel_root = Path("relative")
    rel_root.mkdir()
    rel_archive = rel_root / "release.zip"
    _write_zip(rel_archive, {"nested.mkv": b"video"})
    extract_archive_to_directory(rel_archive, rel_root)
    rel_archive.unlink(missing_ok=True)
    rel_container = container_paths(rel_root)[0]
    rel_published = rel_root / rel_container.name / PAYLOAD_DIR_NAME / "nested.mkv"

    rel_files = list_importable_files(rel_root)
    assert rel_files == [rel_published]
    _assert_paths_within_root(rel_files, rel_root)
    assert rel_published.resolve().is_relative_to(rel_root.resolve())


def test_discovery_lists_loose_files_next_to_a_container(tmp_path: Path) -> None:
    archive = tmp_path / "release.zip"
    _write_zip(archive, {"movie.mkv": b"video"})
    extract_archive_to_directory(archive, tmp_path)
    archive.unlink(missing_ok=True)

    loose = tmp_path / "loose.mkv"
    loose.write_bytes(b"loose")
    published = payload_file(tmp_path, "movie.mkv")

    mixed = list_importable_files(tmp_path)
    assert sorted(mixed) == sorted([loose, published])
    _assert_paths_within_root(mixed, tmp_path)

    container = container_paths(tmp_path)[0]
    marker = container / completion_marker_name(
        container.name.removeprefix(ARCHIVE_CONTAINER_PREFIX),
    )
    marker.unlink()
    keeper = tmp_path / "keeper.mkv"
    keeper.write_bytes(b"keeper")

    invalid_only = list_importable_files(tmp_path)
    assert keeper in invalid_only
    assert published not in invalid_only


def test_discovery_boundary_keeps_valid_nested_container(tmp_path: Path) -> None:
    import_dir = tmp_path / "import"
    import_dir.mkdir()
    packages = import_dir / "packages"
    packages.mkdir()
    archive = packages / "release.zip"
    _write_zip(archive, {"movie.mkv": b"video"})
    extract_archive_to_directory(archive, packages)
    archive.unlink(missing_ok=True)

    published = payload_file(packages, "movie.mkv")
    discovered = list_importable_files(import_dir)
    assert discovered == [published]

    (import_dir / f"{STAGING_DIR_PREFIX}leftover").mkdir()
    (import_dir / f"{PRIVATE_BUILD_PREFIX}leftover").mkdir()
    (import_dir / f"{QUARANTINE_PREFIX}leftover").mkdir()
    incomplete = import_dir / f"{ARCHIVE_CONTAINER_PREFIX}{'99' * 32}"
    incomplete.mkdir()
    incomplete_payload = incomplete / PAYLOAD_DIR_NAME
    incomplete_payload.mkdir()
    (incomplete_payload / "attacker.mkv").write_bytes(b"evil")

    _video_files, _subtitle_files, all_files = get_files_for_import(import_dir)
    assert all_files == [published]
    assert not any("leftover" in str(path) for path in all_files)
    assert not any(incomplete.name in str(path) for path in all_files)

    container = container_paths(packages)[0]
    marker = container / completion_marker_name(
        container.name.removeprefix(ARCHIVE_CONTAINER_PREFIX),
    )
    marker.unlink()
    for name in list(import_dir.iterdir()):
        if name.name.startswith(ARCHIVE_CONTAINER_PREFIX) and name != container:
            if name.is_dir():
                for child in name.rglob("*"):
                    if child.is_file():
                        child.unlink()
                for child in sorted(name.rglob("*"), reverse=True):
                    if child.is_dir():
                        child.rmdir()
                name.rmdir()
        elif name.is_file() and name.suffix == ".mkv" and name.name != "movie.mkv":
            name.unlink()

    assert list_importable_files(import_dir) == []


def test_get_files_for_import_discovers_only_verified_payload(tmp_path: Path) -> None:
    archive = tmp_path / "release.zip"
    _write_zip(archive, {"movie.mkv": b"video", "readme.txt": b"notes"})
    extract_archive_to_directory(archive, tmp_path)

    video_files, _subtitle_files, all_files = get_files_for_import(tmp_path)

    published_video = payload_file(tmp_path, "movie.mkv")
    assert published_video in all_files
    assert video_files == [published_video]
    assert all("payload" in path.parts or path == archive for path in all_files)


def test_get_files_for_import_ignores_internal_debris(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "release.zip"
    _write_zip(archive, {"movie.mkv": b"video"})
    extract_archive_to_directory(archive, tmp_path)

    (tmp_path / f"{STAGING_DIR_PREFIX}leftover").mkdir()
    (tmp_path / f"{PRIVATE_BUILD_PREFIX}leftover").mkdir()
    (tmp_path / f"{QUARANTINE_PREFIX}leftover").mkdir()
    malformed = tmp_path / f"{ARCHIVE_CONTAINER_PREFIX}deadbeef"
    malformed.mkdir()
    (malformed / "attacker.mkv").write_bytes(b"evil")

    _video_files, _subtitle_files, all_files = get_files_for_import(tmp_path)

    assert payload_file(tmp_path, "movie.mkv") in all_files
    assert not any("leftover" in str(path) for path in all_files)
    assert not any(malformed.name in str(path) for path in all_files)


def test_get_files_for_import_ignores_incomplete_container_without_marker(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "release.zip"
    _write_zip(archive, {"movie.mkv": b"video"})
    extract_archive_to_directory(archive, tmp_path)

    container = container_paths(tmp_path)[0]
    marker = container / completion_marker_name(
        container.name.removeprefix(ARCHIVE_CONTAINER_PREFIX)
    )
    marker.unlink()
    archive.unlink()

    _video_files, _subtitle_files, all_files = get_files_for_import(tmp_path)

    assert all_files == []


def test_get_files_for_import_preserves_ordinary_flat_media(tmp_path: Path) -> None:
    existing = tmp_path / "keeper.mkv"
    existing.write_bytes(b"keeper")

    _video_files, _subtitle_files, all_files = get_files_for_import(tmp_path)

    assert existing in all_files
    assert _video_files == [existing]


def test_video_next_to_a_subtitle_archive_is_imported(tmp_path: Path) -> None:
    video = tmp_path / "Movie.2024.mkv"
    video.write_bytes(b"video")
    _write_zip(tmp_path / "subs.zip", {"Movie.2024.srt": b"subtitle"})

    videos, subtitles, _all_files = get_files_for_import(tmp_path)

    assert videos == [video]
    assert [path.name for path in subtitles] == ["Movie.2024.srt"]


def test_file_that_is_loose_and_in_an_archive_is_listed_once(tmp_path: Path) -> None:
    video = tmp_path / "Movie.2024.mkv"
    video.write_bytes(b"video")
    _write_zip(tmp_path / "movie.zip", {"Movie.2024.mkv": b"video"})

    videos, _subtitles, _all_files = get_files_for_import(tmp_path)

    assert videos == [video]


def test_second_import_does_not_extract_the_archive_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each import sweep reads the folder, and an archive can have 50 GiB."""
    _write_zip(tmp_path / "movie.zip", {"Movie.2024.mkv": b"video"})
    first = get_files_for_import(tmp_path)
    monkeypatch.setattr(
        "miramedia.imports.files.extract_archive_to_directory",
        lambda *_a, **_k: pytest.fail("extracted again"),
    )

    assert get_files_for_import(tmp_path) == first
    assert len(first[0]) == 1
