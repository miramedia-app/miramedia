from pathlib import Path
from uuid import UUID, uuid4

from miramedia.prune.repository import _stat_imported_paths


def test_imported_paths_fail_closed_when_any_path_is_missing(tmp_path: Path) -> None:
    first, missing = uuid4(), uuid4()
    media = tmp_path / "media.mkv"
    media.write_bytes(b"media")
    assert _stat_imported_paths((first, missing), {first: media}, tmp_path) is None


def test_imported_paths_fail_closed_when_a_file_cannot_be_statted(
    tmp_path: Path,
) -> None:
    file_id = uuid4()
    assert (
        _stat_imported_paths((file_id,), {file_id: tmp_path / "missing.mkv"}, tmp_path)
        is None
    )


def test_imported_paths_reject_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    outside = tmp_path / "outside.mkv"
    outside.write_bytes(b"media")
    link = root / "escape.mkv"
    link.symlink_to(outside)
    file_id = uuid4()
    assert _stat_imported_paths((file_id,), {file_id: link}, root) is None


def test_imported_paths_sum_all_files(tmp_path: Path) -> None:
    first, second = uuid4(), uuid4()
    files = [tmp_path / "one.mkv", tmp_path / "two.mkv"]
    files[0].write_bytes(b"123")
    files[1].write_bytes(b"4567")
    assert _stat_imported_paths(
        (first, second), {first: files[0], second: files[1]}, tmp_path
    ) == (7, 7)


def test_rows_that_share_one_path_count_as_one_link(tmp_path: Path) -> None:
    first, second = uuid4(), uuid4()
    root = tmp_path / "library"
    root.mkdir()
    media = root / "media.mkv"
    media.write_bytes(b"media")
    paths: dict[UUID, Path | None] = {first: media, second: media}

    seeding = tmp_path / "seeding.mkv"
    seeding.hardlink_to(media)
    assert _stat_imported_paths((first, second), paths, root) == (5, 0)

    seeding.unlink()
    assert _stat_imported_paths((first, second), paths, root) == (5, 5)
