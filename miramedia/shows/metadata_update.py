"""Write new provider metadata into a stored show."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import TYPE_CHECKING

from miramedia import media_state
from miramedia.config import MiraMediaConfig
from miramedia.metadata.backends.generic import AbstractMetadataProvider
from miramedia.shows import log
from miramedia.shows.schemas import (
    Episode,
    EpisodeAttributeChange,
    EpisodeId,
    Season,
    SeasonId,
    Show,
)

if TYPE_CHECKING:
    from miramedia.shows.service import ShowService


async def update_show_metadata(
    service: ShowService,
    db_show: Show,
    metadata_provider: AbstractMetadataProvider,
    fresh_show_data: Show | None = None,
) -> Show | None:
    """
    Updates the metadata of a show.
    This includes adding new seasons and episodes if available from the metadata provider.
    It also updates existing show, season, and episode attributes if they have changed.

    :param metadata_provider: The metadata provider object to fetch fresh data from.
    :param db_show: The Show to update
    :param fresh_show_data: Pre-fetched metadata. If None, fetches from provider using db_show.external_id.
    :return: The updated Show object, or None if the show is not found or an error occurs.
    """
    from miramedia.database import release_session_before_external_io

    log.debug("Found show: %s for metadata update.", db_show.name)

    if fresh_show_data is None:
        # Release session before the slow metadata HTTP fetch so the
        # asyncpg connection doesn't sit idle-in-TX while the provider
        # responds. Session re-checks out on the next statement (the
        # update_show_attributes write below).
        await release_session_before_external_io(service.show_repository.db)
        # Use stored original_language preference for metadata fetching
        fresh_show_data = await asyncio.to_thread(
            partial(
                metadata_provider.get_show_metadata,
                show_id=db_show.external_id,
                language=db_show.original_language,
            )
        )
    if not fresh_show_data:
        log.warning(
            "Could not fetch fresh metadata for show %s (%s: %s) from %s.",
            db_show.name,
            db_show.metadata_provider,
            db_show.external_id,
            db_show.metadata_provider,
        )
        return None
    log.debug("Fetched fresh metadata for show: %s", fresh_show_data.name)

    # Only update external_id if the provider matches — a fallback provider
    # returns IDs in a different format that would break directory matching.
    new_external_id = (
        fresh_show_data.external_id
        if metadata_provider.name == db_show.metadata_provider
        else None
    )

    await service.show_repository.update_show_attributes(
        show_id=db_show.id,
        name=fresh_show_data.name,
        overview=fresh_show_data.overview,
        year=fresh_show_data.year,
        ended=fresh_show_data.ended,
        external_id=new_external_id,
        imdb_id=fresh_show_data.imdb_id,
        # An ended show does not follow the global setting, but the user can
        # still turn the search on for it.
        continuous_download=False
        if fresh_show_data.ended and db_show.continuous_download is None
        else db_show.continuous_download,
        **service._refreshed_optional_fields(
            db_show,
            fresh_show_data,
            ("vote_average", "content_rating", "genres", "cast"),
        ),
        # None = the provider could not tell; keep what is stored.
        alternative_titles=fresh_show_data.alternative_titles
        if fresh_show_data.alternative_titles is not None
        else ...,
    )

    # Track whether new seasons/episodes were added (poster may have changed)
    poster_refresh_needed = False

    # Process seasons and episodes. Match on season/episode NUMBER (the DB
    # natural key — UNIQUE(show_id, number) / UNIQUE(season_id, number)),
    # not provider external_id. This keeps refresh idempotent even when the
    # active provider changes (e.g. native flips Cinemeta↔TVMaze), whose id
    # formats differ — matching by external_id would create duplicate
    # seasons/episodes on the next refresh.
    existing_seasons_by_number = {s.number: s for s in db_show.seasons}
    pending_episode_updates: list[EpisodeAttributeChange] = []
    pending_episode_log_labels: list[tuple[int, int]] = []

    for fresh_season_data in fresh_show_data.seasons:
        if fresh_season_data.number in existing_seasons_by_number:
            # Season already exists (matched by number). Seasons carry no
            # mutable attributes of their own anymore — just reconcile the
            # episodes below.
            existing_season = existing_seasons_by_number[fresh_season_data.number]

            # Process episodes for this season
            existing_episodes_by_number = {
                ep.number: ep for ep in existing_season.episodes
            }
            pending_episodes: list[Episode] = []
            for fresh_episode_data in fresh_season_data.episodes:
                if fresh_episode_data.number in existing_episodes_by_number:
                    # Update existing episode
                    existing_episode = existing_episodes_by_number[
                        fresh_episode_data.number
                    ]

                    # Repository treats None as "no change", so only a
                    # non-None differing value can write; diff in memory
                    # first to avoid a SELECT+UPDATE round-trip per
                    # episode on the (common) nothing-changed refresh.
                    changed = any(
                        fresh_value is not None and fresh_value != current_value
                        for fresh_value, current_value in (
                            (fresh_episode_data.title, existing_episode.title),
                            (
                                fresh_episode_data.overview,
                                existing_episode.overview,
                            ),
                            (
                                fresh_episode_data.air_date,
                                existing_episode.air_date,
                            ),
                            (
                                fresh_episode_data.air_time,
                                existing_episode.air_time,
                            ),
                        )
                    )
                    if changed:
                        pending_episode_updates.append(
                            EpisodeAttributeChange(
                                episode_id=existing_episode.id,
                                title=fresh_episode_data.title,
                                overview=fresh_episode_data.overview,
                                air_date=fresh_episode_data.air_date,
                                air_time=fresh_episode_data.air_time,
                            )
                        )
                        pending_episode_log_labels.append(
                            (existing_season.number, existing_episode.number)
                        )
                else:
                    # Add new episode — inherit skipped from season
                    log.debug(
                        "Adding new episode %s to season %s",
                        fresh_episode_data.number,
                        existing_season.number,
                    )
                    pending_episodes.append(
                        Episode(
                            id=EpisodeId(fresh_episode_data.id),
                            number=fresh_episode_data.number,
                            title=fresh_episode_data.title,
                            overview=fresh_episode_data.overview,
                            air_date=fresh_episode_data.air_date,
                            air_time=fresh_episode_data.air_time,
                        )
                    )
            if pending_episodes:
                await service.show_repository.add_episodes_to_season(
                    season_id=existing_season.id,
                    episodes=pending_episodes,
                    skipped=existing_season.skipped,
                )
        else:
            # Add new season (and its episodes)
            # Mark as skipped if continuous_download is effectively off
            poster_refresh_needed = True
            log.debug(
                "Adding new season %s to show %s",
                fresh_season_data.number,
                db_show.name,
            )
            global_cd = MiraMediaConfig().misc.continuous_download
            effective_cd = (
                db_show.continuous_download
                if db_show.continuous_download is not None
                else global_cd
            )
            specials_enabled = MiraMediaConfig().misc.download_specials
            if fresh_season_data.number == 0 and not specials_enabled:
                skip_new = True  # Specials default to skipped unless enabled
            else:
                skip_new = not effective_cd

            episodes_for_schema = [
                Episode(
                    id=EpisodeId(ep_data.id),
                    number=ep_data.number,
                    title=ep_data.title,
                    overview=ep_data.overview,
                    air_date=ep_data.air_date,
                    air_time=ep_data.air_time,
                )
                for ep_data in fresh_season_data.episodes
            ]

            season_schema = Season(
                id=SeasonId(fresh_season_data.id),
                number=fresh_season_data.number,
                episodes=episodes_for_schema,
            )
            await service.show_repository.add_season_to_show(
                show_id=db_show.id, season_data=season_schema, skipped=skip_new
            )

    if pending_episode_updates:
        await service.show_repository.update_episodes_attributes_bulk(
            pending_episode_updates
        )
        for season_number, episode_number in pending_episode_log_labels:
            log.debug(
                "Updated episode S%02dE%02d for show %s",
                season_number,
                episode_number,
                db_show.name,
            )

    await media_state.refresh_media_state(
        service.show_repository.db, show_id=db_show.id
    )
    updated_show = await service.show_repository.get_show_by_id(show_id=db_show.id)

    from miramedia.metadata.utils import poster_exists

    _poster_exists = poster_exists(metadata_provider.storage_path, updated_show.id)
    if poster_refresh_needed or not _poster_exists:
        log.debug(
            "Poster download for %s: new_season=%s, missing=%s",
            updated_show.name,
            poster_refresh_needed,
            not _poster_exists,
        )
        await release_session_before_external_io(service.show_repository.db)
        try:
            await asyncio.to_thread(
                partial(metadata_provider.download_show_poster_image, show=updated_show)
            )
        except Exception:  # noqa: BLE001
            log.warning(
                "Failed to download poster for show: %s",
                updated_show.name,
                exc_info=True,
            )
    log.info("Updated metadata for show: %s", updated_show.name)
    return updated_show
