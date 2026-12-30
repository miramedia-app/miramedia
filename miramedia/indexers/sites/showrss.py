"""showRSS — public TV episode feed.

showRSS has no keyword search. Its global feed (``/other/all.rss``) lists only
the most recent episode releases, so this site finds recent episodes only:
older seasons never appear. Items are kept when every query word matches the
start of a word in the release name, then scored downstream like any other
site's results.
"""

from __future__ import annotations

import logging
import re
from xml.etree.ElementTree import Element

from miramedia import xml_safety
from miramedia.indexers import health
from miramedia.indexers.age import age_from_rfc822
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.sites.base import BaseSite, build_magnet
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_FEED_PATH = "/other/all.rss"
_TV_NS = "{https://showrss.info}"
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _tokens(text: str) -> list[str]:
    return _NON_ALNUM_RE.sub(" ", text.lower()).split()


def _matches(query_tokens: list[str], text: str) -> bool:
    """True when every query word is the start of a word in ``text``.

    Prefix matching lets a season query (``s52``) match an episode release
    (``s52e05``) while ``live`` does not match ``deliver``.
    """
    words = _tokens(text)
    return all(any(w.startswith(t) for w in words) for t in query_tokens)


def _text(item: Element, tag: str) -> str:
    return (item.findtext(tag) or "").strip()


def release_fields(item: Element) -> tuple[str, str]:
    """The raw name carries the episode and quality. Fall back to the display title."""
    title = _text(item, f"{_TV_NS}raw_title") or _text(item, "title")
    return title, _text(item, f"{_TV_NS}info_hash")


class ShowRssSite(BaseSite):
    name = "showrss"
    url = "https://showrss.info"
    supports_tv = True
    supports_movies = False
    cloudflare_protected = False
    has_latest = True
    default_enabled = True
    test_path = _FEED_PATH

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        if category == "movies":
            return []
        return self._search_feed(query)

    def search_show(
        self,
        query: str,
        show: Show,
        season_number: int,
    ) -> list[IndexerQueryResult]:
        return self._search_feed(query)

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        return []  # showRSS is TV only

    def _search_feed(self, query: str) -> list[IndexerQueryResult]:
        query_tokens = _tokens(query)
        if not query_tokens:
            return []
        try:
            xml = self._fetch_over_mirrors(_FEED_PATH)
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.warning("showRSS feed fetch failed (%s)", type(exc).__name__)
            return []
        return self._parse_feed(xml, query_tokens)

    def latest(self) -> list[IndexerQueryResult]:
        # No query words: each item of the feed matches.
        return self._parse_feed(self._fetch_over_mirrors(_FEED_PATH), [])

    def _parse_feed(
        self, xml: str, query_tokens: list[str]
    ) -> list[IndexerQueryResult]:
        try:
            root = xml_safety.fromstring(xml)
        except Exception:  # noqa: BLE001
            log.warning("showRSS returned malformed XML")
            return []

        results: list[IndexerQueryResult] = []
        for item in root.iter("item"):
            result = self._map_item(item, query_tokens)
            if result is not None:
                results.append(result)
        log.info("showRSS returned %d matching results", len(results))
        return results

    def _map_item(
        self, item: Element, query_tokens: list[str]
    ) -> IndexerQueryResult | None:
        title, info_hash = release_fields(item)
        if not title:
            return None
        if query_tokens:
            show_name = _text(item, f"{_TV_NS}show_name")
            feed_title = _text(item, "title")
            if not _matches(query_tokens, f"{show_name} {title} {feed_title}"):
                return None

        try:
            magnet = build_magnet(info_hash, title)
        except ValueError:
            log.warning(
                "showrss: dropping row with invalid info hash (len=%d)",
                len(info_hash),
            )
            return None

        return IndexerQueryResult(
            title=title,
            download_url=magnet,
            seeders=None,  # the feed publishes no swarm data
            flags=[],
            size=0,  # nor sizes
            usenet=False,
            age=age_from_rfc822(item.findtext("pubDate")),
            indexer="showrss",
        )
