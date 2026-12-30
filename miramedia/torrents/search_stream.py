"""SSE torrent search orchestration — domain chunks, no HTTP serialization."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from miramedia.indexers import catalog
from miramedia.indexers.release_filters import filter_results_by_options
from miramedia.indexers.release_identity import ReleaseGroups, deny_key, release_key
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.scoring import evaluate_indexer_query_results
from miramedia.shows.service import filter_results_to_episode, filter_results_to_season
from miramedia.torrents.schemas import MediaType

if TYPE_CHECKING:
    from miramedia.indexers.release_filters import ReleaseFilter
    from miramedia.indexers.service import IndexerService
    from miramedia.movies.schemas import Movie
    from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_DONE = object()


@dataclass(frozen=True, slots=True)
class SearchStreamResultsChunk:
    source: str
    results: list[IndexerQueryResult]


@dataclass(frozen=True, slots=True)
class _Preview:
    candidates: list[catalog.CatalogCandidate]
    scored: list[IndexerQueryResult]
    deadline: float


class TorrentSearchStreamOrchestrator:
    """Runs indexer fan-out and yields scored chunks for SSE serialization."""

    def __init__(
        self,
        *,
        indexer_service: IndexerService,
        media_obj: Show | Movie | None,
        media_type: MediaType,
        is_tv: bool,
        season_number: int | None,
        episode_number: int | None,
        query_override: str | None,
        quality: list[str] | None,
        codec: list[str] | None,
        abort: threading.Event | None = None,
        local_filter: ReleaseFilter | None = None,
        groups: ReleaseGroups | None = None,
    ) -> None:
        self._indexer_service = indexer_service
        self._media_obj = media_obj
        self._media_type = media_type
        self._is_tv = is_tv
        self._season_number = season_number
        self._episode_number = episode_number
        self._query_override = query_override
        self._quality = quality
        self._codec = codec
        self.abort = abort or threading.Event()
        self._local_filter = local_filter
        self._groups = groups or ReleaseGroups()

    def _score(self, results: list[IndexerQueryResult]) -> list[IndexerQueryResult]:
        media = self._media_obj
        if not results or media is None:
            return []
        scored = evaluate_indexer_query_results(
            query_results=results,
            media=media,
            is_tv=self._is_tv,
            quality_allowed=media.preferred_quality
            if self._query_override
            else self._quality,
            codec_allowed=media.preferred_codec
            if self._query_override
            else self._codec,
            query_override=self._query_override,
        )
        scored = filter_results_by_options(scored, self._quality, self._codec)
        if not self._query_override and self._is_tv and self._season_number is not None:
            if self._episode_number is not None:
                return filter_results_to_episode(
                    scored, self._season_number, self._episode_number
                )
            return filter_results_to_season(scored, self._season_number)
        return scored

    def _visible_preview(self, result: IndexerQueryResult) -> bool:
        media = self._media_obj
        if media is None or media.skipped:
            return False
        if not self._is_tv:
            return True
        seasons = {season.number: season for season in cast("Show", media).seasons}
        if not result.season:
            return False
        for number in result.season:
            season = seasons.get(number)
            if season is None or season.skipped:
                return False
            allowed = {ep.number for ep in season.episodes if not ep.skipped}
            if (season.episodes and not allowed) or not set(result.episode).issubset(
                allowed
            ):
                return False
            if (
                number == self._season_number
                and self._episode_number is not None
                and self._episode_number not in allowed
            ):
                return False
        return True

    async def _run_preview(self, enqueue: Callable[[object], None]) -> None:
        media = self._media_obj
        if media is None or media.skipped:
            return
        deadline = asyncio.get_running_loop().time() + catalog.PREVIEW_SECONDS
        try:
            async with asyncio.timeout_at(deadline):
                candidates = await catalog.recent_candidates(
                    media_type=self._media_type,
                    media_id=media.id,
                    library=media.library,
                    local_filter=self._local_filter,
                )
                eligible = [
                    item.result
                    for item in candidates
                    if self._visible_preview(item.result)
                ]
                if eligible:
                    scored = await asyncio.to_thread(self._score, eligible)
                    if scored and not self.abort.is_set():
                        enqueue(_Preview(candidates, scored, deadline))
        except Exception as exc:  # noqa: BLE001
            log.debug("Skipped release preview (%s)", type(exc).__name__)

    def make_partial_callback(
        self,
        main_loop: asyncio.AbstractEventLoop,
        enqueue: Callable[[object], None],
    ) -> Callable[[str, list[IndexerQueryResult]], None]:
        def on_partial(source_name: str, results: list[IndexerQueryResult]) -> None:
            if self.abort.is_set():
                return
            try:
                # The scorer mutates scores. A shared provider callback can
                # deliver the same object more than once or to several searches.
                scored = self._score(
                    [
                        result.model_copy()
                        for result in results
                        if release_key(result) is not None
                    ]
                )
                if scored and not self.abort.is_set():
                    main_loop.call_soon_threadsafe(
                        enqueue, (source_name, scored, datetime.now(UTC))
                    )
            except Exception as exc:  # noqa: BLE001
                log.warning("Skipped invalid search results (%s)", type(exc).__name__)

        return on_partial

    async def _run_search(self, enqueue: Callable[[object], None]) -> None:
        on_partial = self.make_partial_callback(asyncio.get_running_loop(), enqueue)
        media = self._media_obj
        try:
            if self._query_override:
                await self._indexer_service.search(
                    query=self._query_override, is_tv=self._is_tv, on_partial=on_partial
                )
            elif self._media_type == MediaType.show and media is not None:
                show = cast("Show", media)
                if self._episode_number is not None and self._season_number is not None:
                    await self._indexer_service.search_episode(
                        show=show,
                        season_number=self._season_number,
                        episode_number=self._episode_number,
                        on_partial=on_partial,
                    )
                elif self._season_number is not None:
                    await self._indexer_service.search_season(
                        show=show,
                        season_number=self._season_number,
                        on_partial=on_partial,
                    )
                else:
                    await self._indexer_service.search_show(
                        show=show, on_partial=on_partial
                    )
            elif self._media_type == MediaType.movie and media is not None:
                await self._indexer_service.search_movie(
                    movie=cast("Movie", media), on_partial=on_partial
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("SSE indexer search failed (%s)", type(exc).__name__)
        finally:
            # The last callback can have been queued from this same event loop.
            asyncio.get_running_loop().call_soon(enqueue, _DONE)

    @staticmethod
    async def persist_chunk(
        results: list[IndexerQueryResult],
    ) -> list[IndexerQueryResult]:
        from miramedia.database import background_session
        from miramedia.indexers.repository import IndexerRepository
        from miramedia.torrents.repository import TorrentRepository

        async with background_session() as db:
            hashes = {item.id: key for item in results if (key := deny_key(item))}
            if hashes:
                blocked = await TorrentRepository(db).get_blocked_hashes(
                    list(hashes.values())
                )
                results = [
                    item for item in results if hashes.get(item.id) not in blocked
                ]
            if results:
                await IndexerRepository(db).save_results(results)
        return results

    async def _write_observations(
        self, batches: asyncio.Queue[tuple[list[IndexerQueryResult], datetime] | None]
    ) -> None:
        if self._media_obj is None:
            return
        while (batch := await batches.get()) is not None:
            results, observed_at = batch
            await catalog.observe_live(
                results,
                media_type=self._media_type,
                media_id=self._media_obj.id,
                observed_at=observed_at,
            )

    async def stream(
        self,
    ) -> AsyncGenerator[SearchStreamResultsChunk | catalog.ReleasePreviewChunk]:
        chunk_queue: asyncio.Queue = asyncio.Queue(maxsize=50)
        observations: asyncio.Queue[
            tuple[list[IndexerQueryResult], datetime] | None
        ] = asyncio.Queue(maxsize=50)
        groups = self._groups

        def _safe_put(item: object) -> None:
            if self.abort.is_set():
                return
            if chunk_queue.full():
                if isinstance(item, _Preview):
                    return
                chunk_queue.get_nowait()
            chunk_queue.put_nowait(item)

        search_task = asyncio.create_task(self._run_search(_safe_put))
        tasks = [search_task]
        use_catalog = (
            not self._query_override
            and self._media_obj is not None
            and catalog.enabled()
        )
        writer = None
        if use_catalog:
            tasks.append(asyncio.create_task(self._run_preview(_safe_put)))
            writer = asyncio.create_task(self._write_observations(observations))
            tasks.append(writer)
        try:
            while True:
                item = await chunk_queue.get()
                if item is _DONE:
                    if writer is not None:
                        try:
                            # A slow or failed catalog cannot hold a finished
                            # search open for the sum of all write timeouts.
                            async with asyncio.timeout(2):
                                await observations.put(None)
                                await writer
                        except Exception as exc:  # noqa: BLE001
                            log.debug(
                                "Skipped pending catalog writes (%s)",
                                type(exc).__name__,
                            )
                    return
                if isinstance(item, _Preview):
                    if asyncio.get_running_loop().time() <= item.deadline:
                        chunk = catalog.preview_chunk(
                            item.candidates, item.scored, groups
                        )
                        if chunk.results:
                            yield chunk
                    continue
                source_name, scored, observed_at = item
                if self._media_obj is None:
                    continue
                scored = await catalog.filter_live(
                    scored,
                    media_type=self._media_type,
                    media_id=self._media_obj.id,
                    local_filter=self._local_filter,
                )
                if not scored:
                    continue
                try:
                    persisted = await self.persist_chunk(scored)
                except Exception as exc:  # noqa: BLE001
                    log.warning(
                        "Skipped unsaved search results (%s)", type(exc).__name__
                    )
                    continue
                if writer is not None and persisted and not observations.full():
                    observations.put_nowait((persisted, observed_at))
                if changes := groups.update(persisted):
                    yield SearchStreamResultsChunk(source=source_name, results=changes)
        finally:
            self.abort.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
