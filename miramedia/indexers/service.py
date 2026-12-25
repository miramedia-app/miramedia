import asyncio
import logging
import os
import time
from collections.abc import Callable, Sequence

from miramedia import database
from miramedia.config import MiraMediaConfig
from miramedia.indexers.backends.generic import GenericIndexer
from miramedia.indexers.backends.jackett import Jackett
from miramedia.indexers.backends.native import get_native_indexer
from miramedia.indexers.backends.prowlarr import Prowlarr
from miramedia.indexers.query_text import (
    alias_search_names,
    sanitize_search_query,
    search_name_variants,
)
from miramedia.indexers.repository import IndexerRepository
from miramedia.indexers.schemas import IndexerQueryResult, IndexerQueryResultId
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

# Callback fired with ``(source_name, results)`` as each backend completes —
# used by the SSE streaming endpoint to surface partial results.
OnPartial = Callable[[str, list[IndexerQueryResult]], None]

_BREAKER_FAILURES: dict[str, tuple[int, float]] = {}
_BREAKER_THRESHOLD = max(1, int(os.getenv("MIRAMEDIA_INDEXER_CIRCUIT_FAILURES", "3")))
_BREAKER_COOLDOWN = max(
    1, int(os.getenv("MIRAMEDIA_INDEXER_CIRCUIT_COOLDOWN_SECONDS", "300"))
)
_INDEXER_FANOUT_LIMIT = max(1, int(os.getenv("MIRAMEDIA_INDEXER_FANOUT_LIMIT", "8")))


def _query_variants(
    name: str,
    suffix: str = "",
    year: int | None = None,
    aliases: Sequence[str] = (),
) -> list[str]:
    """Sanitized search queries for a media name.

    Always search the full title. A pre-colon fallback is safe only when it
    can be qualified with the media's premiere year; otherwise franchise
    titles such as ``Star Trek: Starfleet Academy`` become a dangerously broad
    ``Star Trek`` query. ``aliases`` are complete alternative titles, so each
    is searched as given.
    """
    queries: list[str] = []
    for index, variant in enumerate(search_name_variants(name)):
        if index > 0:
            if year is None:
                continue
            variant = f"{variant} {year}"
        query = sanitize_search_query(f"{variant}{suffix}")
        if query and query not in queries:
            queries.append(query)
    for alias in aliases:
        query = sanitize_search_query(f"{alias}{suffix}")
        if query and query not in queries:
            queries.append(query)
    return queries


def _merge_seeders(left: int | None, right: int | None) -> int | None:
    if left is None:
        return right
    if right is None:
        return left
    return max(left, right)


def _dedupe_results(results: list[IndexerQueryResult]) -> list[IndexerQueryResult]:
    """Drop duplicate torrents surfaced by more than one query variant."""
    by_url: dict[str, IndexerQueryResult] = {}
    order: list[str] = []
    for result in results:
        url = result.download_url
        if url in by_url:
            existing = by_url[url]
            merged_seeders = _merge_seeders(existing.seeders, result.seeders)
            if merged_seeders != existing.seeders:
                by_url[url] = existing.model_copy(update={"seeders": merged_seeders})
        else:
            by_url[url] = result
            order.append(url)
    return [by_url[url] for url in order]


class IndexerService:
    def __init__(self, indexer_repository: IndexerRepository) -> None:
        self.repository = indexer_repository
        self.indexers: list[GenericIndexer] = []
        self._initialized = False
        self._db_lock = asyncio.Lock()

    async def _ensure_initialized(self) -> None:
        """Lazy backend init — `get_all_sites()` is async so we can't do it in `__init__`."""
        if self._initialized:
            return
        config = MiraMediaConfig()
        if config.indexers.prowlarr.enabled:
            self.indexers.append(Prowlarr())
        if config.indexers.jackett.enabled:
            self.indexers.append(Jackett())
        if config.indexers.native.enabled:
            db_sites = await self.repository.get_all_sites()
            self.indexers.append(get_native_indexer(db_sites=db_sites))
        self._initialized = True

    async def _prepare_fanout(self) -> None:
        """Load the indexers, then return the connection to the pool.

        A search takes minutes. PostgreSQL ends a connection that stays idle in a
        transaction for this time, and the save after the search then fails. One
        search can run several queries at once on this session, so the lock lets
        only one of them use it at a time.
        """
        async with self._db_lock:
            try:
                await self._ensure_initialized()
            finally:
                # A search stream runs after the request closed this session.
                await database.release_session_before_external_io(self.repository.db)

    async def _save_results(self, results: list[IndexerQueryResult]) -> None:
        async with self._db_lock:
            try:
                await self.repository.save_results(results)
            finally:
                await database.release_session_before_external_io(self.repository.db)

    async def get_result(self, result_id: IndexerQueryResultId) -> IndexerQueryResult:
        return await self.repository.get_result(result_id=result_id)

    async def save_result(self, result: IndexerQueryResult) -> None:
        await self.repository.save_result(result=result)

    @staticmethod
    def _invoke_indexer_search(
        indexer: GenericIndexer, query: str, is_tv: bool, on_partial: OnPartial | None
    ) -> list[IndexerQueryResult]:
        """Run a single indexer's sync ``search`` call. Wrapped so the
        outer async method can dispatch it to a worker thread and the
        event loop stays free for other requests during long HTTP/CF work.
        """
        try:
            return indexer.search(query, is_tv=is_tv, on_site_result=on_partial)
        except TypeError:
            results = indexer.search(query, is_tv=is_tv)
            if on_partial is not None:
                on_partial(indexer.__class__.__name__, results)
            return results

    @staticmethod
    def _indexer_name(indexer: GenericIndexer) -> str:
        return getattr(indexer, "name", None) or indexer.__class__.__name__

    @staticmethod
    def _circuit_allows(name: str) -> bool:
        failures, opened_at = _BREAKER_FAILURES.get(name, (0, 0.0))
        if failures < _BREAKER_THRESHOLD:
            return True
        if time.monotonic() - opened_at >= _BREAKER_COOLDOWN:
            _BREAKER_FAILURES.pop(name, None)
            return True
        return False

    @staticmethod
    def _record_indexer_success(name: str) -> None:
        _BREAKER_FAILURES.pop(name, None)

    @staticmethod
    def _record_indexer_failure(name: str) -> None:
        failures, _opened_at = _BREAKER_FAILURES.get(name, (0, 0.0))
        failures += 1
        opened_at = time.monotonic() if failures >= _BREAKER_THRESHOLD else 0.0
        _BREAKER_FAILURES[name] = (failures, opened_at)
        if failures == _BREAKER_THRESHOLD:
            log.warning(
                "Indexer circuit opened for %s after %d failures; cooling down for %ss",
                name,
                failures,
                _BREAKER_COOLDOWN,
            )

    @staticmethod
    def _invoke_indexer_kwargs(
        fn: Callable[..., list[IndexerQueryResult]],
        kwargs: dict,
        extra: dict,
        on_partial: OnPartial | None,
        source_name: str,
    ) -> list[IndexerQueryResult]:
        """Sync helper for typed search methods (search_show/search_season/
        search_movie). Handles backends that don't accept on_site_result."""
        try:
            return fn(**kwargs, **extra)
        except TypeError:
            results = fn(**kwargs)
            if on_partial is not None:
                on_partial(source_name, results or [])
            return results

    async def search(
        self, query: str, is_tv: bool, on_partial: OnPartial | None = None
    ) -> list[IndexerQueryResult]:
        """Search indexers in parallel; each backend runs in its own thread."""
        await self._prepare_fanout()
        log.debug("Searching for: %s", query)
        sem = asyncio.Semaphore(_INDEXER_FANOUT_LIMIT)

        async def _run_one(indexer: GenericIndexer) -> list[IndexerQueryResult]:
            name = self._indexer_name(indexer)
            if not self._circuit_allows(name):
                log.info("Skipping %s: circuit breaker open", name)
                return []
            try:
                async with sem:
                    indexer_results = await asyncio.to_thread(
                        self._invoke_indexer_search, indexer, query, is_tv, on_partial
                    )
                self._record_indexer_success(name)
                log.debug(
                    "Indexer %s returned %d results for query: %s",
                    indexer.__class__.__name__,
                    len(indexer_results or []),
                    query,
                )
            except Exception as exc:  # noqa: BLE001
                self._record_indexer_failure(name)
                log.error(  # noqa: TRY400 — exception text may embed credentials
                    "Indexer %s failed for query '%s' (%s)",
                    indexer.__class__.__name__,
                    query,
                    type(exc).__name__,
                )
                return []
            else:
                return indexer_results or []

        gathered = await asyncio.gather(*(_run_one(i) for i in self.indexers))
        results: list[IndexerQueryResult] = []
        for r in gathered:
            results.extend(r or [])

        if results:
            await self._save_results(results)

        return results

    async def search_movie(
        self, movie: Movie, on_partial: OnPartial | None = None
    ) -> list[IndexerQueryResult]:
        await self._prepare_fanout()
        queries = _query_variants(movie.name, year=movie.year)

        extra = {"on_site_result": on_partial} if on_partial is not None else {}
        sem = asyncio.Semaphore(_INDEXER_FANOUT_LIMIT)

        async def _run_one(
            indexer: GenericIndexer, query: str
        ) -> list[IndexerQueryResult]:
            name = self._indexer_name(indexer)
            if not self._circuit_allows(name):
                log.info("Skipping %s: circuit breaker open", name)
                return []
            try:
                async with sem:
                    result = await asyncio.to_thread(
                        self._invoke_indexer_kwargs,
                        indexer.search_movie,
                        {"query": query, "movie": movie},
                        extra,
                        on_partial,
                        name,
                    )
                self._record_indexer_success(name)
            except Exception as exc:  # noqa: BLE001
                self._record_indexer_failure(name)
                log.error(  # noqa: TRY400 — exception text may embed credentials
                    "Indexer %s failed for movie search '%s' (%s)",
                    indexer.__class__.__name__,
                    query,
                    type(exc).__name__,
                )
                return []
            else:
                return result

        gathered = await asyncio.gather(
            *(_run_one(i, q) for q in queries for i in self.indexers)
        )
        results: list[IndexerQueryResult] = []
        for r in gathered:
            if r:
                results.extend(r)
        results = _dedupe_results(results)

        if results:
            await self._save_results(results)

        return results

    async def search_season(
        self, show: Show, season_number: int, on_partial: OnPartial | None = None
    ) -> list[IndexerQueryResult]:
        await self._prepare_fanout()
        queries = _query_variants(
            show.name,
            f" S{season_number:02d}",
            year=show.year,
            aliases=alias_search_names(show),
        )

        extra = {"on_site_result": on_partial} if on_partial is not None else {}
        sem = asyncio.Semaphore(_INDEXER_FANOUT_LIMIT)

        async def _run_one(
            indexer: GenericIndexer, query: str
        ) -> list[IndexerQueryResult]:
            name = self._indexer_name(indexer)
            if not self._circuit_allows(name):
                log.info("Skipping %s: circuit breaker open", name)
                return []
            try:
                async with sem:
                    result = await asyncio.to_thread(
                        self._invoke_indexer_kwargs,
                        indexer.search_season,
                        {"query": query, "show": show, "season_number": season_number},
                        extra,
                        on_partial,
                        name,
                    )
                self._record_indexer_success(name)
            except Exception as exc:  # noqa: BLE001
                self._record_indexer_failure(name)
                log.error(  # noqa: TRY400 — exception text may embed credentials
                    "Indexer %s failed for season search '%s' (%s)",
                    indexer.__class__.__name__,
                    query,
                    type(exc).__name__,
                )
                return []
            else:
                return result

        gathered = await asyncio.gather(
            *(_run_one(i, q) for q in queries for i in self.indexers)
        )
        results: list[IndexerQueryResult] = []
        for r in gathered:
            if r:
                results.extend(r)
        results = _dedupe_results(results)

        if results:
            await self._save_results(results)

        return results

    async def search_episode(
        self,
        show: Show,
        season_number: int,
        episode_number: int,
        on_partial: OnPartial | None = None,
    ) -> list[IndexerQueryResult]:
        await self._prepare_fanout()
        queries = _query_variants(
            show.name,
            f" S{season_number:02d}E{episode_number:02d}",
            year=show.year,
            aliases=alias_search_names(show),
        )

        extra = {"on_site_result": on_partial} if on_partial is not None else {}
        sem = asyncio.Semaphore(_INDEXER_FANOUT_LIMIT)

        async def _run_one(
            indexer: GenericIndexer, query: str
        ) -> list[IndexerQueryResult]:
            name = self._indexer_name(indexer)
            if not self._circuit_allows(name):
                log.info("Skipping %s: circuit breaker open", name)
                return []
            try:
                async with sem:
                    result = await asyncio.to_thread(
                        self._invoke_indexer_kwargs,
                        indexer.search_season,
                        {"query": query, "show": show, "season_number": season_number},
                        extra,
                        on_partial,
                        name,
                    )
                self._record_indexer_success(name)
            except Exception as exc:  # noqa: BLE001
                self._record_indexer_failure(name)
                log.error(  # noqa: TRY400 — exception text may embed credentials
                    "Indexer %s failed for episode search '%s' (%s)",
                    indexer.__class__.__name__,
                    query,
                    type(exc).__name__,
                )
                return []
            else:
                return result

        gathered = await asyncio.gather(
            *(_run_one(i, q) for q in queries for i in self.indexers)
        )
        results: list[IndexerQueryResult] = []
        for r in gathered:
            if r:
                results.extend(r)
        results = _dedupe_results(results)

        if results:
            await self._save_results(results)

        return results
