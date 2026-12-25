"""Put one video file into the library as the file of an episode or a movie."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from miramedia import database
from miramedia.disk_scan import invalidate_disk_scan_cache
from miramedia.file_status import ImportOutcome
from miramedia.imports.files import (
    DiskSpaceError,
    ImportConflictError,
    files_matching_stem,
    find_renamed_duplicate,
    find_slot_conflict,
    link_subtitles,
    link_video,
    rename_media_slot,
    slot_conflict_message,
)
from miramedia.movies.schemas import MovieFile
from miramedia.shows.schemas import EpisodeFile
from miramedia.torrents.mediainfo import analyze_async
from miramedia.torrents.parsing import (
    SubtitleInfo,
    is_video_file,
    normalize_codec,
    normalize_source,
    parse_release,
)
from miramedia.torrents.quality_naming import NameParts
from miramedia.torrents.schemas import Quality, TorrentId

log = logging.getLogger(__name__)

type FileRow = EpisodeFile | MovieFile


@dataclass(frozen=True, kw_only=True)
class FileOwner:
    """The episode or movie that gets the file. ``folder`` reads the disk."""

    db: AsyncSession
    folder: Callable[[], Path]
    rows: Callable[[], Awaitable[Sequence[FileRow]]]
    stem: Callable[[Quality, NameParts], str]
    # Each name that a file can have, best first. An old template or an old
    # version made other names.
    stem_candidates: Callable[[Quality, NameParts], Sequence[str]]
    match_subtitle: Callable[[Path], SubtitleInfo | None]
    add_row: Callable[[dict[str, Any]], Awaitable[UUID]]
    finalize_row: Callable[..., Awaitable[None]]
    after_import: Callable[[UUID], Awaitable[None]]


def _make_folder(owner: FileOwner) -> Path:
    folder = owner.folder()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _in_folder(file: Path, folder: Path) -> bool:
    return file.parent.resolve() == folder.resolve()


def _find_same_content(
    owner: FileOwner, folder: Path, source_file: Path, rows: Sequence[FileRow]
) -> tuple[FileRow, str] | None:
    """The row whose file on the disk has the content of ``source_file``, with
    the present name of that file."""
    paths: dict[UUID, Path] = {}
    found: dict[UUID, tuple[FileRow, str]] = {}
    for row in rows:
        for stem in owner.stem_candidates(row.quality, NameParts.from_row(row)):
            videos = [p for p in files_matching_stem(folder, stem) if is_video_file(p)]
            if videos:
                paths[row.id] = videos[0]
                found[row.id] = (row, stem)
                break
    same = find_renamed_duplicate(source_file, paths)
    if same is None:
        return None
    # Two copies in the library folder are two files, also with the same size.
    if _in_folder(source_file, folder) and not paths[same].samefile(source_file):
        return None
    return found[same]


async def import_single_file(
    owner: FileOwner,
    *,
    source_file: Path,
    subtitle_files: Sequence[Path] = (),
    torrent_id: TorrentId | None,
    source_info_hash: str | None = None,
    variant: str = "",
    quality: Quality | None = None,
    existing_file_id: UUID | None = None,
) -> tuple[ImportOutcome, str | None]:
    """Link ``source_file`` into the folder of ``owner`` and write its row.

    The codec, HDR, source, and (without ``quality``) the quality come from the
    file itself. ``variant`` is the free text of the user. ``subtitle_files`` can
    be the subtitles of a full season: files that do not match are ignored.
    ``existing_file_id`` is the row that a download made before. Without it, the
    import adds a row.
    """

    async def release_session() -> None:
        # Each step below can take minutes. Do not keep a transaction open.
        await database.release_session_before_external_io(owner.db)

    try:
        folder = await asyncio.to_thread(_make_folder, owner)
    except Exception as exc:  # noqa: BLE001
        return ImportOutcome.failed_io, f"Could not make the folder: {exc}"

    await release_session()
    info = await analyze_async(source_file, fallback_title=source_file.name)
    release = parse_release(source_file.name)
    quality = info.quality if quality is None else quality
    codec = normalize_codec(info.video_codec or release.video_codec)

    rows = [row for row in await owner.rows() if row.id != existing_file_id]
    await release_session()

    # The library can have this content already under an older name. Then change
    # the name and the row, and do not make a second copy. The row of a download
    # must stay the same row, so this applies only without ``existing_file_id``.
    same = None
    if existing_file_id is None:
        same = await asyncio.to_thread(
            _find_same_content, owner, folder, source_file, rows
        )
    others = [row for row in rows if same is None or row is not same[0]]

    # A number keeps two files with the same properties apart.
    taken = {(row.quality, row.codec, row.variant, row.extra) for row in others}
    extra, number = "", 2
    while (quality, codec, variant, extra) in taken:
        extra, number = str(number), number + 1

    parts = NameParts(
        codec=codec,
        hdr=bool(info.hdr),
        source=normalize_source(release.source),
        variant=variant,
        extra=extra,
    )
    values = {
        "quality": quality,
        "codec": parts.codec,
        "hdr": parts.hdr,
        "source": parts.source,
        "variant": parts.variant,
        "extra": parts.extra,
    }
    stem = owner.stem(quality, parts)

    conflict = await asyncio.to_thread(
        find_slot_conflict,
        folder,
        source_file,
        stem,
        [
            owner.stem_candidates(row.quality, NameParts.from_row(row))
            for row in others
            if row.import_status == ImportOutcome.imported
        ],
    )
    if conflict is not None:
        return ImportOutcome.failed_io, slot_conflict_message(conflict)

    # A scan can find the file in the library folder itself. A new link there
    # would leave the old name as a visible copy, so the file gets a new name.
    old_stem = same[1] if same is not None else None
    if _in_folder(source_file, folder):
        old_stem = source_file.stem
    try:
        if old_stem is not None:
            await asyncio.to_thread(rename_media_slot, folder, old_stem, stem)
        else:
            await asyncio.to_thread(
                link_video, source_file, folder / f"{stem}{source_file.suffix}"
            )
            await asyncio.to_thread(
                partial(
                    link_subtitles,
                    subtitle_files,
                    match=owner.match_subtitle,
                    target_for=lambda sub, n: folder / f"{stem}{sub.suffix(n)}",
                )
            )
    except (DiskSpaceError, ImportConflictError) as exc:
        return ImportOutcome.failed_io, str(exc)

    file_id = existing_file_id if same is None else same[0].id
    if file_id is not None:
        await owner.finalize_row(
            file_id=file_id, status=ImportOutcome.imported, **values
        )
    else:
        now = datetime.now(UTC)
        file_id = await owner.add_row(
            values
            | {
                "torrent_id": torrent_id,
                "source_info_hash": source_info_hash,
                "import_status": ImportOutcome.imported,
                "imported_at": now,
                "last_attempt_at": now,
                "attempt_count": 1,
            }
        )
    await owner.after_import(file_id)
    invalidate_disk_scan_cache()
    return ImportOutcome.imported, None
