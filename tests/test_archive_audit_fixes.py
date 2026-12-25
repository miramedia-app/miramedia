"""Regression tests for final archive extraction audit fixes."""

from __future__ import annotations

import errno
import gzip
import os
import struct
import tarfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from miramedia.imports.archive_extraction import (
    ArchiveExtractionError,
    classify_archive,
    extract_archive_to_directory,
)
from miramedia.imports.files import extract_archives, get_files_for_import
from tests.archive_test_helpers import (
    build_ustar_archive_bytes,
    container_paths,
    payload_file,
)


def _write_zip(path: Path, entries: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


@contextmanager
def _patch_member_payload_writes(
    *,
    short_first: bool = False,
    zero_on_member: bool = False,
    eintr_once: bool = False,
) -> Iterator[None]:
    """Inject ``os.write`` faults only for staging member file descriptors."""
    real_open = os.open
    real_write = os.write
    member_fds: set[int] = set()
    short_remaining = {"count": 1 if short_first else 0}
    eintr_remaining = {"count": 1 if eintr_once else 0}

    def _track_open(
        path: str | bytes | int,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        fd = real_open(path, flags, mode, dir_fd=dir_fd)
        if not isinstance(path, (str, bytes)):
            return fd
        leaf = path.decode() if isinstance(path, bytes) else path
        leaf = Path(leaf).name
        if (
            flags & os.O_CREAT
            and not (flags & os.O_DIRECTORY)
            and not leaf.startswith(".mm-")
        ):
            member_fds.add(fd)
        return fd

    def _fault_write(fd: int, data: bytes, /) -> int:
        if fd in member_fds:
            if zero_on_member:
                return 0
            if eintr_remaining["count"] > 0:
                eintr_remaining["count"] -= 1
                raise OSError(errno.EINTR, "interrupted write")
            if short_remaining["count"] > 0 and len(data) > 1:
                short_remaining["count"] -= 1
                return real_write(fd, data[: len(data) // 2])
        return real_write(fd, data)

    with (
        patch.object(os, "open", new=_track_open),
        patch.object(os, "write", new=_fault_write),
    ):
        yield


def test_destination_symlink_rejected_before_publication(tmp_path: Path) -> None:
    root = tmp_path / "import"
    real = tmp_path / "real"
    real.mkdir()
    root.symlink_to(real)
    archive = tmp_path / "release.zip"
    _write_zip(archive, {"clip.mkv": b"x"})

    with pytest.raises(ArchiveExtractionError, match="redirected during bind"):
        extract_archive_to_directory(archive, root)

    assert container_paths(real) == []


def test_bind_directory_rejects_root_swapped_to_symlink(tmp_path: Path) -> None:
    from miramedia.imports import archive_publication as publication

    root = tmp_path / "import"
    outside = tmp_path / "outside"
    outside.mkdir()
    root.mkdir()

    real_walk = publication._walk_open_directory

    def _swap_then_walk(parts: tuple[str, ...]) -> int:
        if parts and parts[-1] == "import":
            root.rmdir()
            root.symlink_to(outside)
        return real_walk(parts)

    with (
        patch.object(publication, "_walk_open_directory", side_effect=_swap_then_walk),
        pytest.raises(ArchiveExtractionError, match="redirected"),
    ):
        publication.bind_directory(root)


def test_quarantine_cleanup_leaves_replaced_private(tmp_path: Path) -> None:
    from miramedia.imports import archive_publication as publication

    parent = tmp_path / "import"
    parent.mkdir()
    private_name = f"{publication.PRIVATE_BUILD_PREFIX}abc"
    private_path = parent / private_name
    private_path.mkdir()
    private_stat = private_path.lstat()
    private_path.rmdir()
    replacement = parent / "replacement"
    replacement.mkdir()
    (replacement / "marker").write_bytes(b"safe")
    replacement.rename(private_path)

    parent_fd = publication.bind_directory(parent)
    try:
        publication.quarantine_owned_directory(
            parent_fd,
            private_name,
            private_stat,
            allow_recursive_cleanup=True,
        )
        assert (private_path / "marker").read_bytes() == b"safe"
        assert list(parent.glob(f"{publication.QUARANTINE_PREFIX}*")) == []
    finally:
        os.close(parent_fd)


@pytest.mark.parametrize("with_payload", [False, True])
def test_quarantine_cleanup_removes_folder(tmp_path: Path, with_payload: bool) -> None:
    from miramedia.imports import archive_publication as publication

    parent = tmp_path / "import"
    owned = parent / f"{publication.PRIVATE_BUILD_PREFIX}abc"
    owned.mkdir(parents=True)
    if with_payload:
        (owned / "sub").mkdir()
        (owned / "sub" / "clip.mkv").write_bytes(b"x")
    keeper = parent / "keeper.mkv"
    keeper.write_bytes(b"keep")
    owned_stat = owned.lstat()

    parent_fd = publication.bind_directory(parent)
    try:
        # The second run finds nothing and must not touch the other files.
        for _ in range(2):
            publication.quarantine_owned_directory(
                parent_fd, owned.name, owned_stat, allow_recursive_cleanup=True
            )
            assert list(parent.iterdir()) == [keeper]
    finally:
        os.close(parent_fd)


def test_failed_extraction_leaves_no_hidden_folder(tmp_path: Path) -> None:
    archive = tmp_path / "bad.zip"
    dest = tmp_path / "import"
    dest.mkdir()
    _write_zip(archive, {"clip.mkv": b"x", "../escape.mkv": b"x"})

    with pytest.raises(ArchiveExtractionError):
        extract_archive_to_directory(archive, dest)

    assert sorted(tmp_path.iterdir()) == [archive, dest]


@pytest.mark.parametrize("replacement", ["directory", "symlink"])
def test_quarantine_cleanup_keeps_folder_swapped_before_last_check(
    tmp_path: Path, replacement: str
) -> None:
    from miramedia.imports import archive_publication as publication

    parent = tmp_path / "import"
    owned = parent / f"{publication.PRIVATE_BUILD_PREFIX}abc"
    owned.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    real_is_empty = publication._directory_fd_is_empty
    swapped: list[Path] = []

    def _swap_after_empty_check(dir_fd: int) -> bool:
        empty = real_is_empty(dir_fd)
        [quarantine] = parent.glob(f"{publication.QUARANTINE_PREFIX}*")
        quarantine.rename(parent / "original")
        if replacement == "directory":
            quarantine.mkdir()
        else:
            quarantine.symlink_to(outside)
        swapped.append(quarantine)
        return empty

    parent_fd = publication.bind_directory(parent)
    try:
        with patch.object(
            publication, "_directory_fd_is_empty", side_effect=_swap_after_empty_check
        ):
            publication.quarantine_owned_directory(
                parent_fd, owned.name, owned.lstat(), allow_recursive_cleanup=True
            )
    finally:
        os.close(parent_fd)

    [quarantine] = swapped
    assert quarantine.is_symlink() == (replacement == "symlink")
    assert quarantine.is_dir()
    assert outside.is_dir()


def test_zip_preflight_mismatch_skips_zipfile_allocation(tmp_path: Path) -> None:
    archive = tmp_path / "lowcount.zip"
    dest = tmp_path / "import"
    dest.mkdir()
    _write_zip(archive, {f"f{i}.txt": b"x" for i in range(3)})
    data = bytearray(archive.read_bytes())
    eocd = data.rfind(b"PK\x05\x06")
    struct.pack_into("<H", data, eocd + 10, 1)
    struct.pack_into("<H", data, eocd + 12, 1)
    archive.write_bytes(data)

    with (
        patch("miramedia.imports.archive_parsers.zipfile.ZipFile") as zipfile_ctor,
        pytest.raises(ArchiveExtractionError),
    ):
        extract_archive_to_directory(archive, dest)

    zipfile_ctor.assert_not_called()
    assert container_paths(dest) == []


def test_tar_member_short_os_write_still_writes_full_payload(tmp_path: Path) -> None:
    payload = b"12345678"
    archive = tmp_path / "member.tar"
    dest = tmp_path / "import"
    dest.mkdir()
    archive.write_bytes(build_ustar_archive_bytes(("clip.mkv", payload)))

    with _patch_member_payload_writes(short_first=True):
        extract_archive_to_directory(archive, dest)

    assert payload_file(dest, "clip.mkv").read_bytes() == payload


def test_tar_member_zero_progress_write_aborts_without_publication(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "member.tar"
    dest = tmp_path / "import"
    dest.mkdir()
    archive.write_bytes(build_ustar_archive_bytes(("clip.mkv", b"abcd")))

    with (
        _patch_member_payload_writes(zero_on_member=True),
        pytest.raises(ArchiveExtractionError, match="stalled"),
    ):
        extract_archive_to_directory(archive, dest)

    assert container_paths(dest) == []


def test_tar_member_write_retries_after_eintr(tmp_path: Path) -> None:
    payload = b"retry-me!"
    archive = tmp_path / "member.tar"
    dest = tmp_path / "import"
    dest.mkdir()
    archive.write_bytes(build_ustar_archive_bytes(("clip.mkv", payload)))

    with _patch_member_payload_writes(eintr_once=True):
        extract_archive_to_directory(archive, dest)

    assert payload_file(dest, "clip.mkv").read_bytes() == payload


def test_tar_nested_regular_member_without_directory_headers(tmp_path: Path) -> None:
    payload = b"nested-video"
    archive = tmp_path / "nested.tar"
    dest = tmp_path / "import"
    dest.mkdir()
    archive.write_bytes(build_ustar_archive_bytes(("sub/video.mkv", payload)))

    extract_archive_to_directory(archive, dest)

    assert payload_file(dest, "sub", "video.mkv").read_bytes() == payload


def test_tar_implicit_parent_shared_by_multiple_members(tmp_path: Path) -> None:
    archive = tmp_path / "shared.tar"
    dest = tmp_path / "import"
    dest.mkdir()
    archive.write_bytes(
        build_ustar_archive_bytes(
            ("pkg/a.mkv", b"aaa"),
            ("pkg/b.mkv", b"bbb"),
        )
    )

    extract_archive_to_directory(archive, dest)

    assert payload_file(dest, "pkg", "a.mkv").read_bytes() == b"aaa"
    assert payload_file(dest, "pkg", "b.mkv").read_bytes() == b"bbb"


def test_tar_explicit_directory_header_after_implicit_parent(tmp_path: Path) -> None:
    archive = tmp_path / "explicit-dir.tar"
    dest = tmp_path / "import"
    dest.mkdir()
    archive.write_bytes(
        build_ustar_archive_bytes(
            ("sub/video.mkv", b"clip"),
            ("sub/", b"", True),
        )
    )

    extract_archive_to_directory(archive, dest)

    assert payload_file(dest, "sub", "video.mkv").read_bytes() == b"clip"


def test_tar_regular_file_parent_blocks_nested_member(tmp_path: Path) -> None:
    archive = tmp_path / "conflict.tar"
    dest = tmp_path / "import"
    dest.mkdir()
    archive.write_bytes(
        build_ustar_archive_bytes(
            ("sub", b"not-a-dir"),
            ("sub/video.mkv", b"x"),
        )
    )

    with pytest.raises(ArchiveExtractionError):
        extract_archive_to_directory(archive, dest)

    assert container_paths(dest) == []


def test_tar_rejects_traversal_entry_without_publication(tmp_path: Path) -> None:
    archive = tmp_path / "traversal.tar"
    dest = tmp_path / "import"
    dest.mkdir()
    archive.write_bytes(build_ustar_archive_bytes(("../escape.mkv", b"x")))

    with pytest.raises(ArchiveExtractionError):
        extract_archive_to_directory(archive, dest)

    assert container_paths(dest) == []


def test_gzip_tar_directory_payload_rejected_under_tiny_limit(tmp_path: Path) -> None:
    header = bytearray(512)
    name = b"dir/"
    header[0 : len(name)] = name
    header[124:136] = f"{4096:o}".encode().rjust(11, b"0") + b"\0"
    header[156:157] = tarfile.DIRTYPE
    chksum, _ = tarfile.calc_chksums(header)
    header[148:156] = f"{chksum:06o}\0 ".encode("ascii")
    plain = header + b"\0" * 4096
    archive = tmp_path / "dirs.tar.gz"
    dest = tmp_path / "import"
    dest.mkdir()
    archive.write_bytes(gzip.compress(bytes(plain)))

    with patch(
        "miramedia.imports.archive_extraction.MAX_EXPANDED_BYTES",
        64,
    ):
        with pytest.raises(
            ArchiveExtractionError, match="directory entry declares payload"
        ):
            extract_archive_to_directory(archive, dest)

    assert container_paths(dest) == []


def test_staging_mkdir_failure_raises_archive_extraction_error(tmp_path: Path) -> None:
    from miramedia.imports import archive_extraction as mod

    archive = tmp_path / "release.zip"
    dest = tmp_path / "import"
    dest.mkdir()
    _write_zip(archive, {"clip.mkv": b"x"})

    def _fail_create(_parent_fd: int) -> mod.BoundStagingDirectory:
        msg = "failed to create staging directory"
        raise ArchiveExtractionError(msg)

    with (
        patch.object(mod, "_create_staging_dir", side_effect=_fail_create),
        pytest.raises(ArchiveExtractionError, match="staging directory"),
    ):
        extract_archive_to_directory(archive, dest)

    assert container_paths(dest) == []


@pytest.mark.parametrize(
    ("filename", "expected_format"),
    [
        ("release.cbr", "rar"),
        ("release.rev", "rar"),
        ("release.cb7", "7z"),
    ],
)
def test_classify_archive_marks_aliases_unsupported(
    tmp_path: Path,
    filename: str,
    expected_format: str,
) -> None:
    archive = tmp_path / filename
    archive.write_bytes(b"fake")

    classification = classify_archive(archive)

    assert classification is not None
    assert classification.disposition == "unsupported"
    assert classification.format == expected_format


def test_get_files_for_import_extracts_raw_gz_and_bz2(tmp_path: Path) -> None:
    import bz2

    gz = tmp_path / "movie.gz"
    bz = tmp_path / "clip.bz2"
    gz.write_bytes(gzip.compress(b"gz"))
    bz.write_bytes(bz2.compress(b"bz"))

    extract_archives([gz, bz])

    assert payload_file(tmp_path, "movie").read_bytes() == b"gz"
    assert payload_file(tmp_path, "clip").read_bytes() == b"bz"


def test_get_files_for_import_skips_cbr_explicitly(tmp_path: Path) -> None:
    archive = tmp_path / "release.cbr"
    archive.write_bytes(b"fake")
    keeper = tmp_path / "keeper.mkv"
    keeper.write_bytes(b"keeper")

    with patch(
        "miramedia.imports.files.extract_archive_to_directory",
    ) as extract_mock:
        get_files_for_import(tmp_path)

    extract_mock.assert_not_called()
    assert keeper.read_bytes() == b"keeper"
    assert container_paths(tmp_path) == []
