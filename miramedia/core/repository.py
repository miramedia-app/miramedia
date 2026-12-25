"""Database reads of the core routes."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.file_status import ImportOutcome
from miramedia.movies.models import Movie, MovieFile
from miramedia.requests.models import MediaRequest, RequestStatus
from miramedia.shows.models import EpisodeFile, Show
from miramedia.torrents.models import Torrent
from miramedia.torrents.schemas import TorrentStatus


async def count_dashboard(
    db: AsyncSession, *, requester_id: uuid.UUID | None
) -> dict[str, int]:
    """Counts of the dashboard. ``requester_id`` limits the requests to one user."""
    failed_statuses = (ImportOutcome.failed_io, ImportOutcome.failed_no_match)
    show_count = await db.scalar(select(func.count()).select_from(Show))
    movie_count = await db.scalar(select(func.count()).select_from(Movie))
    torrent_count = await db.scalar(
        select(func.count())
        .select_from(Torrent)
        .where(Torrent.status != TorrentStatus.finished)
    )
    pending_stmt = (
        select(func.count())
        .select_from(MediaRequest)
        .where(MediaRequest.status == RequestStatus.pending)
    )
    if requester_id is not None:
        pending_stmt = pending_stmt.where(MediaRequest.requested_by_id == requester_id)
    pending_requests = await db.scalar(pending_stmt)
    # Collapse the failed/ambiguous counts per table into a single SELECT each
    # using conditional aggregates, so we issue one round-trip per table instead
    # of four.
    movie_failed, movie_ambiguous = (
        await db.execute(
            select(
                func.count().filter(MovieFile.import_status.in_(failed_statuses)),
                func.count().filter(MovieFile.import_status == ImportOutcome.ambiguous),
            ).select_from(MovieFile)
        )
    ).one()
    episode_failed, episode_ambiguous = (
        await db.execute(
            select(
                func.count().filter(EpisodeFile.import_status.in_(failed_statuses)),
                func.count().filter(
                    EpisodeFile.import_status == ImportOutcome.ambiguous
                ),
            ).select_from(EpisodeFile)
        )
    ).one()
    return {
        "shows": int(show_count or 0),
        "movies": int(movie_count or 0),
        "torrents": int(torrent_count or 0),
        "requests_pending": int(pending_requests or 0),
        "imports_failed": int(movie_failed or 0) + int(episode_failed or 0),
        "imports_ambiguous": int(movie_ambiguous or 0) + int(episode_ambiguous or 0),
    }
