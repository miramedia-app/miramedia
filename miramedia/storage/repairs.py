"""Repair one library record at a time, with a new check and an audit record."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from uuid import UUID

from miramedia.config import MiraMediaConfig
from miramedia.exceptions import ConflictError, NotFoundError
from miramedia.logs.models import ActivityLog
from miramedia.media_mutation_lock import mutate_media_files
from miramedia.movies.schemas import MovieId
from miramedia.movies.service import MovieService
from miramedia.shows.service import ShowService
from miramedia.storage.missing import look_on_disk
from miramedia.storage.schemas import (
    RepairAction,
    StorageHealthFile,
    StorageMediaType,
)
from miramedia.storage.service import StorageHealthService
from miramedia.torrents.schemas import MediaType
from miramedia.torrents.service import TorrentService

log = logging.getLogger(__name__)

REPAIRS: dict[str, tuple[RepairAction, ...]] = {
    "missing": ("remove_record",),
    "orphaned": ("remove_record",),
    "corrupt": ("accept_checksum", "dismiss_mismatch"),
}

_AUDIT_TEXT: dict[RepairAction, str] = {
    "remove_record": "removed the record of a file that is not on the disk",
    "accept_checksum": "accepted the changed content of a file",
    "dismiss_mismatch": "dismissed the checksum error of a file",
}


class StorageRepairService:
    def __init__(
        self,
        health: StorageHealthService,
        torrent_service: TorrentService,
        show_service: ShowService,
        movie_service: MovieService,
    ) -> None:
        self.health = health
        self.torrent_service = torrent_service
        self.show_service = show_service
        self.movie_service = movie_service

    async def repair(
        self,
        *,
        media_type: StorageMediaType,
        file_id: UUID,
        action: RepairAction,
        user_id: UUID,
    ) -> None:
        file = await self.health.get_file(media_type=media_type, file_id=file_id)
        if action not in REPAIRS.get(file.state, ()):
            msg = f"The file is {file.state} now. This repair does not apply to it."
            raise ConflictError(msg)
        if action == "remove_record":
            await self._remove_record(file, user_id)
            return
        self._audit(file, action, user_id)
        clear: Callable[..., Awaitable[object]] = (
            self.torrent_service.rebaseline_file
            if action == "accept_checksum"
            else self.torrent_service.dismiss_mismatch
        )
        await clear(
            media_type=MediaType(media_type),
            file_id=file_id,
            show_service=self.show_service,
            movie_service=self.movie_service,
        )
        await self.health.db.commit()

    async def _remove_record(self, file: StorageHealthFile, user_id: UUID) -> None:
        db = self.health.db
        is_show = file.media_type == "show"
        if is_show:
            row = await self.show_service.show_repository.get_episode_file_by_id(
                file.file_id
            )
            lock_id = row.episode_id if row else None
        else:
            lock_id = file.media_id
        if lock_id is None:
            msg = f"Storage health file {file.file_id} was not found"
            raise NotFoundError(msg)

        async def remove() -> None:
            found = await look_on_disk(
                db, file.media_type, [file.file_id], MiraMediaConfig()
            )
            if found[file.file_id] is None:
                msg = "The library folder is absent, empty, or not readable."
                raise ConflictError(msg)
            if found[file.file_id]:
                msg = "The file is on the disk. The record stays."
                raise ConflictError(msg)
            self._audit(file, "remove_record", user_id)
            if is_show:
                await self.show_service.delete_episode_file(
                    file.file_id, delete_from_disk=False
                )
            else:
                movie = await self.movie_service.get_movie_by_id(MovieId(file.media_id))
                await self.movie_service.delete_movie_file(
                    movie, file.file_id, delete_from_disk=False
                )

        await mutate_media_files(
            db, "episode" if is_show else "movie", [lock_id], remove
        )

    def _audit(
        self, file: StorageHealthFile, action: RepairAction, user_id: UUID
    ) -> None:
        """Add the audit record to the transaction of the repair."""
        title = " ".join(filter(None, (file.media_title, file.episode)))
        self.health.db.add(
            ActivityLog(
                level="INFO",
                module=__name__,
                message=f"User {user_id} {_AUDIT_TEXT[action]}: {title}",
                extra={
                    "action": action,
                    "user_id": str(user_id),
                    "media_type": file.media_type,
                    "file_id": str(file.file_id),
                    "state": file.state,
                    "quality": file.quality.name,
                    "variant": file.variant_tag,
                    "sha1": file.sha1,
                    "import_error": file.import_error,
                },
            )
        )
