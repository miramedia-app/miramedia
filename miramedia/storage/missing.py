"""Find imported files that are not on the disk any more.

The daily check stores its result in ``missing_since``, so a page can count the
missing files without a disk walk. A disk that is absent, does not answer, or is
empty (a mount point without its disk) gives no result for its files.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.config import MiraMediaConfig
from miramedia.database import background_session, release_session_before_external_io
from miramedia.disk_answer import require_disk_answer
from miramedia.exceptions import DiskNotAnsweringError
from miramedia.file_status import ImportOutcome
from miramedia.movies.models import MovieFile
from miramedia.movies.repository import MovieRepository
from miramedia.scheduler_tasks.locks import run_unless_locked
from miramedia.shows.models import EpisodeFile
from miramedia.shows.repository import ShowRepository
from miramedia.storage.repository import StorageHealthRepository
from miramedia.torrents.integrity import (
    IntegrityPathLayout,
    batch_resolve_episode_paths_async,
    batch_resolve_movie_paths_async,
)

log = logging.getLogger(__name__)

_CHUNK_SIZE = 200

type MediaKind = Literal["show", "movie"]


def _not_there(*folders: Path) -> bool | None:
    """``False`` when the folders of a file can be read, else ``None``."""
    for folder in folders:
        try:
            os.scandir(folder).close()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return None
    return False


def _has_content(root: Path) -> bool:
    try:
        with os.scandir(root) as entries:
            return next(entries, None) is not None
    except OSError:
        return False


async def _is_usable(root: Path) -> bool:
    try:
        await require_disk_answer(root)
    except DiskNotAnsweringError:
        return False
    return await asyncio.to_thread(_has_content, root)


async def _usable(
    libraries: dict[UUID, Path], roots: dict[Path, bool]
) -> dict[UUID, Path]:
    """Keep the files whose library folder answers. Examine each folder once."""
    for root in set(libraries.values()) - set(roots):
        roots[root] = await _is_usable(root)
        if not roots[root]:
            log.warning(
                "The library folder %s is absent, empty, or not readable. "
                "Its files are not examined.",
                root,
            )
    return {file_id: root for file_id, root in libraries.items() if roots[root]}


async def _find_episode_files(
    db: AsyncSession,
    file_ids: Collection[UUID],
    config: MiraMediaConfig,
    roots: dict[Path, bool],
) -> dict[UUID, bool | None]:
    layout = IntegrityPathLayout.from_config(config)
    files = await StorageHealthRepository(db).get_episode_files_by_ids(list(file_ids))
    repository = ShowRepository(db)
    contexts = await repository.batch_episodes_with_context(
        [file.episode_id for file in files.values()]
    )
    shows = await repository.get_shows_by_ids(
        list({context.show_id for context in contexts.values()})
    )
    await release_session_before_external_io(db)
    names = {"Default", *(library.name for library in config.misc.show_libraries)}
    libraries: dict[UUID, Path] = {}
    for file in files.values():
        context = contexts.get(file.episode_id)
        show = shows.get(context.show_id) if context else None
        # A name without a folder gives no answer: the default folder is a guess.
        if show and (show.library or "Default") in names:
            libraries[file.id] = layout._library_parent(show.library, for_show=True)
    examined = [files[file_id] for file_id in await _usable(libraries, roots)]
    paths = await batch_resolve_episode_paths_async(examined, contexts, shows, layout)

    def answers() -> dict[UUID, bool | None]:
        found: dict[UUID, bool | None] = {}
        for file in examined:
            context = contexts[file.episode_id]
            show = shows[context.show_id]
            found[file.id] = paths[file.id] is not None or _not_there(
                layout.show_root(show),
                layout.season_directory(show, context.season_number),
            )
        return found

    return await asyncio.to_thread(answers)


async def _find_movie_files(
    db: AsyncSession,
    file_ids: Collection[UUID],
    config: MiraMediaConfig,
    roots: dict[Path, bool],
) -> dict[UUID, bool | None]:
    layout = IntegrityPathLayout.from_config(config)
    files = await StorageHealthRepository(db).get_movie_files_by_ids(list(file_ids))
    movies = await MovieRepository(db).get_movies_by_ids(
        [file.movie_id for file in files.values()]
    )
    await release_session_before_external_io(db)
    names = {"Default", *(library.name for library in config.misc.movie_libraries)}
    libraries: dict[UUID, Path] = {}
    for file in files.values():
        movie = movies.get(file.movie_id)
        if movie and (movie.library or "Default") in names:
            libraries[file.id] = layout._library_parent(movie.library, for_show=False)
    examined = [files[file_id] for file_id in await _usable(libraries, roots)]
    paths = await batch_resolve_movie_paths_async(examined, movies, layout)

    def answers() -> dict[UUID, bool | None]:
        return {
            file.id: paths[file.id] is not None
            or _not_there(layout.movie_root(movies[file.movie_id]))
            for file in examined
        }

    return await asyncio.to_thread(answers)


async def look_on_disk(
    db: AsyncSession,
    kind: MediaKind,
    file_ids: Collection[UUID],
    config: MiraMediaConfig,
    roots: dict[Path, bool] | None = None,
) -> dict[UUID, bool | None]:
    """Whether each file is on the disk. ``None`` means that nobody can tell.

    ``roots`` keeps the answer of each library folder between calls.
    """
    find = _find_episode_files if kind == "show" else _find_movie_files
    found = await find(db, file_ids, config, {} if roots is None else roots)
    return {file_id: found.get(file_id) for file_id in file_ids}


async def _check_kind(
    kind: MediaKind, config: MiraMediaConfig, roots: dict[Path, bool]
) -> tuple[int, int, int]:
    model = EpisodeFile if kind == "show" else MovieFile
    checked = missing = unknown = 0
    last = UUID(int=0)
    while True:
        started = datetime.now(UTC)
        async with background_session() as db:
            file_ids = list(
                await db.scalars(
                    select(model.id)
                    .where(
                        model.import_status == ImportOutcome.imported, model.id > last
                    )
                    .order_by(model.id)
                    .limit(_CHUNK_SIZE)
                )
            )
            if not file_ids:
                return checked, missing, unknown
            last = file_ids[-1]
            found = await look_on_disk(db, kind, file_ids, config, roots)
            absent = [file_id for file_id, here in found.items() if here is False]
            present = [file_id for file_id, here in found.items() if here]
            await db.execute(
                update(model)
                .where(
                    model.id.in_(absent),
                    model.missing_since.is_(None),
                    model.import_status == ImportOutcome.imported,
                    # An import after the look can have brought the file back.
                    or_(
                        model.last_attempt_at.is_(None), model.last_attempt_at < started
                    ),
                )
                .values(missing_since=started)
            )
            await db.execute(
                update(model)
                .where(model.id.in_(present), model.missing_since.is_not(None))
                .values(missing_since=None)
            )
        checked += len(absent) + len(present)
        missing += len(absent)
        unknown += len(file_ids) - len(absent) - len(present)


async def _check() -> None:
    config = MiraMediaConfig()
    roots: dict[Path, bool] = {}
    counts = [await _check_kind(kind, config, roots) for kind in ("show", "movie")]
    checked, missing, unknown = (sum(values) for values in zip(*counts, strict=True))
    log.info(
        "Missing file check: %d examined, %d missing, %d not examined",
        checked,
        missing,
        unknown,
    )


async def check_missing_files() -> None:
    await run_unless_locked(
        "missing_files",
        _check,
        skip_message="The missing file check already runs; skipping this one",
    )
