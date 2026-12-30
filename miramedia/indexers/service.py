import asyncio
import inspect
import logging
import os
import time
from collections.abc import Callable, Sequence

from miramedia import database
from miramedia.config import MiraMediaConfig
from miramedia.indexers.backends.generic import GenericIndexer
from miramedia.indexers.backends.jackett import Jackett
from miramedia.indexers.backends.native import NativeIndexer, get_native_indexer
from miramedia.indexers.backends.prowlarr import Prowlarr
from miramedia.indexers.backends.site_search import Flights
from miramedia.indexers.query_text import (
    alias_search_names,
    sanitize_search_query,
    search_name_variants,
)
from miramedia.indexers.release_identity import dedupe_variants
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


def _dedupe_results(results: list[IndexerQueryResult]) -> list[IndexerQueryResult]:
    return dedupe_variants(results)


class IndexerService:
    def __init__(self, indexer_repository: IndexerRepository) -> None:
        self.repository = indexer_repository
        self.indexers: list[GenericIndexer] = []
        self._initialized = False
        self._db_lock = asyncio.Lock()
        self._flights: Flights = {}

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
        return IndexerService._invoke_indexer_kwargs(
            indexer.search,
            {"query": query, "is_tv": is_tv},
            on_partial,
            IndexerService._indexer_name(indexer),
        )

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
        on_partial: OnPartial | None,
        source_name: str,
    ) -> list[IndexerQueryResult]:
        """Check the signature once. An internal TypeError must never cause a retry."""
        parameters = inspect.signature(fn).parameters
        accepts = "on_site_result" in parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()
        )
        if accepts:
            return fn(**kwargs, on_site_result=on_partial) or []
        results = fn(**kwargs) or []
        if on_partial:
            on_partial(source_name, results)
        return results

    async def _fanout(
        self,
        method: str,
        queries: list[str],
        kwargs: dict,
        on_partial: OnPartial | None,
    ) -> list[IndexerQueryResult]:
        await self._prepare_fanout()
        sem = asyncio.Semaphore(_INDEXER_FANOUT_LIMIT)

        async def dispatch(
            indexer: GenericIndexer, query: str
        ) -> list[IndexerQueryResult]:
            name = self._indexer_name(indexer)
            if not self._circuit_allows(name):
                if on_partial:
                    on_partial(name, [])
                return []
            # Only publish callbacks on the owner loop. A backend may call
            # several times, then raise. Never retry a partially completed read.
            chunks: list[tuple[str, list[IndexerQueryResult]]] = []

            def received(source: str, rows: list[IndexerQueryResult]) -> None:
                chunks.append((source, rows))

            try:
                async with sem:
                    rows = await asyncio.to_thread(
                        self._invoke_indexer_kwargs,
                        getattr(indexer, method),
                        {"query": query, **kwargs},
                        received if on_partial else None,
                        name,
                    )
                self._record_indexer_success(name)
            except Exception as exc:  # noqa: BLE001
                self._record_indexer_failure(name)
                log.error(  # noqa: TRY400 - exceptions can contain private query data
                    "Indexer %s failed (%s)", type(indexer).__name__, type(exc).__name__
                )
                rows = []
            for row in rows:
                row.source_backend = name
            if on_partial:
                for source, partial_rows in chunks or [(name, rows)]:
                    for row in partial_rows:
                        row.source_backend = name
                    on_partial(source, partial_rows)
            return rows

        jobs = [
            indexer.search_variants(
                method, queries, kwargs, on_partial, flights=self._flights
            )
            for indexer in self.indexers
            if isinstance(indexer, NativeIndexer)
        ]
        jobs.extend(
            dispatch(indexer, query)
            for query in queries
            for indexer in self.indexers
            if not isinstance(indexer, NativeIndexer)
        )
        groups = await asyncio.gather(*jobs)
        results = _dedupe_results([item for group in groups for item in group])
        if results and on_partial is None:
            await self._save_results(results)
        return results

    async def search(
        self, query: str, is_tv: bool, on_partial: OnPartial | None = None
    ) -> list[IndexerQueryResult]:
        return await self._fanout("search", [query], {"is_tv": is_tv}, on_partial)

    async def search_movie(
        self, movie: Movie, on_partial: OnPartial | None = None
    ) -> list[IndexerQueryResult]:
        queries = _query_variants(movie.name, year=movie.year)
        return await self._fanout("search_movie", queries, {"movie": movie}, on_partial)

    async def search_show(
        self, show: Show, on_partial: OnPartial | None = None
    ) -> list[IndexerQueryResult]:
        queries = (
            [f"{name} {show.year}" for name in search_name_variants(show.name)]
            if show.year is not None
            else [show.name]
        )
        return await self._fanout("search", queries, {"is_tv": True}, on_partial)

    async def search_season(
        self, show: Show, season_number: int, on_partial: OnPartial | None = None
    ) -> list[IndexerQueryResult]:
        queries = _query_variants(
            show.name,
            f" S{season_number:02d}",
            year=show.year,
            aliases=alias_search_names(show),
        )
        return await self._fanout(
            "search_season",
            queries,
            {"show": show, "season_number": season_number},
            on_partial,
        )

    async def search_episode(
        self,
        show: Show,
        season_number: int,
        episode_number: int,
        on_partial: OnPartial | None = None,
    ) -> list[IndexerQueryResult]:
        queries = _query_variants(
            show.name,
            f" S{season_number:02d}E{episode_number:02d}",
            year=show.year,
            aliases=alias_search_names(show),
        )
        return await self._fanout(
            "search_season",
            queries,
            {"show": show, "season_number": season_number},
            on_partial,
        )
