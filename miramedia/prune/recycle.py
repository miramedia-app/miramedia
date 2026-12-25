"""Optional recycle bin of prune, one hidden folder in each library folder.

The disk is the source of truth: each entry is a folder with the deleted files
and an ``entry.json`` that holds the file rows. A move stays on one disk, so it
is a rename and copies no bytes. The bin uses no database table, and a restore
after a crash finds the same entry again.
"""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ValidationError

from miramedia.imports.files import files_matching_stem
from miramedia.movies.models import MovieFile
from miramedia.shows.models import EpisodeFile

log = logging.getLogger(__name__)

BIN_NAME = ".miramedia-recycle"
_ENTRY_FILE = "entry.json"


class RecycleBinError(RuntimeError):
    """An entry is unsafe, incomplete, or cannot go back to its folder."""


class RecycleEntry(BaseModel):
    id: UUID
    kind: Literal["movie", "episode"]
    media_id: UUID
    title: str
    deleted_at: AwareDatetime
    expires_at: AwareDatetime
    # Folder of the files, relative to the library folder.
    folder: str
    # A better file replaced these files, so the title itself is not deleted.
    replaced: bool = False
    # Column values of the deleted file rows.
    rows: list[dict[str, Any]]


def _bin(library_root: Path) -> Path:
    return library_root / BIN_NAME


def _entry_dir(library_root: Path, entry_id: UUID) -> Path:
    path = _bin(library_root) / str(entry_id)
    root = library_root.resolve()
    if path.resolve() != root / BIN_NAME / str(entry_id):
        msg = "The recycle bin folder is a link"
        raise RecycleBinError(msg)
    return path


def create_entry(
    library_root: Path,
    folder: Path,
    *,
    kind: Literal["movie", "episode"],
    media_id: UUID,
    title: str,
    rows: list[dict[str, Any]],
    keep: timedelta,
    replaced: bool = False,
) -> tuple[RecycleEntry, Path]:
    """Write the entry before its files move, so that a crash loses nothing."""
    now = datetime.now(UTC)
    entry = RecycleEntry(
        id=uuid4(),
        kind=kind,
        media_id=media_id,
        title=title,
        deleted_at=now,
        expires_at=now + keep,
        folder=str(folder.resolve().relative_to(library_root.resolve())),
        replaced=replaced,
        rows=rows,
    )
    path = _entry_dir(library_root, entry.id)
    path.mkdir(parents=True)
    for marker in (".ignore", ".plexignore"):
        # Jellyfin and Emby skip a folder with ".ignore". Plex reads ".plexignore".
        (_bin(library_root) / marker).write_text("*\n")
    (path / _ENTRY_FILE).write_text(entry.model_dump_json())
    return entry, path


def move_to_entry(directory: Path, stems: Iterable[str], entry_dir: Path) -> None:
    """Move the video and its sidecars into the entry. Raise on the first failure."""
    for stem in stems:
        for file in files_matching_stem(directory, stem, strict=True):
            file.rename(entry_dir / file.name)
            log.info("Moved %s to the recycle bin", file)


def discard_empty_entry(entry_dir: Path) -> None:
    """Remove an entry without files, for example after a failed first move."""
    if entry_dir.is_dir() and not _files(entry_dir):
        shutil.rmtree(entry_dir)


def _files(entry_dir: Path) -> list[Path]:
    return [
        path
        for path in entry_dir.iterdir()
        if path.name != _ENTRY_FILE and path.is_file() and not path.is_symlink()
    ]


def list_entries(library_root: Path) -> list[tuple[RecycleEntry, int]]:
    """Entries of one library folder with their sizes, oldest first."""
    entries: list[tuple[RecycleEntry, int]] = []
    root = _bin(library_root)
    if not root.is_dir() or root.is_symlink():
        return entries
    for path in root.iterdir():
        if not path.is_dir() or path.is_symlink():
            continue
        try:
            entry = RecycleEntry.model_validate_json((path / _ENTRY_FILE).read_text())
            if str(entry.id) != path.name:
                continue
            size = sum(file.stat().st_size for file in _files(path))
        except (OSError, ValidationError):
            log.warning("Skipping unreadable recycle bin entry %s", path)
            continue
        entries.append((entry, size))
    return sorted(entries, key=lambda item: item[0].deleted_at)


def delete_entry(library_root: Path, entry_id: UUID) -> bool:
    path = _entry_dir(library_root, entry_id)
    if not path.is_dir():
        return False
    shutil.rmtree(path)
    return True


def delete_expired(library_roots: Iterable[Path]) -> int:
    now = datetime.now(UTC)
    return sum(
        delete_entry(root, entry.id)
        for root in library_roots
        for entry, _size in list_entries(root)
        if entry.expires_at <= now
    )


def free_space(library_root: Path, wanted_bytes: int) -> int:
    """Delete the oldest entries until ``wanted_bytes`` are free. Return the bytes."""
    freed = 0
    for entry, size in list_entries(library_root):
        if freed >= wanted_bytes:
            break
        if delete_entry(library_root, entry.id):
            freed += size
    return freed


def restore_files(library_root: Path, entry: RecycleEntry) -> Path:
    """Move the files back. A second call after a crash moves the remaining files."""
    entry_dir = _entry_dir(library_root, entry.id)
    root = library_root.resolve()
    folder = (root / entry.folder).resolve()
    if folder == root or not folder.is_relative_to(root):
        msg = "The folder of the entry is outside of the library"
        raise RecycleBinError(msg)
    files = _files(entry_dir)
    folder.mkdir(parents=True, exist_ok=True)
    taken = [file.name for file in files if (folder / file.name).exists()]
    if taken:
        msg = f"The library already has the file {taken[0]}"
        raise RecycleBinError(msg)
    for file in files:
        file.rename(folder / file.name)
    return folder


def row_values(row: MovieFile | EpisodeFile) -> dict[str, Any]:
    """Column values of a file row for ``entry.json``. The download link is lost."""
    values = {
        column.key: getattr(row, column.key)
        for column in row.__table__.columns
        if column.key != "torrent_id"
    }
    return json.loads(json.dumps(values, default=str))
