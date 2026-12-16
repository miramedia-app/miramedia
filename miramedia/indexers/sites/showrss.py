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
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import Element

from miramedia import xml_safety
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


def _age_days(pub_date: str | None) -> int:
    if not pub_date:
        return 0
    try:
        published = parsedate_to_datetime(pub_date)
    except (TypeError, ValueError):
        return 0
    if published.tzinfo is None:
        published = published.replace(tzinfo=UTC)
    return max(0, (datetime.now(UTC) - published).days)


def _text(item: Element, tag: str) -> str:
    return (item.findtext(tag) or "").strip()


class ShowRssSite(BaseSite):
    name = "showrss"
    url = "https://showrss.info"
    supports_tv = True
    supports_movies = False
    cloudflare_protected = False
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
        except Exception:
            log.exception("showRSS feed fetch failed")
            return []
        return self._parse_feed(xml, query_tokens)

    def _parse_feed(
        self, xml: str, query_tokens: list[str]
    ) -> list[IndexerQueryResult]:
        try:
            root = xml_safety.fromstring(xml)
        except Exception:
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
        feed_title = _text(item, "title")
        raw_title = _text(item, f"{_TV_NS}raw_title")
        show_name = _text(item, f"{_TV_NS}show_name")
        # The raw release name carries SxxEyy and quality; the display title
        # (``Show 52x05 Name 720p``) is the fallback.
        title = raw_title or feed_title
        if not title:
            return None
        if not _matches(query_tokens, f"{show_name} {raw_title} {feed_title}"):
            return None

        info_hash = _text(item, f"{_TV_NS}info_hash")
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
            age=_age_days(item.findtext("pubDate")),
            indexer="showrss",
        )
