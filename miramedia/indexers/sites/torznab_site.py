"""Torznab site — For private trackers and custom Torznab-compatible endpoints."""

import logging
from dataclasses import dataclass

from miramedia.indexers import health
from miramedia.indexers.backends.torznab_mixin import TorznabMixin
from miramedia.indexers.http_retry import same_origin
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.sites.base import BaseSite
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TorznabSiteConfig:
    name: str = ""
    url: str = ""
    mirror_urls: tuple[str, ...] = ()
    api_key: str = ""
    supports_tv: bool = True
    supports_movies: bool = True
    categories_tv: str = "5000"
    categories_movies: str = "2000"
    cloudflare_protected: bool = False


class TorznabSite(BaseSite, TorznabMixin):
    """
    A site that speaks the Torznab protocol directly.
    Used for private trackers and any custom Torznab-compatible endpoint.
    """

    private_endpoint = True
    supports_tv = True
    supports_movies = True

    def __init__(self, config: TorznabSiteConfig, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.name = config.name or "torznab"
        self.url = config.url
        self.mirror_urls = list(config.mirror_urls)
        self.api_key = config.api_key
        self.categories_tv = config.categories_tv
        self.categories_movies = config.categories_movies
        self.supports_tv = config.supports_tv
        self.supports_movies = config.supports_movies
        self.cloudflare_protected = config.cloudflare_protected

    def _torznab_search(self, params: dict) -> list[IndexerQueryResult]:
        """Execute a Torznab search and parse the XML results."""
        if self.api_key:
            params["apikey"] = self.api_key

        # Torznab URLs keep their exact path, so this does not use the
        # origin-based mirror failover of the scraped sites.
        results: list[IndexerQueryResult] | None = None
        for url in dict.fromkeys([self.url, *self.mirror_urls]):
            try:
                if self.api_key:
                    same_origin(url, self.url)
                xml = self._fetch(url, params=params)
                health.validate("torznab", xml)
                results = self.process_search_result(xml=xml)
                break
            except Exception as exc:  # noqa: BLE001
                health.note_exception(exc)
                if health.stopped():
                    break
                log.error(  # noqa: TRY400 — exception text embeds apikey URL
                    "Torznab search failed for %s (%s)",
                    self.name,
                    type(exc).__name__,
                )
        if results is None:
            return []

        # Override indexer name
        for r in results:
            r.indexer = self.name

        log.info("Torznab site %s returned %s results", self.name, len(results))
        return results

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        cat = self.categories_tv if category == "tv" else self.categories_movies
        return self._torznab_search(
            {
                "t": "search",
                "q": query,
                "cat": cat,
            }
        )

    def search_show(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        params: dict[str, str | int] = {
            "t": "tvsearch",
            "q": query,
            "cat": self.categories_tv,
            "season": season_number,
        }
        if show.imdb_id:
            params["imdbid"] = show.imdb_id
        if show.metadata_provider == "tmdb":
            params["tmdbid"] = show.external_id
        elif show.metadata_provider == "tvdb":
            params["tvdbid"] = show.external_id

        return self._torznab_search(params)

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        params: dict[str, str | int] = {
            "t": "movie",
            "q": query,
            "cat": self.categories_movies,
        }
        if movie.imdb_id:
            params["imdbid"] = movie.imdb_id
        if movie.metadata_provider == "tmdb":
            params["tmdbid"] = movie.external_id
        elif movie.metadata_provider == "tvdb":
            params["tvdbid"] = movie.external_id

        return self._torznab_search(params)
