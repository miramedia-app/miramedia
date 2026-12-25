from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NoReturn
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.encode import repository
from miramedia.encode.policy import normalize_container
from miramedia.imports.files import files_matching_stem
from miramedia.media_inventory import upsert_inventory_path
from miramedia.movies.models import Movie, MovieFile
from miramedia.naming import episode_file_stem, movie_file_stem
from miramedia.owned_tasks import settle_owned, wait_owned
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.torrents.mediainfo import MediaFileInfo, _quality_from_height
from miramedia.torrents.parsing import is_video_file, normalize_codec
from miramedia.torrents.quality_naming import NameParts
from miramedia.torrents.schemas import Quality

log = logging.getLogger(__name__)


def source_fingerprint(path: Path) -> tuple[int, int, int, int, int]:
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


class SourceChangedError(RuntimeError):
    """The library source changed while an encode was running."""


class EncodeRecoveryError(ValueError):
    """A publication manifest does not describe a safe recovery operation."""


class UncertainPublicationCommitError(RuntimeError):
    """Publication may have committed before the client lost the acknowledgement."""


def raise_recovery_error(message: str) -> NoReturn:
    raise EncodeRecoveryError(message)


def require_source_fingerprint(
    path: Path, expected: tuple[int, int, int, int, int]
) -> None:
    if source_fingerprint(path) != expected:
        raise SourceChangedError


def naming_tuple_taken(existing: tuple, new: tuple, self_id: UUID) -> bool:
    """Return true when another media row owns the target naming tuple."""
    return existing[0] != self_id and existing[1:] == new


def copying_backup_path(source: Path, job_id: UUID) -> Path:
    """Path for a job-owned partial backup while copy fallback is in progress."""
    return source.with_name(f".{source.name}.encode-{job_id.hex}.copying")


def _remove_owned_copying_backup(*, source: Path, job_id: UUID) -> bool:
    """Remove the job-owned .copying file when safe. Return True if none remains."""
    source = source.resolve(strict=False)
    parent = source.parent.resolve(strict=False)
    copying = copying_backup_path(source, job_id)
    if copying.parent.resolve(strict=False) != parent:
        return False
    if copying != copying.resolve(strict=False):
        return False
    if copying.is_symlink():
        return False
    if not copying.exists():
        return True
    if copying != copying_backup_path(source, job_id):
        return False
    try:
        copying.unlink()
    except OSError:
        return False
    return True


def _unlink_manifest_if_copying_clean(source: Path, job_id: UUID) -> None:
    manifest = source.parent / f".miramedia-encode-{job_id.hex}.json"
    if _remove_owned_copying_backup(source=source, job_id=job_id):
        manifest.unlink(missing_ok=True)


def _sidecar_moves(
    source: Path, dest: Path, *, exclude: set[Path]
) -> tuple[list[tuple[Path, Path]], bool]:
    """Sidecars of ``source`` with their new names, and True when another video
    with the same stem also uses them."""
    old_stem, new_stem = source.stem, dest.stem
    if old_stem == new_stem:
        return [], False
    matches = files_matching_stem(source.parent, old_stem)
    videos = [p for p in matches if p.resolve() not in exclude and is_video_file(p)]
    # A longer video name, such as "Film.Extended.mkv", owns its own sidecars.
    longer_prefixes = tuple(f"{p.stem}." for p in videos if p.stem != old_stem)
    moves = [
        (p, p.with_name(new_stem + p.name[len(old_stem) :]))
        for p in matches
        if p.resolve() not in exclude
        and not is_video_file(p)
        and not p.name.startswith(longer_prefixes)
    ]
    return moves, any(p.stem == old_stem for p in videos)


def _copy_shared_sidecars(source: Path, dest: Path) -> None:
    """Give the encoded video its own copy of sidecars that another video uses."""
    moves, shared = _sidecar_moves(source, dest, exclude={source})
    if not shared:
        return
    for original, target in moves:
        if target.exists():
            continue
        try:
            shutil.copy2(original, target)
        except OSError:
            log.warning("Could not copy sidecar %s for %s", original, dest.name)


def apply_on_disk(
    *,
    source: Path,
    working: Path,
    dest: Path,
    expected_source_stat: tuple[int, int, int] | None = None,
    job_id: UUID | None = None,
) -> Path:
    """Publish verified output and rename matching sidecars without video paths."""
    source = source.resolve()
    working = working.resolve()
    dest = dest.resolve()
    if source.parent != working.parent or source.parent != dest.parent:
        msg = "Encode source, working file, and destination must share a directory"
        raise ValueError(msg)
    if not source.is_file() or not working.is_file():
        msg = "Encode source or verified working file is missing"
        raise FileNotFoundError(msg)
    stat = source.stat()
    if (
        expected_source_stat is not None
        and (
            stat.st_ino,
            stat.st_mtime_ns,
            stat.st_size,
        )
        != expected_source_stat
    ):
        msg = "Source changed during encode"
        raise RuntimeError(msg)
    moves, shared = _sidecar_moves(source, dest, exclude={source, working, dest})
    if shared:
        # finalize_published_file copies them. The other video keeps the originals.
        moves = []
    if any(target == dest or target.exists() for _, target in moves):
        msg = "A renamed sidecar already exists"
        raise FileExistsError(msg)
    if dest.exists() and dest != source:
        msg = f"Encode destination already exists: {dest.name}"
        raise FileExistsError(msg)

    staged: list[tuple[Path, Path, Path]] = []
    if job_id is None:
        msg_0 = "Encode job id is required for recoverable publication"
        raise ValueError(msg_0)
    backup = source.with_name(f".{source.name}.encode-{job_id.hex}.backup")
    manifest = source.with_name(f".miramedia-encode-{job_id.hex}.json")
    if backup.exists():
        raise FileExistsError(backup)
    sidecar_pairs = [
        {
            "original": str(original),
            "target": str(target),
            "temp": str(
                original.with_name(f".{original.name}.encode-{job_id.hex}.tmp")
            ),
        }
        for original, target in moves
    ]
    manifest.write_text(
        json.dumps(
            {
                "job_id": str(job_id),
                "source": str(source),
                "dest": str(dest),
                "backup": str(backup),
                "sidecars": sidecar_pairs,
            }
        )
    )
    published = False
    try:
        for original, target in moves:
            temp = original.with_name(f".{original.name}.encode-{job_id.hex}.tmp")
            if temp.exists():
                raise FileExistsError(temp)  # noqa: TRY301
            original.replace(temp)
            staged.append((temp, target, original))
        copying = copying_backup_path(source, job_id)
        try:
            os.link(source, backup)
        except OSError:
            _remove_owned_copying_backup(source=source, job_id=job_id)
            try:
                shutil.copy2(source, copying)
                copying.replace(backup)
            except BaseException:
                _remove_owned_copying_backup(source=source, job_id=job_id)
                raise
        working.replace(dest)
        published = True
        for temp, target, _original in staged:
            temp.replace(target)
    except BaseException:
        if published and dest != source:
            dest.unlink(missing_ok=True)
        _restore_backup(source=source, dest=dest, backup=backup)
        for temp, target, original in reversed(staged):
            restore = target if target.exists() else temp
            if restore.exists():
                if restore != original:
                    restore.replace(original)
        _unlink_manifest_if_copying_clean(source, job_id)
        raise
    return dest


def _validated_manifest(
    *,
    source: Path,
    job_id: UUID,
    expected_dest: Path | None = None,
) -> tuple[Path, Path, list[tuple[Path, Path, Path]]]:
    if source.is_symlink():
        raise_recovery_error("Encode recovery source is a symlink")
    source = source.resolve(strict=False)
    parent = source.parent
    manifest = parent / f".miramedia-encode-{job_id.hex}.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise_recovery_error("Encode recovery manifest is missing or unsafe")
    try:
        data = json.loads(manifest.read_text())
    except (OSError, json.JSONDecodeError):
        raise_recovery_error("Encode recovery manifest is invalid")
    if not isinstance(data, dict) or UUID(str(data.get("job_id", ""))) != job_id:
        raise_recovery_error("Encode recovery manifest job does not match")

    def local_path(value: object, label: str) -> Path:
        if not isinstance(value, str):
            raise_recovery_error(f"Encode recovery {label} path is invalid")
        path = Path(value)
        if not path.is_absolute() or path != path.resolve(strict=False):
            raise_recovery_error(f"Encode recovery {label} path is not canonical")
        if path.parent.resolve(strict=False) != parent or path.is_symlink():
            raise_recovery_error(f"Encode recovery {label} path escapes source parent")
        return path

    manifest_source = local_path(data.get("source"), "source")
    if manifest_source != source:
        raise_recovery_error("Encode recovery source does not match job source")
    dest = local_path(data.get("dest"), "destination")
    if dest != source and dest.suffix.lower() not in {".mkv", ".mp4"}:
        raise_recovery_error("Encode recovery destination has an unsupported extension")
    if expected_dest is not None and dest != expected_dest.resolve(strict=False):
        raise_recovery_error(
            "Encode recovery destination does not match committed file"
        )
    backup = local_path(data.get("backup"), "backup")
    if backup != parent / f".{source.name}.encode-{job_id.hex}.backup":
        raise_recovery_error("Encode recovery backup does not match job")
    expected_copying = copying_backup_path(source, job_id)
    raw_copying = data.get("copying_backup")
    if raw_copying is not None:
        copying = local_path(raw_copying, "copying backup")
        if copying != expected_copying:
            raise_recovery_error("Encode recovery copying backup does not match job")
    raw_sidecars = data.get("sidecars")
    if not isinstance(raw_sidecars, list):
        raise_recovery_error("Encode recovery sidecars are invalid")
    sidecars: list[tuple[Path, Path, Path]] = []
    seen: set[Path] = {source, dest, backup}
    for item in raw_sidecars:
        if not isinstance(item, dict) or set(item) != {"original", "target", "temp"}:
            raise_recovery_error("Encode recovery sidecar entry is invalid")
        original = local_path(item["original"], "sidecar")
        target = local_path(item["target"], "sidecar target")
        temp = local_path(item["temp"], "sidecar temp")
        if not original.name.startswith(source.stem + "."):
            raise_recovery_error("Encode recovery sidecar is not based on source name")
        tail = original.name[len(source.stem) :]
        if target.name != dest.stem + tail:
            raise_recovery_error(
                "Encode recovery sidecar target does not match destination"
            )
        if temp.name != f".{original.name}.encode-{job_id.hex}.tmp":
            raise_recovery_error("Encode recovery sidecar temp does not match job")
        if original in seen or target in seen or temp in seen:
            raise_recovery_error("Encode recovery sidecar paths are not unique")
        seen.update((original, target, temp))
        sidecars.append((original, target, temp))
    return dest, backup, sidecars


def _restore_backup(*, source: Path, dest: Path, backup: Path) -> None:
    """Put the original back. A crash at any point leaves its bytes at a known name."""
    if not backup.exists():
        return
    if dest == source or not source.exists():
        backup.replace(source)
    # A rename between two hard links of one file does nothing, so the name can remain.
    backup.unlink(missing_ok=True)


def _restore_published_file(
    *, source: Path, dest: Path, backup: Path, sidecars: list[tuple[Path, Path, Path]]
) -> None:
    states = []
    for original, target, temp in sidecars:
        original_exists, target_exists, temp_exists = (
            path.exists() for path in (original, target, temp)
        )
        if original_exists and (target_exists or temp_exists):
            raise_recovery_error("Encode recovery sidecar state is ambiguous")
        if target_exists and temp_exists:
            raise_recovery_error(
                "Encode recovery sidecar has both staged and published copies"
            )
        states.append((original, target, temp, target_exists, temp_exists))
    if dest != source and dest.exists() and not backup.exists():
        raise_recovery_error("Encode recovery destination has no source backup")
    if not source.exists() and not backup.exists():
        message = "Encode recovery has no source or backup"
        raise FileNotFoundError(message)

    for original, target, temp, target_exists, temp_exists in reversed(states):
        candidate = target if target_exists else temp if temp_exists else None
        if candidate is not None:
            candidate.replace(original)
    # A second run accepts the output only while the backup exists, so delete it first.
    if dest != source:
        dest.unlink(missing_ok=True)
    _restore_backup(source=source, dest=dest, backup=backup)


def rollback_published_file(*, source: Path, dest: Path, job_id: UUID) -> None:
    """Restore only paths recorded in a validated publication manifest."""
    source = Path(source)
    if source.is_symlink():
        raise_recovery_error("Encode recovery source is a symlink")
    source = source.resolve(strict=False)
    dest, backup, sidecars = _validated_manifest(
        source=source, job_id=job_id, expected_dest=dest
    )
    _restore_published_file(source=source, dest=dest, backup=backup, sidecars=sidecars)
    _unlink_manifest_if_copying_clean(source, job_id)


def finalize_published_file(*, source: Path, job_id: UUID, expected_dest: Path) -> None:
    """Remove the original and backup only after a validated DB commit."""
    source = Path(source)
    if source.is_symlink():
        raise_recovery_error("Encode recovery source is a symlink")
    source = source.resolve(strict=False)
    dest, backup, _sidecars = _validated_manifest(
        source=source, job_id=job_id, expected_dest=expected_dest
    )
    if not dest.is_file() or dest.is_symlink():
        raise_recovery_error("Encode recovery destination is missing or unsafe")
    _copy_shared_sidecars(source, dest)
    if dest != source and source.exists():
        source.unlink()
    backup.unlink(missing_ok=True)
    _unlink_manifest_if_copying_clean(source, job_id)


def recover_interrupted_publish(*, source: Path, job_id: UUID) -> None:
    """Restore a published file from a validated same-directory manifest."""
    source = Path(source)
    if source.is_symlink():
        raise_recovery_error("Encode recovery source is a symlink")
    source = source.resolve(strict=False)
    manifest = source.parent / f".miramedia-encode-{job_id.hex}.json"
    if not manifest.exists() and not manifest.is_symlink():
        return
    dest, backup, sidecars = _validated_manifest(source=source, job_id=job_id)
    if not _remove_owned_copying_backup(source=source, job_id=job_id):
        return
    _restore_published_file(source=source, dest=dest, backup=backup, sidecars=sidecars)
    _unlink_manifest_if_copying_clean(source, job_id)


@dataclass(frozen=True)
class _PublicationSnapshot:
    """Plain publication inputs. No ORM object leaves the event-loop task."""

    dest: Path
    media_type: Literal["movie", "show"]
    quality: Quality
    codec: str
    hdr: bool
    file_id: UUID
    parent_id: UUID
    naming_source: str
    variant: str
    extra: str
    stem: str
    extension: str
    season_number: int | None = None
    episode_number: int | None = None


@dataclass
class _CommitPhase:
    value: str = "persist"


def _encoded_names(
    source: Path, output_info: MediaFileInfo
) -> tuple[Quality, str, str]:
    quality = _quality_from_height(output_info.height)
    codec = normalize_codec(output_info.video_codec)
    container = normalize_container(output_info.container)
    extension = (
        ".mkv"
        if container == "mkv"
        else ".mp4"
        if container == "mp4"
        else source.suffix
    )
    return quality, codec, extension


def _name_parts(
    *, codec: str, hdr: bool, source: str, variant: str, extra: str
) -> NameParts:
    return NameParts(codec=codec, hdr=hdr, source=source, variant=variant, extra=extra)


def _identity_changed(
    message: str = "Encode file identity changed before publication commit",
) -> NoReturn:
    raise ValueError(message)


async def _movie_snapshot(
    db: AsyncSession, file_id: UUID, source: Path, output_info: MediaFileInfo
) -> _PublicationSnapshot:
    row = await db.get(MovieFile, file_id)
    if row is None:
        msg = "Movie file no longer exists"
        raise ValueError(msg)
    movie = await db.get(Movie, row.movie_id)
    if movie is None:
        msg = "Movie no longer exists"
        raise ValueError(msg)
    quality, codec, extension = _encoded_names(source, output_info)
    stem = movie_file_stem(
        movie,
        quality,
        _name_parts(
            codec=codec,
            hdr=output_info.hdr,
            source=row.source,
            variant=row.variant,
            extra=row.extra,
        ),
    )
    new_tuple = (row.movie_id, quality, codec, row.variant, row.extra)
    peers = (
        await db.execute(
            select(
                MovieFile.id,
                MovieFile.movie_id,
                MovieFile.quality,
                MovieFile.codec,
                MovieFile.variant,
                MovieFile.extra,
            ).where(MovieFile.movie_id == row.movie_id, MovieFile.id != file_id)
        )
    ).all()
    if any(
        naming_tuple_taken(
            (
                peer.id,
                peer.movie_id,
                peer.quality,
                peer.codec,
                peer.variant,
                peer.extra,
            ),
            new_tuple,
            row.id,
        )
        for peer in peers
    ):
        msg = "Another movie file already has the target naming tuple"
        raise ValueError(msg)
    return _PublicationSnapshot(
        dest=source.with_name(stem + extension),
        media_type="movie",
        quality=quality,
        codec=codec,
        hdr=output_info.hdr,
        file_id=row.id,
        parent_id=row.movie_id,
        naming_source=row.source,
        variant=row.variant,
        extra=row.extra,
        stem=stem,
        extension=extension,
    )


async def _episode_snapshot(
    db: AsyncSession, file_id: UUID, source: Path, output_info: MediaFileInfo
) -> _PublicationSnapshot:
    row = await db.get(EpisodeFile, file_id)
    if row is None:
        msg = "Episode file no longer exists"
        raise ValueError(msg)
    episode = await db.get(Episode, row.episode_id)
    if episode is None:
        msg = "Episode no longer exists"
        raise ValueError(msg)
    season = await db.get(Season, episode.season_id)
    show = await db.get(Show, season.show_id) if season else None
    if season is None or show is None:
        msg = "Show or season no longer exists"
        raise ValueError(msg)
    quality, codec, extension = _encoded_names(source, output_info)
    stem = episode_file_stem(
        show,
        season_number=season.number,
        episode_number=episode.number,
        quality=quality,
        parts=_name_parts(
            codec=codec,
            hdr=output_info.hdr,
            source=row.source,
            variant=row.variant,
            extra=row.extra,
        ),
    )
    new_tuple = (row.episode_id, quality, codec, row.variant, row.extra)
    peers = (
        await db.execute(
            select(
                EpisodeFile.id,
                EpisodeFile.episode_id,
                EpisodeFile.quality,
                EpisodeFile.codec,
                EpisodeFile.variant,
                EpisodeFile.extra,
            ).where(EpisodeFile.episode_id == row.episode_id, EpisodeFile.id != file_id)
        )
    ).all()
    if any(
        naming_tuple_taken(
            (
                peer.id,
                peer.episode_id,
                peer.quality,
                peer.codec,
                peer.variant,
                peer.extra,
            ),
            new_tuple,
            row.id,
        )
        for peer in peers
    ):
        msg = "Another episode file already has the target naming tuple"
        raise ValueError(msg)
    return _PublicationSnapshot(
        dest=source.with_name(stem + extension),
        media_type="show",
        quality=quality,
        codec=codec,
        hdr=output_info.hdr,
        file_id=row.id,
        parent_id=row.episode_id,
        naming_source=row.source,
        variant=row.variant,
        extra=row.extra,
        stem=stem,
        extension=extension,
        season_number=season.number,
        episode_number=episode.number,
    )


async def _revalidate_movie(
    db: AsyncSession,
    file_id: UUID,
    source: Path,
    output_info: MediaFileInfo,
    snapshot: _PublicationSnapshot,
) -> MovieFile:
    row = await db.get(MovieFile, file_id)
    if row is None:
        msg = "Movie file no longer exists"
        raise ValueError(msg)
    movie = await db.get(Movie, row.movie_id)
    if movie is None:
        msg = "Movie no longer exists"
        raise ValueError(msg)
    quality, codec, extension = _encoded_names(source, output_info)
    stem = movie_file_stem(
        movie,
        quality,
        _name_parts(
            codec=codec,
            hdr=output_info.hdr,
            source=row.source,
            variant=row.variant,
            extra=row.extra,
        ),
    )
    current = (
        row.id,
        row.movie_id,
        row.source,
        row.variant,
        row.extra,
        stem,
        extension,
    )
    expected = (
        snapshot.file_id,
        snapshot.parent_id,
        snapshot.naming_source,
        snapshot.variant,
        snapshot.extra,
        snapshot.stem,
        snapshot.extension,
    )
    if current != expected or source.with_name(stem + extension) != snapshot.dest:
        _identity_changed()
    new_tuple = (row.movie_id, quality, codec, row.variant, row.extra)
    peers = (
        await db.execute(
            select(
                MovieFile.id,
                MovieFile.movie_id,
                MovieFile.quality,
                MovieFile.codec,
                MovieFile.variant,
                MovieFile.extra,
            ).where(MovieFile.movie_id == row.movie_id, MovieFile.id != file_id)
        )
    ).all()
    if any(
        naming_tuple_taken(
            (
                peer.id,
                peer.movie_id,
                peer.quality,
                peer.codec,
                peer.variant,
                peer.extra,
            ),
            new_tuple,
            row.id,
        )
        for peer in peers
    ):
        msg = "Another movie file already has the target naming tuple"
        raise ValueError(msg)
    return row


async def _revalidate_episode(
    db: AsyncSession,
    file_id: UUID,
    source: Path,
    output_info: MediaFileInfo,
    snapshot: _PublicationSnapshot,
) -> EpisodeFile:
    row = await db.get(EpisodeFile, file_id)
    if row is None:
        msg = "Episode file no longer exists"
        raise ValueError(msg)
    episode = await db.get(Episode, row.episode_id)
    if episode is None:
        msg = "Episode no longer exists"
        raise ValueError(msg)
    season = await db.get(Season, episode.season_id)
    show = await db.get(Show, season.show_id) if season else None
    if season is None or show is None:
        msg = "Show or season no longer exists"
        raise ValueError(msg)
    quality, codec, extension = _encoded_names(source, output_info)
    stem = episode_file_stem(
        show,
        season_number=season.number,
        episode_number=episode.number,
        quality=quality,
        parts=_name_parts(
            codec=codec,
            hdr=output_info.hdr,
            source=row.source,
            variant=row.variant,
            extra=row.extra,
        ),
    )
    current = (
        row.id,
        row.episode_id,
        row.source,
        row.variant,
        row.extra,
        season.number,
        episode.number,
        stem,
        extension,
    )
    expected = (
        snapshot.file_id,
        snapshot.parent_id,
        snapshot.naming_source,
        snapshot.variant,
        snapshot.extra,
        snapshot.season_number,
        snapshot.episode_number,
        snapshot.stem,
        snapshot.extension,
    )
    if current != expected or source.with_name(stem + extension) != snapshot.dest:
        _identity_changed()
    new_tuple = (row.episode_id, quality, codec, row.variant, row.extra)
    peers = (
        await db.execute(
            select(
                EpisodeFile.id,
                EpisodeFile.episode_id,
                EpisodeFile.quality,
                EpisodeFile.codec,
                EpisodeFile.variant,
                EpisodeFile.extra,
            ).where(EpisodeFile.episode_id == row.episode_id, EpisodeFile.id != file_id)
        )
    ).all()
    if any(
        naming_tuple_taken(
            (
                peer.id,
                peer.episode_id,
                peer.quality,
                peer.codec,
                peer.variant,
                peer.extra,
            ),
            new_tuple,
            row.id,
        )
        for peer in peers
    ):
        msg = "Another episode file already has the target naming tuple"
        raise ValueError(msg)
    return row


def _write_output_metadata(
    row: MovieFile | EpisodeFile, snapshot: _PublicationSnapshot
) -> None:
    row.quality = snapshot.quality
    row.codec = snapshot.codec
    row.hdr = snapshot.hdr
    row.sha1 = None
    if row.import_error and "sha1" in row.import_error.lower():
        row.import_error = None


def _publish_verified(
    *,
    source: Path,
    working: Path,
    dest: Path,
    expected_source_stat: tuple[int, int, int] | None,
    expected_source_fingerprint: tuple[int, int, int, int, int] | None,
    job_id: UUID,
) -> tuple[Path, int]:
    """Publish on a worker thread. Arguments are paths and value snapshots."""
    if expected_source_fingerprint is not None:
        require_source_fingerprint(source, expected_source_fingerprint)
    published = apply_on_disk(
        source=source,
        working=working,
        dest=dest,
        expected_source_stat=expected_source_stat,
        job_id=job_id,
    )
    return published, published.stat().st_size


def _restore_after_failed_publish(*, source: Path, dest: Path, job_id: UUID) -> None:
    """Restore from the publication manifest.

    When the owned copying file cannot be removed, keep the manifest and do not
    delete the published target.
    """
    if not _remove_owned_copying_backup(source=source, job_id=job_id):
        return
    rollback_published_file(source=source, dest=dest, job_id=job_id)


def _task_result[T](task: asyncio.Task[T]) -> T | None:
    if not task.done() or task.cancelled():
        return None
    if task.exception() is not None:
        return None
    return task.result()


# asyncpg has no default command timeout and long queries are legitimate, so
# only this recovery rollback is bounded.
ROLLBACK_TIMEOUT_SECONDS = 10.0


async def _bounded_rollback(db: AsyncSession) -> None:
    try:
        async with asyncio.timeout(ROLLBACK_TIMEOUT_SECONDS):
            await db.rollback()
    except TimeoutError:
        pass
    else:
        return
    log.error(
        "Encode publication rollback did not finish within %.0f s; "
        "invalidating the connection",
        ROLLBACK_TIMEOUT_SECONDS,
    )
    # Invalidation discards the connection instead of returning it to the pool.
    await db.invalidate()


async def _rollback_db(db: AsyncSession) -> asyncio.CancelledError | None:
    """Roll back in an owned task; caller cancellation cannot interrupt it.

    Rollback failure is ignored: the caller restores the file and re-raises
    its own error. Return a cancellation that came during the rollback.
    """
    task = asyncio.create_task(_bounded_rollback(db))
    cancelled = await settle_owned(task)
    if not task.cancelled() and task.exception() is not None:
        log.warning(
            "Encode publication rollback failed (%s)", type(task.exception()).__name__
        )
    return cancelled


async def _restore_owned(
    owned: list[asyncio.Task[object]],
    *,
    source: Path,
    dest: Path,
    job_id: UUID,
) -> asyncio.CancelledError | None:
    """Put the source back. Raise the error of the restore, which comes first."""
    task: asyncio.Task[None] = asyncio.create_task(
        asyncio.to_thread(
            _restore_after_failed_publish,
            source=source,
            dest=dest,
            job_id=job_id,
        )
    )
    owned.append(task)
    cancelled = await settle_owned(task, label=f"The restore of {source}")
    task.result()
    return cancelled


async def _persist_publication(
    db: AsyncSession,
    *,
    kind: Literal["movie", "episode"],
    file_id: UUID,
    source: Path,
    output_info: MediaFileInfo,
    snapshot: _PublicationSnapshot,
    dest: Path,
    output_size: int,
    job_id: UUID,
    phase: _CommitPhase,
) -> None:
    if kind == "movie":
        row = await _revalidate_movie(db, file_id, source, output_info, snapshot)
    else:
        row = await _revalidate_episode(db, file_id, source, output_info, snapshot)
    _write_output_metadata(row, snapshot)
    await upsert_inventory_path(
        db,
        file_id=file_id,
        kind="video",
        media_type=snapshot.media_type,
        path=dest,
    )
    await repository.finish(
        db,
        job_id,
        status="completed",
        output_size=output_size,
    )
    await db.flush()
    phase.value = "commit"
    await db.commit()
    phase.value = "committed"


async def commit_encoded_file(
    *,
    db: AsyncSession,
    kind: Literal["movie", "episode"],
    file_id: UUID,
    source: Path,
    working: Path,
    output_info: MediaFileInfo,
    expected_source_fingerprint: tuple[int, int, int, int, int] | None = None,
    expected_source_stat: tuple[int, int, int] | None = None,
    job_id: UUID,
) -> Path:
    if kind == "movie":
        snapshot = await _movie_snapshot(db, file_id, source, output_info)
    else:
        snapshot = await _episode_snapshot(db, file_id, source, output_info)
    # End the read transaction before the copy. Do not keep dirty ORM state.
    await db.rollback()

    # Strong reference: the event loop does not keep the task alive by itself.
    owned: list[asyncio.Task[object]] = []
    publish_task: asyncio.Task[tuple[Path, int]] = asyncio.create_task(
        asyncio.to_thread(
            _publish_verified,
            source=source,
            working=working,
            dest=snapshot.dest,
            expected_source_stat=expected_source_stat,
            expected_source_fingerprint=expected_source_fingerprint,
            job_id=job_id,
        )
    )
    owned.append(publish_task)
    try:
        dest, output_size = await wait_owned(
            publish_task, label=f"The publication of {snapshot.dest}"
        )
    except asyncio.CancelledError:
        published = _task_result(publish_task)
        if published is not None:
            await _restore_owned(owned, source=source, dest=published[0], job_id=job_id)
        raise

    phase = _CommitPhase()
    try:
        await _persist_publication(
            db,
            kind=kind,
            file_id=file_id,
            source=source,
            output_info=output_info,
            snapshot=snapshot,
            dest=dest,
            output_size=output_size,
            job_id=job_id,
            phase=phase,
        )
    except asyncio.CancelledError:
        if phase.value in {"commit", "committed"}:
            raise
        await _rollback_db(db)
        await _restore_owned(owned, source=source, dest=dest, job_id=job_id)
        raise
    except UncertainPublicationCommitError:
        raise
    except Exception as exc:
        cancelled = await _rollback_db(db)
        if phase.value in {"commit", "committed"}:
            if cancelled is not None:
                raise cancelled from exc
            msg = "Encode publication commit outcome is uncertain"
            raise UncertainPublicationCommitError(msg) from exc
        interrupted = await _restore_owned(
            owned, source=source, dest=dest, job_id=job_id
        )
        cancelled = cancelled or interrupted
        if cancelled is not None:
            raise cancelled from exc
        raise
    return dest
