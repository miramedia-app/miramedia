import concurrent.futures
import logging
from concurrent.futures.thread import ThreadPoolExecutor
from dataclasses import dataclass
from xml.etree.ElementTree import Element

import requests

from miramedia import xml_safety
from miramedia.config import MiraMediaConfig
from miramedia.indexers.backends.generic import GenericIndexer
from miramedia.indexers.backends.torznab_mixin import TorznabMixin
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)


@dataclass
class IndexerInfo:
    supports_tv_search: bool
    supports_tv_search_tmdb: bool
    supports_tv_search_imdb: bool
    supports_tv_search_tvdb: bool
    supports_tv_search_season: bool
    supports_tv_search_episode: bool

    supports_movie_search: bool
    supports_movie_search_tmdb: bool
    supports_movie_search_imdb: bool
    supports_movie_search_tvdb: bool


def _supported_params(element: Element | None) -> set[str] | None:
    """The search parameters of one capability, or None when it is not available."""
    if element is None or element.attrib.get("available") != "yes":
        return None
    return {
        name.strip() for name in element.attrib.get("supportedParams", "").split(",")
    }


class Jackett(GenericIndexer, TorznabMixin):
    def __init__(self) -> None:
        """
        A subclass of GenericIndexer for interacting with the Jacket API.

        """
        super().__init__(name="jackett")
        indexers_cfg = MiraMediaConfig().indexers
        config = indexers_cfg.jackett
        self.api_key = config.api_key
        self.url = config.url
        self.indexers = config.indexers
        self.timeout_seconds = indexers_cfg.timeout_seconds

    def search(self, query: str, is_tv: bool) -> list[IndexerQueryResult]:
        log.debug("Searching for %s", query)

        params = {"q": query, "t": "tvsearch" if is_tv else "movie"}

        return self.__search_jackett(params)

    def __search_jackett(self, params: dict) -> list[IndexerQueryResult]:
        futures = []
        with ThreadPoolExecutor() as executor, requests.Session() as session:
            for indexer in self.indexers:
                future = executor.submit(
                    self.get_torrents_by_indexer, indexer, params, session
                )
                futures.append(future)

            responses = []
            failed = 0

            for future in concurrent.futures.as_completed(futures):
                try:
                    result = future.result()
                    if result is not None:
                        responses.extend(result)
                except Exception as exc:  # noqa: BLE001
                    # Never log the exception itself: requests errors embed the
                    # full URL including the ``apikey`` query parameter.
                    failed += 1
                    log.error(  # noqa: TRY400 — exception text embeds apikey URL
                        "Searching failed (%s)",
                        type(exc).__name__,
                    )

        if futures and failed == len(futures):
            msg = f"All {failed} Jackett indexers failed"
            raise RuntimeError(msg)
        return responses

    def __get_search_capabilities(
        self, indexer: str, session: requests.Session
    ) -> IndexerInfo:
        url = self.url + f"/api/v2.0/indexers/{indexer}/results/torznab/api"
        response = session.get(
            url,
            params={"apikey": self.api_key, "t": "caps"},
            timeout=self.timeout_seconds,
        )
        if response.status_code != 200:
            msg = f"Cannot get search capabilities for Indexer {indexer}"
            log.error(msg)
            raise RuntimeError(msg)

        xml_tree = xml_safety.fromstring(response.text)
        tv_params = _supported_params(xml_tree.find("./*/tv-search"))
        movie_params = _supported_params(xml_tree.find("./*/movie-search"))

        return IndexerInfo(
            supports_tv_search=tv_params is not None,
            supports_tv_search_imdb="imdbid" in (tv_params or ()),
            supports_tv_search_tmdb="tmdbid" in (tv_params or ()),
            supports_tv_search_tvdb="tvdbid" in (tv_params or ()),
            supports_tv_search_season="season" in (tv_params or ()),
            supports_tv_search_episode="ep" in (tv_params or ()),
            supports_movie_search=movie_params is not None,
            supports_movie_search_imdb="imdbid" in (movie_params or ()),
            supports_movie_search_tmdb="tmdbid" in (movie_params or ()),
            supports_movie_search_tvdb="tvdbid" in (movie_params or ()),
        )

    def __get_optimal_query_parameters(
        self, indexer: str, session: requests.Session, params: dict
    ) -> dict[str, str]:
        query_params = {"apikey": self.api_key, "t": params["t"]}

        search_capabilities = self.__get_search_capabilities(
            indexer=indexer, session=session
        )
        if params["t"] == "tvsearch":
            if not search_capabilities.supports_tv_search:
                msg = f"Indexer {indexer} does not support TV search"
                raise RuntimeError(msg)
            if search_capabilities.supports_tv_search_season and "season" in params:
                query_params["season"] = params["season"]
            if search_capabilities.supports_tv_search_episode and "ep" in params:
                query_params["ep"] = params["ep"]
            if search_capabilities.supports_tv_search_imdb and "imdbid" in params:
                query_params["imdbid"] = params["imdbid"]
            elif search_capabilities.supports_tv_search_tvdb and "tvdbid" in params:
                query_params["tvdbid"] = params["tvdbid"]
            elif search_capabilities.supports_tv_search_tmdb and "tmdbid" in params:
                query_params["tmdbid"] = params["tmdbid"]
            else:
                query_params["q"] = params["q"]
        if params["t"] == "movie":
            if not search_capabilities.supports_movie_search:
                msg = f"Indexer {indexer} does not support Movie search"
                raise RuntimeError(msg)
            if search_capabilities.supports_movie_search_imdb and "imdbid" in params:
                query_params["imdbid"] = params["imdbid"]
            elif search_capabilities.supports_movie_search_tvdb and "tvdbid" in params:
                query_params["tvdbid"] = params["tvdbid"]
            elif search_capabilities.supports_movie_search_tmdb and "tmdbid" in params:
                query_params["tmdbid"] = params["tmdbid"]
            else:
                query_params["q"] = params["q"]
        return query_params

    def get_torrents_by_indexer(
        self, indexer: str, params: dict, session: requests.Session
    ) -> list[IndexerQueryResult]:
        url = f"{self.url}/api/v2.0/indexers/{indexer}/results/torznab/api"
        query_params = self.__get_optimal_query_parameters(
            indexer=indexer, session=session, params=params
        )
        response = session.get(url, timeout=self.timeout_seconds, params=query_params)
        log.debug(
            "Indexer %s request: %s/api/v2.0/indexers/%s/results/torznab/api",
            indexer,
            self.url.rstrip("/"),
            indexer,
        )

        if response.status_code != 200:
            msg = f"Jackett indexer {indexer} answered HTTP {response.status_code}"
            log.error(msg)
            raise RuntimeError(msg)

        results = self.process_search_result(response.content)

        log.info("Indexer %s returned %s results", indexer, len(results))
        return results

    def search_season(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        log.debug("Searching for season %s of show %s", season_number, show.name)
        params = {
            "t": "tvsearch",
            "season": season_number,
            "q": query,
        }
        if show.imdb_id:
            params["imdbid"] = show.imdb_id
        params[show.metadata_provider + "id"] = show.external_id
        return self.__search_jackett(params=params)

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        log.debug("Searching for movie %s", movie.name)
        params = {
            "t": "movie",
            "q": query,
        }
        if movie.imdb_id:
            params["imdbid"] = movie.imdb_id
        params[movie.metadata_provider + "id"] = movie.external_id
        return self.__search_jackett(params=params)
