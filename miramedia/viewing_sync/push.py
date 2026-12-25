"""Write the plays of MiraMedia into Jellyfin or Emby.

The external server gets the date of the play in MiraMedia. The next read then
finds the same date on both sides and changes nothing, so no loop can start.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.movies.models import MovieFile
from miramedia.playback.completion import below_noise_floor
from miramedia.playback.models import MediaWatchState, PlaybackProgress
from miramedia.shows.models import EpisodeFile
from miramedia.viewing_sync.jellyfin.client import (
    JellyfinClient,
    guid_key,
    jellyfin_item_to_event,
)
from miramedia.viewing_sync.matcher import (
    MediaCatalog,
    match_event_media,
    match_show,
    normalize_provider_ids,
)
from miramedia.viewing_sync.schemas import ExternalViewingEvent, MatchConfidence

log = logging.getLogger(__name__)

# A longer list continues in the next run.
_MAX_PLAYS = 500
_CLOCK_SKEW = timedelta(seconds=5)


@dataclass(frozen=True, slots=True)
class LocalPlay:
    media_kind: str
    media_id: UUID
    watched: bool
    position_ms: int
    played_at: datetime


async def list_local_plays(
    db: AsyncSession, user_id: UUID, since: datetime | None
) -> list[LocalPlay]:
    """Return the changed plays of a user, the oldest first."""
    after = since or datetime(1970, 1, 1, tzinfo=UTC)
    watched = [
        select(
            literal(kind).label("media_kind"),
            column.label("media_id"),
            literal(value=True).label("watched"),
            literal(0).label("position_ms"),
            MediaWatchState.watched_at.label("played_at"),
        ).where(
            column.is_not(None),
            MediaWatchState.user_id == user_id,
            MediaWatchState.watched.is_(True),
            MediaWatchState.watched_at > after,
        )
        for kind, column in (
            ("movie", MediaWatchState.movie_id),
            ("episode", MediaWatchState.episode_id),
        )
    ]
    paused = [
        select(
            literal(kind),
            media_id,
            literal(value=False),
            PlaybackProgress.position_ms,
            PlaybackProgress.updated_at,
        )
        .join(file_table, file_table.id == file_id)
        .where(
            PlaybackProgress.user_id == user_id,
            PlaybackProgress.completed.is_(False),
            PlaybackProgress.updated_at > after,
        )
        for kind, file_table, file_id, media_id in (
            (
                "movie",
                MovieFile,
                PlaybackProgress.movie_file_id,
                MovieFile.movie_id,
            ),
            (
                "episode",
                EpisodeFile,
                PlaybackProgress.episode_file_id,
                EpisodeFile.episode_id,
            ),
        )
    ]
    plays = union_all(*watched, *paused).subquery()
    rows = await db.execute(
        select(plays).order_by(plays.c.played_at, plays.c.media_id).limit(_MAX_PLAYS)
    )
    return [LocalPlay(*row) for row in rows]


def user_data_for(play: LocalPlay, remote: ExternalViewingEvent) -> dict[str, Any]:
    """Return the values to write. An empty result means that nothing is newer."""
    if (
        remote.remote_at is not None
        and remote.remote_at >= play.played_at - _CLOCK_SKEW
    ):
        return {}
    date = play.played_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if play.watched:
        if remote.remote_played and remote.position_ms == 0:
            return {}
        return {
            "Played": True,
            "PlayCount": max(remote.play_count, 1),
            "PlaybackPositionTicks": 0,
            "LastPlayedDate": date,
        }
    if below_noise_floor(play.position_ms, completed=False):
        return {}
    return {"PlaybackPositionTicks": play.position_ms * 10_000, "LastPlayedDate": date}


def send_plays(
    client: JellyfinClient,
    external_user: str,
    plays: Sequence[LocalPlay],
    catalog: MediaCatalog,
) -> int:
    """Write the plays of one user. Return the number of changed items."""
    latest = {(play.media_kind, play.media_id): play for play in plays}
    sent = 0
    for item in _external_items(client, external_user, latest.keys(), catalog):
        match = match_event_media(item, catalog=catalog)
        if match.confidence != MatchConfidence.unique or match.media_id is None:
            continue
        play = latest.get((item.media_kind.value, match.media_id))
        data = user_data_for(play, item) if play is not None else {}
        if data:
            client.set_user_data(external_user, item.connector_item_id, data)
            sent += 1
    return sent


def _external_items(
    client: JellyfinClient,
    external_user: str,
    wanted: Collection[tuple[str, UUID]],
    catalog: MediaCatalog,
) -> list[ExternalViewingEvent]:
    """Read only the movies, or the episodes of the shows, that changed."""
    raw_items: list[dict[str, Any]] = []
    series_ids: dict[str, dict[str, str]] = {}
    if any(kind == "movie" for kind, _ in wanted):
        raw_items += client.list_movies(external_user)
    episode_ids = {media_id for kind, media_id in wanted if kind == "episode"}
    show_ids = {
        show_id
        for (show_id, _, _), ids in (
            catalog.episodes.episodes_by_show_season_episode.items()
        )
        if episode_ids.intersection(ids)
    }
    if show_ids:
        for series in client.list_series(external_user):
            provider_ids = normalize_provider_ids(series.get("ProviderIds"))
            if match_show(catalog.shows, provider_ids).media_id in show_ids:
                series_id = str(series.get("Id") or "")
                series_ids[guid_key(series_id)] = provider_ids
                raw_items += client.list_episodes(external_user, series_id)
    events = (
        jellyfin_item_to_event(
            raw,
            connector_user_id=external_user,
            series_ids=series_ids,
            played_only=False,
        )
        for raw in raw_items
    )
    return [event for event in events if event is not None]
