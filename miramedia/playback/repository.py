from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, NamedTuple
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    case,
    delete,
    func,
    or_,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import Insert, Update

from miramedia.auth.db import User
from miramedia.library_access import limited_show_libraries
from miramedia.media_inventory import find_inventory_path
from miramedia.movies.models import Movie, MovieFile
from miramedia.movies.schemas import MovieId
from miramedia.naming import format_episode_label
from miramedia.playback.bulk import (
    BULK_CHUNK_SIZE as _BULK_CHUNK_SIZE,
)
from miramedia.playback.bulk import (
    UserFileKey,
    UserMediaKey,
)
from miramedia.playback.bulk import (
    chunked as _chunked,
)
from miramedia.playback.completion import is_overtaken
from miramedia.playback.models import MediaWatchState as MediaWatchStateRow
from miramedia.playback.models import PlaybackProgress as PlaybackProgressRow
from miramedia.playback.models import WatchStateSource
from miramedia.playback.schemas import (
    ContinueWatchingItem,
    MediaKind,
    PlaybackProgress,
    UpNextItem,
    WatchState,
    continue_episode_item,
    continue_movie_item,
    new_progress_id,
)
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.shows.schemas import EpisodeId, ShowId
from miramedia.upcoming.service import local_today

log = logging.getLogger(__name__)


class ProgressWrite(NamedTuple):
    progress: PlaybackProgress
    became_completed: bool


def user_row_lock_statement(user_id: UUID) -> Select[UUID]:
    """Lock one user row until this transaction commits or rolls back.

    The engine leaves PostgreSQL at its default READ COMMITTED isolation.
    After ``FOR UPDATE`` waits, the statement returns the committed row.
    https://www.postgresql.org/docs/17/transaction-iso.html
    https://www.postgresql.org/docs/17/explicit-locking.html
    """
    user_id_col = User.__table__.c.id
    return select(user_id_col).where(user_id_col == user_id).with_for_update()


def _play_count_increment_statement(
    user_id: UUID, media_kind: MediaKind, media_id: UUID, now: datetime
) -> Insert:
    values = {
        "id": uuid.uuid4(),
        "user_id": user_id,
        "movie_id": media_id if media_kind == MediaKind.movie else None,
        "episode_id": media_id if media_kind == MediaKind.episode else None,
        "watched": True,
        "play_count": 1,
        "source": WatchStateSource.derived,
        "watched_at": now,
        "updated_at": now,
    }
    index_column = (
        MediaWatchStateRow.movie_id
        if media_kind == MediaKind.movie
        else MediaWatchStateRow.episode_id
    )
    index_name = "movie_id" if media_kind == MediaKind.movie else "episode_id"
    return (
        pg_insert(MediaWatchStateRow)
        .values(**values)
        .on_conflict_do_update(
            index_elements=[MediaWatchStateRow.user_id, index_column],
            index_where=text(f"{index_name} IS NOT NULL"),
            set_={
                "play_count": MediaWatchStateRow.play_count + 1,
                # A new play moves the date. A manual date stays.
                "watched_at": case(
                    (MediaWatchStateRow.source == WatchStateSource.derived, now),
                    else_=MediaWatchStateRow.watched_at,
                ),
            },
        )
    )


def _clear_manual_override_statement(
    *,
    user_id: UUID,
    media_kind: MediaKind,
    media_id: UUID,
    now: datetime,
) -> Update:
    """Keep play_count and replace a manual row with derived watch state.

    Completed progress sets watched. A positive count does not. The EXISTS
    check runs in SQL after the user-row lock, so a stale identity-map row
    cannot decide the flag. ``fetch`` refreshes any loaded row from RETURNING.
    https://docs.sqlalchemy.org/en/20/tutorial/data_update.html
    https://docs.sqlalchemy.org/en/20/orm/queryguide/dml.html
    """
    if media_kind == MediaKind.movie:
        completed = (
            select(PlaybackProgressRow.id)
            .join(MovieFile, PlaybackProgressRow.movie_file_id == MovieFile.id)
            .where(
                PlaybackProgressRow.user_id == user_id,
                MovieFile.movie_id == media_id,
                PlaybackProgressRow.completed.is_(True),
            )
            .exists()
        )
        media_filter = MediaWatchStateRow.movie_id == media_id
    else:
        completed = (
            select(PlaybackProgressRow.id)
            .join(
                EpisodeFile,
                PlaybackProgressRow.episode_file_id == EpisodeFile.id,
            )
            .where(
                PlaybackProgressRow.user_id == user_id,
                EpisodeFile.episode_id == media_id,
                PlaybackProgressRow.completed.is_(True),
            )
            .exists()
        )
        media_filter = MediaWatchStateRow.episode_id == media_id
    return (
        update(MediaWatchStateRow)
        .where(
            MediaWatchStateRow.user_id == user_id,
            media_filter,
            MediaWatchStateRow.source == WatchStateSource.manual,
        )
        .values(
            source=WatchStateSource.derived,
            watched=completed,
            watched_at=case((completed, now), else_=None),
            updated_at=now,
        )
        .execution_options(synchronize_session="fetch")
    )


def _clear_derived_watch_statement(*, user_id: UUID, now: datetime) -> Update:
    """Clear derived watched flags for one user and keep play_count.

    Manual rows stay. The user-row lock already serializes this with
    completion. ``fetch`` refreshes a loaded row from RETURNING.
    https://docs.sqlalchemy.org/en/20/orm/queryguide/dml.html
    """
    return (
        update(MediaWatchStateRow)
        .where(
            MediaWatchStateRow.user_id == user_id,
            MediaWatchStateRow.source == WatchStateSource.derived,
        )
        .values(watched=False, watched_at=None, updated_at=now)
        .execution_options(synchronize_session="fetch")
    )


class PlaybackRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    @staticmethod
    def _row_file_id(row: PlaybackProgressRow) -> UUID:
        if row.movie_file_id is not None:
            return row.movie_file_id
        if row.episode_file_id is None:
            msg = "playback progress row missing file foreign key"
            raise RuntimeError(msg)
        return row.episode_file_id

    @staticmethod
    def _row_media_kind(row: PlaybackProgressRow) -> MediaKind:
        return MediaKind.movie if row.movie_file_id is not None else MediaKind.episode

    def _to_schema(self, row: PlaybackProgressRow) -> PlaybackProgress:
        return PlaybackProgress(
            file_id=self._row_file_id(row),
            media_kind=self._row_media_kind(row),
            position_ms=row.position_ms,
            duration_ms=row.duration_ms,
            completed=row.completed,
            updated_at=row.updated_at,
        )

    def _file_filter(
        self, file_id: UUID, media_kind: MediaKind | None
    ) -> ColumnElement[bool]:
        if media_kind == MediaKind.movie:
            return PlaybackProgressRow.movie_file_id == file_id
        if media_kind == MediaKind.episode:
            return PlaybackProgressRow.episode_file_id == file_id
        return or_(
            PlaybackProgressRow.movie_file_id == file_id,
            PlaybackProgressRow.episode_file_id == file_id,
        )

    async def get_progress(
        self,
        *,
        user_id: UUID,
        file_id: UUID,
        media_kind: MediaKind | None = None,
    ) -> PlaybackProgress | None:
        stmt = select(PlaybackProgressRow).where(
            PlaybackProgressRow.user_id == user_id,
            self._file_filter(file_id, media_kind),
        )
        row = (await self.db.execute(stmt)).scalars().first()
        return self._to_schema(row) if row else None

    async def bulk_get_progress(
        self,
        keys: Sequence[UserFileKey],
        *,
        chunk_size: int = _BULK_CHUNK_SIZE,
    ) -> dict[UserFileKey, PlaybackProgress]:
        if not keys:
            return {}

        unique_keys = list(dict.fromkeys(keys))
        progress_by_key: dict[UserFileKey, PlaybackProgress] = {}

        for chunk in _chunked(unique_keys, chunk_size):
            movie_pairs = [
                (key.user_id, key.file_id)
                for key in chunk
                if key.media_kind == MediaKind.movie
            ]
            episode_pairs = [
                (key.user_id, key.file_id)
                for key in chunk
                if key.media_kind == MediaKind.episode
            ]

            if movie_pairs:
                stmt = select(PlaybackProgressRow).where(
                    tuple_(
                        PlaybackProgressRow.user_id,
                        PlaybackProgressRow.movie_file_id,
                    ).in_(movie_pairs)
                )
                for row in (await self.db.execute(stmt)).scalars().all():
                    if row.movie_file_id is None:
                        continue
                    key = UserFileKey(
                        user_id=row.user_id,
                        file_id=row.movie_file_id,
                        media_kind=MediaKind.movie,
                    )
                    progress_by_key[key] = self._to_schema(row)

            if episode_pairs:
                stmt = select(PlaybackProgressRow).where(
                    tuple_(
                        PlaybackProgressRow.user_id,
                        PlaybackProgressRow.episode_file_id,
                    ).in_(episode_pairs)
                )
                for row in (await self.db.execute(stmt)).scalars().all():
                    if row.episode_file_id is None:
                        continue
                    key = UserFileKey(
                        user_id=row.user_id,
                        file_id=row.episode_file_id,
                        media_kind=MediaKind.episode,
                    )
                    progress_by_key[key] = self._to_schema(row)

        return progress_by_key

    async def _lock_user_row(self, user_id: UUID) -> None:
        locked_id = (
            await self.db.execute(user_row_lock_statement(user_id))
        ).scalar_one_or_none()
        if locked_id is None:
            msg = "playback user row missing"
            raise RuntimeError(msg)

    async def _read_progress_completed(
        self,
        *,
        user_id: UUID,
        file_id: UUID,
        media_kind: MediaKind,
    ) -> bool | None:
        # Column value from the result, not an identity-mapped entity.
        # A prior read in this session must not decide the completion.
        # https://docs.sqlalchemy.org/en/20/faq/sessions.html
        stmt = select(PlaybackProgressRow.completed).where(
            PlaybackProgressRow.user_id == user_id,
            self._file_filter(file_id, media_kind),
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def _load_progress_row(
        self,
        *,
        user_id: UUID,
        file_id: UUID,
        media_kind: MediaKind | None = None,
    ) -> PlaybackProgressRow | None:
        stmt = (
            select(PlaybackProgressRow)
            .where(
                PlaybackProgressRow.user_id == user_id,
                self._file_filter(file_id, media_kind),
            )
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalars().first()

    async def upsert_progress(
        self,
        *,
        user_id: UUID,
        file_id: UUID,
        media_kind: MediaKind,
        position_ms: int,
        duration_ms: int,
        completed: bool,
        sampled_at: datetime | None = None,
        played_at: datetime | None = None,
        on_completed: Callable[[UUID], Awaitable[None]] | None = None,
    ) -> ProgressWrite:
        """Save a position. ``on_completed`` runs in the same transaction.

        ``played_at`` is the date of a play on a different server. Newer local
        progress stays, and the date becomes the time of the progress.
        """
        now = datetime.now(UTC)
        await self._lock_user_row(user_id)
        if played_at is not None:
            now = min(played_at, now)
            current = await self._load_progress_row(
                user_id=user_id, file_id=file_id, media_kind=media_kind
            )
            if current is not None and current.updated_at >= now:
                progress = self._to_schema(current)
                await self.db.commit()
                return ProgressWrite(progress=progress, became_completed=False)
        if sampled_at is not None:
            # A clock that is ahead must not block the later samples of others.
            sampled_at = min(sampled_at, now)
            current = await self._load_progress_row(
                user_id=user_id, file_id=file_id, media_kind=media_kind
            )
            if (
                current is not None
                and current.sampled_at is not None
                and is_overtaken(sampled_at, current.sampled_at)
            ):
                progress = self._to_schema(current)
                await self.db.commit()
                return ProgressWrite(progress=progress, became_completed=False)
        previous_completed = await self._read_progress_completed(
            user_id=user_id,
            file_id=file_id,
            media_kind=media_kind,
        )
        became_completed = completed and previous_completed is not True
        values = {
            "id": new_progress_id(),
            "user_id": user_id,
            "movie_file_id": file_id if media_kind == MediaKind.movie else None,
            "episode_file_id": file_id if media_kind == MediaKind.episode else None,
            "position_ms": position_ms,
            "duration_ms": duration_ms,
            "completed": completed,
            "updated_at": now,
            "sampled_at": sampled_at,
        }
        update_set = {
            "position_ms": position_ms,
            "duration_ms": duration_ms,
            "completed": completed,
            "updated_at": now,
            "sampled_at": sampled_at,
        }
        if media_kind == MediaKind.movie:
            stmt = (
                pg_insert(PlaybackProgressRow)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=[
                        PlaybackProgressRow.user_id,
                        PlaybackProgressRow.movie_file_id,
                    ],
                    index_where=text("movie_file_id IS NOT NULL"),
                    set_=update_set,
                )
                .returning(PlaybackProgressRow)
                .execution_options(populate_existing=True)
            )
        else:
            stmt = (
                pg_insert(PlaybackProgressRow)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=[
                        PlaybackProgressRow.user_id,
                        PlaybackProgressRow.episode_file_id,
                    ],
                    index_where=text("episode_file_id IS NOT NULL"),
                    set_=update_set,
                )
                .returning(PlaybackProgressRow)
                .execution_options(populate_existing=True)
            )
        row = (await self.db.execute(stmt)).scalars().one()
        media_id = await self.get_logical_media_id(
            file_id=file_id, media_kind=media_kind
        )
        await self._sync_derived_watch_state(
            user_id=user_id,
            media_kind=media_kind,
            media_id=media_id,
            watched_at=now,
        )
        if became_completed:
            await self._increment_play_count(
                user_id, media_kind, media_id, watched_at=now
            )
            if on_completed is not None:
                await on_completed(media_id)
        await self.db.commit()
        return ProgressWrite(
            progress=self._to_schema(row),
            became_completed=became_completed,
        )

    async def _increment_play_count(
        self,
        user_id: UUID,
        media_kind: MediaKind,
        media_id: UUID,
        *,
        watched_at: datetime,
    ) -> None:
        await self.db.execute(
            _play_count_increment_statement(user_id, media_kind, media_id, watched_at)
        )

    async def _delete_progress_no_commit(
        self,
        *,
        user_id: UUID,
        file_id: UUID,
    ) -> None:
        row = await self._load_progress_row(user_id=user_id, file_id=file_id)
        await self.db.execute(
            delete(PlaybackProgressRow).where(
                PlaybackProgressRow.user_id == user_id,
                self._file_filter(file_id, None),
            )
        )
        if row is not None:
            media_kind = self._row_media_kind(row)
            await self._sync_derived_watch_state(
                user_id=user_id,
                media_kind=media_kind,
                media_id=await self.get_logical_media_id(
                    file_id=file_id, media_kind=media_kind
                ),
            )

    async def delete_progress(
        self,
        *,
        user_id: UUID,
        file_id: UUID,
    ) -> None:
        try:
            await self._lock_user_row(user_id)
            await self._delete_progress_no_commit(user_id=user_id, file_id=file_id)
            await self.db.commit()
        except BaseException:
            await self.db.rollback()
            raise

    async def delete_all_progress(self, *, user_id: UUID) -> None:
        await self._lock_user_row(user_id)
        now = datetime.now(UTC)
        await self.db.execute(
            delete(PlaybackProgressRow).where(PlaybackProgressRow.user_id == user_id)
        )
        await self.db.execute(_clear_derived_watch_statement(user_id=user_id, now=now))
        await self.db.commit()

    async def delete_all_viewing_state(self, *, user_id: UUID) -> None:
        await self._lock_user_row(user_id)
        await self.db.execute(
            delete(PlaybackProgressRow).where(PlaybackProgressRow.user_id == user_id)
        )
        await self.db.execute(
            delete(MediaWatchStateRow).where(MediaWatchStateRow.user_id == user_id)
        )
        await self.db.commit()

    async def find_video_path(self, file_id: UUID) -> Path | None:
        return await find_inventory_path(self.db, file_id=file_id, kind="video")

    async def list_continue(
        self,
        *,
        user_id: UUID,
        limit: int,
    ) -> list[ContinueWatchingItem]:
        """List each title one time, with the file that the user played last."""
        media_id = func.coalesce(MovieFile.movie_id, EpisodeFile.episode_id)
        latest_files = (
            select(PlaybackProgressRow.id)
            .ext(distinct_on(media_id))
            .outerjoin(MovieFile, PlaybackProgressRow.movie_file_id == MovieFile.id)
            .outerjoin(
                EpisodeFile, PlaybackProgressRow.episode_file_id == EpisodeFile.id
            )
            .where(
                PlaybackProgressRow.user_id == user_id,
                PlaybackProgressRow.completed.is_(False),
            )
            .order_by(media_id, PlaybackProgressRow.updated_at.desc())
        )
        # The user watched the title after this position, for example with
        # another file or on another server.
        watched_later = (
            select(MediaWatchStateRow.id)
            .where(
                MediaWatchStateRow.user_id == user_id,
                or_(
                    MediaWatchStateRow.movie_id == MovieFile.movie_id,
                    MediaWatchStateRow.episode_id == EpisodeFile.episode_id,
                ),
                MediaWatchStateRow.watched.is_(True),
                MediaWatchStateRow.watched_at >= PlaybackProgressRow.updated_at,
            )
            .exists()
        )
        stmt = (
            select(
                PlaybackProgressRow,
                Movie.id,
                Movie.name,
                Movie.year,
                Show.id,
                Show.name,
                Season.number,
                Episode.id,
                Episode.number,
            )
            .outerjoin(MovieFile, PlaybackProgressRow.movie_file_id == MovieFile.id)
            .outerjoin(Movie, MovieFile.movie_id == Movie.id)
            .outerjoin(
                EpisodeFile, PlaybackProgressRow.episode_file_id == EpisodeFile.id
            )
            .outerjoin(Episode, EpisodeFile.episode_id == Episode.id)
            .outerjoin(Season, Episode.season_id == Season.id)
            .outerjoin(Show, Season.show_id == Show.id)
            .where(
                PlaybackProgressRow.user_id == user_id,
                PlaybackProgressRow.id.in_(latest_files),
                ~watched_later,
                or_(Movie.id.is_not(None), Show.id.is_not(None)),
            )
            .order_by(PlaybackProgressRow.updated_at.desc())
            .limit(limit)
        )
        rows = (await self.db.execute(stmt)).all()
        items: list[ContinueWatchingItem] = []
        for row in rows:
            (
                row_obj,
                movie_id,
                movie_name,
                movie_year,
                show_id,
                show_name,
                season_number,
                episode_id,
                episode_number,
            ) = row
            if row_obj.movie_file_id is not None:
                items.append(
                    continue_movie_item(
                        file_id=row_obj.movie_file_id,
                        movie_id=MovieId(movie_id),
                        title=movie_name,
                        year=movie_year,
                        position_ms=row_obj.position_ms,
                        duration_ms=row_obj.duration_ms,
                        updated_at=row_obj.updated_at,
                    )
                )
            elif row_obj.episode_file_id is not None:
                items.append(
                    continue_episode_item(
                        file_id=row_obj.episode_file_id,
                        episode_id=EpisodeId(episode_id),
                        show_id=ShowId(show_id),
                        title=show_name,
                        season_number=season_number,
                        episode_number=episode_number,
                        position_ms=row_obj.position_ms,
                        duration_ms=row_obj.duration_ms,
                        updated_at=row_obj.updated_at,
                    )
                )
        return items

    async def get_logical_media_id(
        self, *, file_id: UUID, media_kind: MediaKind
    ) -> UUID:
        if media_kind == MediaKind.movie:
            stmt = select(MovieFile.movie_id).where(MovieFile.id == file_id)
            movie_id = (await self.db.execute(stmt)).scalar_one_or_none()
            if movie_id is None:
                msg = "movie file missing logical media id"
                raise RuntimeError(msg)
            return movie_id
        stmt = select(EpisodeFile.episode_id).where(EpisodeFile.id == file_id)
        episode_id = (await self.db.execute(stmt)).scalar_one_or_none()
        if episode_id is None:
            msg = "episode file missing logical media id"
            raise RuntimeError(msg)
        return episode_id

    def _watch_state_to_schema(
        self,
        *,
        media_kind: MediaKind,
        media_id: UUID,
        watched: bool,
        source: WatchStateSource | None,
        watched_at: datetime | None,
        play_count: int = 0,
    ) -> WatchState:
        schema_source: Literal["derived", "manual"] | None
        if source is None:
            schema_source = None
        elif source is WatchStateSource.manual:
            schema_source = "manual"
        else:
            schema_source = "derived"
        return WatchState(
            media_kind="movie" if media_kind == MediaKind.movie else "episode",
            media_id=media_id,
            watched=watched,
            source=schema_source,
            watched_at=watched_at,
            play_count=play_count,
        )

    async def _get_watch_state_row(
        self,
        *,
        user_id: UUID,
        media_kind: MediaKind,
        media_id: UUID,
        refresh: bool = False,
    ) -> MediaWatchStateRow | None:
        if media_kind == MediaKind.movie:
            stmt = select(MediaWatchStateRow).where(
                MediaWatchStateRow.user_id == user_id,
                MediaWatchStateRow.movie_id == media_id,
            )
        else:
            stmt = select(MediaWatchStateRow).where(
                MediaWatchStateRow.user_id == user_id,
                MediaWatchStateRow.episode_id == media_id,
            )
        if refresh:
            # Replace a cached derived row before manual-precedence checks.
            # https://docs.sqlalchemy.org/en/20/orm/queryguide/api.html#populate-existing
            stmt = stmt.execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalars().first()

    async def _has_completed_progress(
        self,
        *,
        user_id: UUID,
        media_kind: MediaKind,
        media_id: UUID,
    ) -> bool:
        if media_kind == MediaKind.movie:
            stmt = (
                select(PlaybackProgressRow.id)
                .join(MovieFile, PlaybackProgressRow.movie_file_id == MovieFile.id)
                .where(
                    PlaybackProgressRow.user_id == user_id,
                    MovieFile.movie_id == media_id,
                    PlaybackProgressRow.completed.is_(True),
                )
                .limit(1)
            )
        else:
            stmt = (
                select(PlaybackProgressRow.id)
                .join(
                    EpisodeFile,
                    PlaybackProgressRow.episode_file_id == EpisodeFile.id,
                )
                .where(
                    PlaybackProgressRow.user_id == user_id,
                    EpisodeFile.episode_id == media_id,
                    PlaybackProgressRow.completed.is_(True),
                )
                .limit(1)
            )
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    async def _sync_derived_watch_state(
        self,
        *,
        user_id: UUID,
        media_kind: MediaKind,
        media_id: UUID,
        watched_at: datetime | None = None,
    ) -> None:
        row = await self._get_watch_state_row(
            user_id=user_id,
            media_kind=media_kind,
            media_id=media_id,
            refresh=True,
        )
        if row is not None and row.source == WatchStateSource.manual:
            return

        has_completed = await self._has_completed_progress(
            user_id=user_id,
            media_kind=media_kind,
            media_id=media_id,
        )
        now = datetime.now(UTC)
        if has_completed:
            watched_at = watched_at or now
            values = {
                "id": uuid.uuid4(),
                "user_id": user_id,
                "movie_id": media_id if media_kind == MediaKind.movie else None,
                "episode_id": media_id if media_kind == MediaKind.episode else None,
                "watched": True,
                "source": WatchStateSource.derived,
                "watched_at": watched_at,
                "updated_at": now,
            }
            update_set = {
                "watched": True,
                "source": WatchStateSource.derived,
                # A later position of a watched title does not move the date.
                "watched_at": case(
                    (
                        MediaWatchStateRow.watched,
                        func.coalesce(MediaWatchStateRow.watched_at, watched_at),
                    ),
                    else_=watched_at,
                ),
                "updated_at": now,
            }
            if media_kind == MediaKind.movie:
                stmt = (
                    pg_insert(MediaWatchStateRow)
                    .values(**values)
                    .on_conflict_do_update(
                        index_elements=[
                            MediaWatchStateRow.user_id,
                            MediaWatchStateRow.movie_id,
                        ],
                        index_where=text("movie_id IS NOT NULL"),
                        set_=update_set,
                        where=MediaWatchStateRow.source == WatchStateSource.derived,
                    )
                )
            else:
                stmt = (
                    pg_insert(MediaWatchStateRow)
                    .values(**values)
                    .on_conflict_do_update(
                        index_elements=[
                            MediaWatchStateRow.user_id,
                            MediaWatchStateRow.episode_id,
                        ],
                        index_where=text("episode_id IS NOT NULL"),
                        set_=update_set,
                        where=MediaWatchStateRow.source == WatchStateSource.derived,
                    )
                )
            await self.db.execute(stmt)
            return

        if row is not None and row.source == WatchStateSource.derived:
            # Keep the play-count history when progress is reset or becomes
            # incomplete. The watched flag still reflects current completion.
            row.watched = False
            row.watched_at = None
            row.updated_at = now
            await self.db.flush()

    async def get_watched(
        self,
        *,
        user_id: UUID,
        media_kind: MediaKind,
        media_id: UUID,
        refresh: bool = False,
    ) -> WatchState:
        row = await self._get_watch_state_row(
            user_id=user_id,
            media_kind=media_kind,
            media_id=media_id,
            refresh=refresh,
        )
        if row is not None and row.source == WatchStateSource.manual:
            return self._watch_state_to_schema(
                media_kind=media_kind,
                media_id=media_id,
                watched=row.watched,
                source=WatchStateSource.manual,
                watched_at=row.watched_at,
                play_count=row.play_count,
            )

        # A derived row stays watched after its file, with the progress, is deleted.
        if (row is not None and row.watched) or await self._has_completed_progress(
            user_id=user_id,
            media_kind=media_kind,
            media_id=media_id,
        ):
            watched_at = row.watched_at if row is not None else None
            if watched_at is None and row is not None:
                watched_at = row.updated_at
            return self._watch_state_to_schema(
                media_kind=media_kind,
                media_id=media_id,
                watched=True,
                source=WatchStateSource.derived,
                watched_at=watched_at,
                play_count=row.play_count if row is not None else 0,
            )

        return self._watch_state_to_schema(
            media_kind=media_kind,
            media_id=media_id,
            watched=False,
            source=None,
            watched_at=None,
            play_count=row.play_count if row is not None else 0,
        )

    async def bulk_get_watched(
        self,
        keys: Sequence[UserMediaKey],
        *,
        chunk_size: int = _BULK_CHUNK_SIZE,
    ) -> dict[UserMediaKey, WatchState]:
        if not keys:
            return {}

        unique_keys = list(dict.fromkeys(keys))
        watch_by_key: dict[UserMediaKey, WatchState] = {}

        for chunk in _chunked(unique_keys, chunk_size):
            movie_keys = [key for key in chunk if key.media_kind == MediaKind.movie]
            episode_keys = [key for key in chunk if key.media_kind == MediaKind.episode]

            watch_rows: dict[UserMediaKey, MediaWatchStateRow] = {}
            if movie_keys:
                movie_pairs = [(key.user_id, key.media_id) for key in movie_keys]
                stmt = select(MediaWatchStateRow).where(
                    tuple_(
                        MediaWatchStateRow.user_id,
                        MediaWatchStateRow.movie_id,
                    ).in_(movie_pairs)
                )
                for row in (await self.db.execute(stmt)).scalars().all():
                    if row.movie_id is None:
                        continue
                    watch_rows[
                        UserMediaKey(
                            user_id=row.user_id,
                            media_kind=MediaKind.movie,
                            media_id=row.movie_id,
                        )
                    ] = row

            if episode_keys:
                episode_pairs = [(key.user_id, key.media_id) for key in episode_keys]
                stmt = select(MediaWatchStateRow).where(
                    tuple_(
                        MediaWatchStateRow.user_id,
                        MediaWatchStateRow.episode_id,
                    ).in_(episode_pairs)
                )
                for row in (await self.db.execute(stmt)).scalars().all():
                    if row.episode_id is None:
                        continue
                    watch_rows[
                        UserMediaKey(
                            user_id=row.user_id,
                            media_kind=MediaKind.episode,
                            media_id=row.episode_id,
                        )
                    ] = row

            completed_keys: set[UserMediaKey] = set()
            pending_completed = [
                key
                for key in chunk
                if key not in watch_rows
                or watch_rows[key].source != WatchStateSource.manual
            ]
            movie_pending = [
                key for key in pending_completed if key.media_kind == MediaKind.movie
            ]
            episode_pending = [
                key for key in pending_completed if key.media_kind == MediaKind.episode
            ]

            if movie_pending:
                movie_pairs = [(key.user_id, key.media_id) for key in movie_pending]
                stmt = (
                    select(PlaybackProgressRow.user_id, MovieFile.movie_id)
                    .join(
                        MovieFile,
                        PlaybackProgressRow.movie_file_id == MovieFile.id,
                    )
                    .where(
                        tuple_(
                            PlaybackProgressRow.user_id,
                            MovieFile.movie_id,
                        ).in_(movie_pairs),
                        PlaybackProgressRow.completed.is_(True),
                    )
                    .distinct()
                )
                for user_id, media_id in (await self.db.execute(stmt)).all():
                    completed_keys.add(
                        UserMediaKey(
                            user_id=user_id,
                            media_kind=MediaKind.movie,
                            media_id=media_id,
                        )
                    )

            if episode_pending:
                episode_pairs = [(key.user_id, key.media_id) for key in episode_pending]
                stmt = (
                    select(PlaybackProgressRow.user_id, EpisodeFile.episode_id)
                    .join(
                        EpisodeFile,
                        PlaybackProgressRow.episode_file_id == EpisodeFile.id,
                    )
                    .where(
                        tuple_(
                            PlaybackProgressRow.user_id,
                            EpisodeFile.episode_id,
                        ).in_(episode_pairs),
                        PlaybackProgressRow.completed.is_(True),
                    )
                    .distinct()
                )
                for user_id, media_id in (await self.db.execute(stmt)).all():
                    completed_keys.add(
                        UserMediaKey(
                            user_id=user_id,
                            media_kind=MediaKind.episode,
                            media_id=media_id,
                        )
                    )

            for key in chunk:
                row = watch_rows.get(key)
                if row is not None and row.source == WatchStateSource.manual:
                    watch_by_key[key] = self._watch_state_to_schema(
                        media_kind=key.media_kind,
                        media_id=key.media_id,
                        watched=row.watched,
                        source=WatchStateSource.manual,
                        watched_at=row.watched_at,
                        play_count=row.play_count,
                    )
                    continue

                if key in completed_keys or (row is not None and row.watched):
                    watched_at = row.watched_at if row is not None else None
                    if watched_at is None and row is not None:
                        watched_at = row.updated_at
                    watch_by_key[key] = self._watch_state_to_schema(
                        media_kind=key.media_kind,
                        media_id=key.media_id,
                        watched=True,
                        source=WatchStateSource.derived,
                        watched_at=watched_at,
                        play_count=row.play_count if row is not None else 0,
                    )
                    continue

                watch_by_key[key] = self._watch_state_to_schema(
                    media_kind=key.media_kind,
                    media_id=key.media_id,
                    watched=False,
                    source=None,
                    watched_at=None,
                    play_count=row.play_count if row is not None else 0,
                )

        return watch_by_key

    async def _set_watched_no_commit(
        self,
        *,
        user_id: UUID,
        media_kind: MediaKind,
        media_id: UUID,
        watched: bool,
    ) -> WatchState:
        now = datetime.now(UTC)
        values = {
            "id": uuid.uuid4(),
            "user_id": user_id,
            "movie_id": media_id if media_kind == MediaKind.movie else None,
            "episode_id": media_id if media_kind == MediaKind.episode else None,
            "watched": watched,
            "play_count": 1 if watched else 0,
            "source": WatchStateSource.manual,
            "watched_at": now if watched else None,
            "updated_at": now,
        }
        update_set = {
            "watched": watched,
            "source": WatchStateSource.manual,
            "watched_at": now if watched else None,
            "updated_at": now,
        }
        if watched:
            update_set["play_count"] = func.greatest(MediaWatchStateRow.play_count, 1)
        if media_kind == MediaKind.movie:
            stmt = (
                pg_insert(MediaWatchStateRow)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=[
                        MediaWatchStateRow.user_id,
                        MediaWatchStateRow.movie_id,
                    ],
                    index_where=text("movie_id IS NOT NULL"),
                    set_=update_set,
                )
            )
        else:
            stmt = (
                pg_insert(MediaWatchStateRow)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=[
                        MediaWatchStateRow.user_id,
                        MediaWatchStateRow.episode_id,
                    ],
                    index_where=text("episode_id IS NOT NULL"),
                    set_=update_set,
                )
            )
        await self.db.execute(stmt)
        current = await self._get_watch_state_row(
            user_id=user_id,
            media_kind=media_kind,
            media_id=media_id,
            refresh=True,
        )
        return self._watch_state_to_schema(
            media_kind=media_kind,
            media_id=media_id,
            watched=watched,
            source=WatchStateSource.manual,
            watched_at=now if watched else None,
            play_count=current.play_count if current is not None else 0,
        )

    async def set_watched(
        self,
        *,
        user_id: UUID,
        media_kind: MediaKind,
        media_id: UUID,
        watched: bool,
        before_commit: Callable[[], Awaitable[None]] | None = None,
    ) -> WatchState:
        try:
            await self._lock_user_row(user_id)
            state = await self._set_watched_no_commit(
                user_id=user_id,
                media_kind=media_kind,
                media_id=media_id,
                watched=watched,
            )
            if before_commit is not None:
                await before_commit()
            await self.db.commit()
        except BaseException:
            await self.db.rollback()
            raise
        return state

    async def set_watched_clearing_progress(
        self,
        *,
        user_id: UUID,
        media_kind: MediaKind,
        media_id: UUID,
        watched: bool,
        clear_progress_file_id: UUID,
        before_commit: Callable[[], Awaitable[None]] | None = None,
    ) -> WatchState:
        try:
            await self._lock_user_row(user_id)
            await self._delete_progress_no_commit(
                user_id=user_id, file_id=clear_progress_file_id
            )
            state = await self._set_watched_no_commit(
                user_id=user_id,
                media_kind=media_kind,
                media_id=media_id,
                watched=watched,
            )
            if before_commit is not None:
                await before_commit()
            await self.db.commit()
        except BaseException:
            await self.db.rollback()
            raise
        return state

    async def clear_watched_override(
        self,
        *,
        user_id: UUID,
        media_kind: MediaKind,
        media_id: UUID,
    ) -> WatchState:
        await self._lock_user_row(user_id)
        await self.db.execute(
            _clear_manual_override_statement(
                user_id=user_id,
                media_kind=media_kind,
                media_id=media_id,
                now=datetime.now(UTC),
            )
        )
        state = await self.get_watched(
            user_id=user_id,
            media_kind=media_kind,
            media_id=media_id,
            refresh=True,
        )
        await self.db.commit()
        return state

    async def set_episodes_watched(
        self,
        *,
        user_id: UUID,
        episode_ids: list[UUID],
        watched: bool,
        before_commit: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        if not episode_ids:
            return
        await self._lock_user_row(user_id)
        now = datetime.now(UTC)
        values = [
            {
                "id": uuid.uuid4(),
                "user_id": user_id,
                "movie_id": None,
                "episode_id": episode_id,
                "watched": watched,
                "play_count": 1 if watched else 0,
                "source": WatchStateSource.manual,
                "watched_at": now if watched else None,
                "updated_at": now,
            }
            for episode_id in episode_ids
        ]
        update_set = {
            "watched": watched,
            "source": WatchStateSource.manual,
            "watched_at": now if watched else None,
            "updated_at": now,
        }
        if watched:
            update_set["play_count"] = func.greatest(MediaWatchStateRow.play_count, 1)
        stmt = (
            pg_insert(MediaWatchStateRow)
            .values(values)
            .on_conflict_do_update(
                index_elements=[
                    MediaWatchStateRow.user_id,
                    MediaWatchStateRow.episode_id,
                ],
                index_where=text("episode_id IS NOT NULL"),
                set_=update_set,
            )
        )
        await self.db.execute(stmt)
        if before_commit is not None:
            await before_commit()
        await self.db.commit()

    # The statement starts from the rows of the user, so its cost follows the shows
    # that the user started and not the size of the library. The shows are in order,
    # so the search for the next episode stops when the limit is reached.
    _UP_NEXT_SQL = text("""
        WITH show_activity AS (
            SELECT s.show_id, MAX(a.activity_at) AS activity_at
            FROM (
                SELECT mws.episode_id, mws.updated_at AS activity_at
                FROM media_watch_state mws
                WHERE mws.user_id = :user_id AND mws.episode_id IS NOT NULL
                UNION ALL
                SELECT ef.episode_id, pp.updated_at
                FROM playback_progress pp
                JOIN episode_file ef ON ef.id = pp.episode_file_id
                WHERE pp.user_id = :user_id
            ) a
            JOIN episode e ON e.id = a.episode_id
            JOIN season s ON s.id = e.season_id
            WHERE (:include_specials OR s.number <> 0)
              AND (
                  CAST(:libraries AS text[]) IS NULL
                  OR s.show_id IN (
                      SELECT id FROM show
                      WHERE library = ANY(CAST(:libraries AS text[]))
                  )
              )
            GROUP BY s.show_id
        ),
        unstarted AS (
            SELECT s.show_id, MAX(ef.imported_at) AS activity_at
            FROM episode_file ef
            JOIN episode e ON e.id = ef.episode_id
            JOIN season s ON s.id = e.season_id
            WHERE :include_unstarted
              AND ef.import_status = 'imported'
              AND (:include_specials OR s.number <> 0)
              AND s.show_id NOT IN (SELECT show_id FROM show_activity)
              AND (
                  CAST(:libraries AS text[]) IS NULL
                  OR s.show_id IN (
                      SELECT id FROM show
                      WHERE library = ANY(CAST(:libraries AS text[]))
                  )
              )
            GROUP BY s.show_id
        ),
        picked AS (
            SELECT
                shows.show_id,
                shows.show_name,
                shows.started,
                shows.activity_at,
                nxt.*
            FROM (
                SELECT
                    a.show_id,
                    a.started,
                    COALESCE(a.activity_at, '-infinity') AS activity_at,
                    sh.name AS show_name
                FROM (
                    SELECT show_id, activity_at, true AS started FROM show_activity
                    UNION ALL
                    SELECT show_id, activity_at, false FROM unstarted
                ) a
                JOIN show sh ON sh.id = a.show_id
                ORDER BY a.started DESC, activity_at DESC, sh.name ASC
            ) shows
            CROSS JOIN LATERAL (
                SELECT
                    e.id AS media_id,
                    e.number AS episode_number,
                    e.title AS episode_title,
                    s.number AS season_number
                FROM season s
                JOIN episode e ON e.season_id = s.id
                LEFT JOIN media_watch_state mws
                    ON mws.episode_id = e.id AND mws.user_id = :user_id
                WHERE s.show_id = shows.show_id
                  AND (:include_specials OR s.number <> 0)
                  AND NOT e.skipped
                  AND EXISTS (
                      SELECT 1 FROM episode_file ef
                      WHERE ef.episode_id = e.id AND ef.import_status = 'imported'
                  )
                  AND NOT CASE
                      WHEN mws.source = 'manual' OR mws.watched THEN mws.watched
                      ELSE EXISTS (
                          SELECT 1
                          FROM episode_file ef
                          JOIN playback_progress pp
                              ON pp.episode_file_id = ef.id AND pp.user_id = :user_id
                          WHERE ef.episode_id = e.id AND pp.completed
                      )
                  END
                ORDER BY s.number, e.number
                LIMIT 1
            ) nxt
            ORDER BY shows.started DESC, shows.activity_at DESC, shows.show_name ASC
            LIMIT :limit
        )
        SELECT
            rf.file_id,
            picked.media_id,
            picked.show_id,
            picked.show_name,
            picked.season_number,
            picked.episode_number,
            picked.episode_title,
            COALESCE(rf.position_ms, 0) AS position_ms,
            rf.duration_ms,
            picked.started,
            NULLIF(picked.activity_at, '-infinity') AS activity_at,
            show_progress.watched_percent
        FROM picked
        CROSS JOIN LATERAL (
            SELECT ef.id AS file_id, pp.position_ms, pp.duration_ms
            FROM episode_file ef
            LEFT JOIN playback_progress pp
                ON pp.episode_file_id = ef.id AND pp.user_id = :user_id
            WHERE ef.episode_id = picked.media_id AND ef.import_status = 'imported'
            ORDER BY
                (pp.id IS NOT NULL AND NOT pp.completed) DESC,
                CASE WHEN NOT pp.completed THEN pp.updated_at END DESC NULLS LAST,
                ef.imported_at DESC NULLS LAST,
                ef.id
            LIMIT 1
        ) rf
        CROSS JOIN LATERAL (
            -- The regular episodes that aired, as in the filter "Watched".
            SELECT
                100 * COUNT(*) FILTER (
                    WHERE CASE
                        WHEN mws.source = 'manual' OR mws.watched THEN mws.watched
                        ELSE EXISTS (
                            SELECT 1
                            FROM episode_file ef
                            JOIN playback_progress pp
                                ON pp.episode_file_id = ef.id AND pp.user_id = :user_id
                            WHERE ef.episode_id = e.id AND pp.completed
                        )
                    END
                ) / NULLIF(COUNT(*), 0) AS watched_percent
            FROM season s
            JOIN episode e ON e.season_id = s.id
            LEFT JOIN media_watch_state mws
                ON mws.episode_id = e.id AND mws.user_id = :user_id
            WHERE s.show_id = picked.show_id
              AND s.number > 0
              AND NOT s.skipped
              AND NOT e.skipped
              AND (e.air_date IS NULL OR e.air_date <= :today)
        ) show_progress
        ORDER BY picked.started DESC, picked.activity_at DESC, picked.show_name ASC
    """)

    async def list_up_next(
        self,
        *,
        user_id: UUID,
        limit: int,
        include_specials: bool = False,
        include_unstarted: bool = False,
    ) -> list[UpNextItem]:
        rows = (
            await self.db.execute(
                self._UP_NEXT_SQL,
                {
                    "user_id": user_id,
                    "limit": limit,
                    "include_specials": include_specials,
                    "include_unstarted": include_unstarted,
                    "libraries": limited_show_libraries(self.db),
                    "today": local_today(),
                },
            )
        ).all()
        items: list[UpNextItem] = []
        for row in rows:
            title = format_episode_label(
                row.show_name,
                row.season_number,
                row.episode_number,
                row.episode_title,
            )
            items.append(
                UpNextItem(
                    file_id=row.file_id,
                    media_id=row.media_id,
                    show_id=row.show_id,
                    show_name=row.show_name,
                    season_number=row.season_number,
                    episode_number=row.episode_number,
                    episode_title=row.episode_title,
                    title=title,
                    poster_media_id=row.show_id,
                    position_ms=row.position_ms,
                    duration_ms=row.duration_ms,
                    activity_at=row.activity_at,
                    started=row.started,
                    watched_percent=row.watched_percent,
                )
            )
        return items

    async def explain_up_next(
        self,
        *,
        user_id: UUID,
        limit: int,
        include_specials: bool = False,
    ) -> list[tuple[str]]:
        explain_sql = text("EXPLAIN (ANALYZE, BUFFERS) " + self._UP_NEXT_SQL.text)
        result = await self.db.execute(
            explain_sql,
            {
                "user_id": user_id,
                "limit": limit,
                "include_specials": include_specials,
                "include_unstarted": False,
                "libraries": None,
                "today": local_today(),
            },
        )
        return [(row[0],) for row in result.all()]
