"""Scheduler task for release feeds."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from miramedia.config import MiraMediaConfig
from miramedia.movies.schemas import MovieId
from miramedia.shows.schemas import ShowId

if TYPE_CHECKING:
    from miramedia.feeds.service import FeedMatch

log = logging.getLogger(__name__)


async def observe_release_feeds() -> None:
    misc = MiraMediaConfig().misc
    if not misc.release_feeds_enabled:
        return

    from miramedia.database import SessionLocalBackground
    from miramedia.feeds.service import FeedObserveService

    if SessionLocalBackground is None:
        log.warning("SessionLocalBackground unavailable — skipping feed poll")
        return

    matches: list[FeedMatch] = []
    async with SessionLocalBackground() as db:
        try:
            matches = await FeedObserveService(db).poll_due_sources()
        except Exception:
            await db.rollback()
            log.exception("Observe release feed poll failed")
    if misc.release_feeds_start_downloads:
        await search_feed_matches(matches)


async def search_feed_matches(matches: list[FeedMatch]) -> None:
    """Run the normal automatic search now for each title that a feed matched.

    The search applies each rule of an automatic download and selects the best
    release, which is not always the one in the feed. A crash loses only the
    head start: the scheduled search finds the title later.
    """
    from miramedia.background_services import bg_movie_service, bg_show_service
    from miramedia.movies.service import _try_auto_download_movie_id_impl
    from miramedia.shows.service import _try_auto_download_show_id_impl

    for match in matches:
        log.info(
            "feed_search_started",
            extra={"media_type": match.media_type, "media_id": str(match.media_id)},
        )
        try:
            # The pause came from a search that found only blocked releases. The
            # feed shows a new one.
            if match.media_type == "movie":
                movie_id = MovieId(match.media_id)
                async with bg_movie_service() as movies:
                    await movies.movie_repository.set_auto_download_backoff(
                        movie_id, None
                    )
                await _try_auto_download_movie_id_impl(movie_id)
            else:
                show_id = ShowId(match.media_id)
                async with bg_show_service() as shows:
                    await shows.show_repository.set_auto_download_backoff(show_id, None)
                await _try_auto_download_show_id_impl(
                    show_id, season_numbers=match.season_numbers
                )
        except Exception:
            log.exception("Feed search failed for %s", match.media_id)
