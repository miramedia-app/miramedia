"""EXT Torrents native indexer with first-party mirror failover."""

from __future__ import annotations

import hashlib
import logging
import re
import time
from datetime import UTC, date, datetime
from typing import Any, ClassVar, TypedDict, cast
from urllib.parse import urlencode

import httpx2
from selectolax.lexbor import LexborHTMLParser, LexborNode

from miramedia.cloudflare.session import CloudflareSession
from miramedia.indexers import health
from miramedia.indexers.age import age_from_date, age_from_label
from miramedia.indexers.contracts import InvalidResponseError
from miramedia.indexers.http_retry import (
    MAX_RESPONSE_BYTES,
    bounded_request,
    indexer_fanout_deadline_seconds,
)
from miramedia.indexers.mirrors import response_origin
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import (
    _DEFAULT_USER_AGENT,
    _DETAIL_FETCH_WORKERS,
    BaseSite,
    _remaining,
    parse_size_to_bytes,
)
from miramedia.movies.schemas import Movie
from miramedia.shows.schemas import Show

log = logging.getLogger(__name__)

_WHITESPACE_RE = re.compile(r"\s+")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,:;!?])")


class ExtCloudflareBlockedError(RuntimeError):
    """Every mirror answered with a Cloudflare challenge and no bypass can solve it."""


class _ExtRow(TypedDict):
    torrent_id: int
    title: str
    seeders: int | None
    size: int
    age: int | None


def parse_ext_title(title_link: LexborNode) -> str:
    """Restore spaces EXT's query-highlight ``<span>`` strips from titles."""
    title = _WHITESPACE_RE.sub(" ", title_link.text(separator=" ", strip=True)).strip()
    return _SPACE_BEFORE_PUNCT_RE.sub(r"\1", title)


def parse_ext_age_days(
    age_span: LexborNode | None,
    *,
    now: datetime | None = None,
) -> int | None:
    """Age in days from an EXT ``Age`` cell.

    Prefers the absolute ``title`` date (``15 January 2022``) and falls
    back to relative phrases (``8 months ago``).
    """
    if age_span is None:
        return None
    absolute = (age_span.attributes.get("title") or "").strip()
    parsed = _parse_absolute_date(absolute)
    if parsed is not None:
        return age_from_date(parsed, now=now)
    return age_from_label(age_span.text(strip=True))


def _parse_absolute_date(value: str) -> date | None:
    if not value:
        return None
    for fmt in ("%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=UTC).date()
        except ValueError:
            continue
    return None


def _close_session(session: object) -> None:
    closer = getattr(session, "close", None)
    if not callable(closer):
        return
    try:
        closer()
    except Exception:
        log.debug("EXT session close failed", exc_info=True)


class ExtSite(BaseSite):
    name = "ext"
    # Canonical first-party domain. Which mirrors Cloudflare challenges changes
    # over time (all of them at times), so plain HTTP is tried on each mirror
    # first and the bypass is used only for the mirrors that challenged.
    test_path = "/browse/?q=Sintel"
    url = "https://ext.to"
    available_urls: ClassVar[list[str]] = [
        "https://ext.to",
        "https://ext2.to",
        "https://search.extto.com",
        "https://t.extto.com",
        # t.extto.com currently redirects here, so allow and try its target.
        "https://extto.com",
    ]
    supports_tv = True
    supports_movies = True
    cloudflare_protected = True
    default_enabled = True

    _TOKEN_RE = re.compile(r"window\.searchPageToken\s*=\s*['\"]([^'\"]+)")

    def search(self, query: str, category: str) -> list[IndexerQueryResult]:
        return self._search(query)

    def search_show(
        self, query: str, show: Show, season_number: int
    ) -> list[IndexerQueryResult]:
        return self._search(query)

    def search_movie(self, query: str, movie: Movie) -> list[IndexerQueryResult]:
        return self._search(query)

    def _search(self, query: str) -> list[IndexerQueryResult]:
        deadline = time.monotonic() + indexer_fanout_deadline_seconds()
        try:
            html, session, origin = self._fetch_search_page(query, deadline=deadline)
        except ExtCloudflareBlockedError as exc:
            # Expected while the bypass is off: a config state, not a crash.
            health.note_failure("challenge")
            log.warning("EXT search skipped (%s)", type(exc).__name__)
            return []
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            log.warning("EXT search failed (%s)", type(exc).__name__)
            return []

        try:
            return self._results_from_page(
                html, session, origin, query, deadline=deadline
            )
        finally:
            _close_session(session)

    def _results_from_page(
        self,
        html: str,
        session: Any,  # noqa: ANN401
        origin: str,
        query: str,
        *,
        deadline: float | None = None,
    ) -> list[IndexerQueryResult]:
        tree = LexborHTMLParser(html)
        csrf_meta = tree.css_first('meta[name="csrf-token"]')
        csrf = csrf_meta.attributes.get("content", "") if csrf_meta else ""
        token_match = self._TOKEN_RE.search(html)
        if not csrf or not token_match:
            health.note_failure("drift")
            log.warning("EXT search response did not contain session tokens")
            return []
        page_token = token_match.group(1)

        parsed_rows: list[_ExtRow] = []
        for row in tree.css("table.search-table tbody tr")[:15]:
            try:
                parsed = self._parse_row(row)
                if parsed is not None:
                    parsed_rows.append(parsed)
            except (
                ValueError,
                TypeError,
                IndexError,
                KeyError,
                OverflowError,
                AttributeError,
            ):
                log.debug("Failed to parse EXT result")

        # curl_cffi sessions (CloudflareSession) are not thread-safe; only the
        # plain httpx2 client may be used from several threads.
        workers = _DETAIL_FETCH_WORKERS if isinstance(session, httpx2.Client) else 1
        magnets = self._map_bounded(
            lambda row: self._fetch_magnet(
                session,
                origin,
                row["torrent_id"],
                csrf,
                page_token,
                deadline=deadline,
            ),
            parsed_rows,
            max_workers=workers,
        )
        results: list[IndexerQueryResult] = []
        for parsed, magnet in zip(parsed_rows, magnets, strict=True):
            if not magnet:
                continue
            results.append(
                IndexerQueryResult(
                    title=parsed["title"],
                    download_url=magnet,
                    seeders=parsed["seeders"],
                    flags=[],
                    size=parsed["size"],
                    usenet=False,
                    age=parsed["age"],
                    indexer=self.name,
                )
            )

        log.info("EXT returned %s results", len(results))
        return results

    def _bypass_available(self) -> bool:
        return self.bypass is not None and self.bypass.config.enabled

    def _build_plain_session(self) -> httpx2.Client:
        timeout = httpx2.Timeout(float(self.timeout), connect=10.0)
        transport = httpx2.HTTPTransport(local_address="0.0.0.0", retries=1)  # noqa: S104
        return httpx2.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": _DEFAULT_USER_AGENT},
            transport=transport,
        )

    def _build_cf_session(self) -> CloudflareSession:
        return CloudflareSession(bypass=self.bypass)

    def _is_challenge(self, response: object) -> bool:
        from miramedia.cloudflare.challenge import is_cloudflare_challenge

        return is_cloudflare_challenge(cast(Any, response))

    def _request_search(
        self,
        session: Any,  # noqa: ANN401
        origin: str,
        query: str,
        *,
        deadline: float | None = None,
    ) -> tuple[str, str] | None:
        """Return ``(html, final_origin)``, or ``None`` on a Cloudflare challenge."""
        url = f"{origin}/browse/"
        if isinstance(session, httpx2.Client):
            response = bounded_request(
                session,
                url,
                params={"q": query},
                timeout=self._timeout_within(deadline),
                deadline=deadline,
                validate_redirect=self._require_tracker_origin,
            )
        else:
            response = session.get(
                url,
                params={"q": query},
                headers={"Referer": f"{origin}/"},
                timeout=self._timeout_within(deadline),
            )
        if health.current() is not None and health.note_response(response):
            if health.stopped():
                return None
        if self._is_challenge(response):
            return None
        status = getattr(response, "status_code", 200)
        if status >= 400:
            msg = f"EXT {origin} returned HTTP {status}"
            raise RuntimeError(msg)
        raise_for_status = getattr(response, "raise_for_status", None)
        if callable(raise_for_status):
            raise_for_status()
        final_origin = response_origin(response, origin)
        self._require_tracker_origin(final_origin, url)
        health.validate(self.name, response.text)
        if not LexborHTMLParser(response.text).css("table.search-table"):
            msg = "EXT response contained no result rows"
            raise RuntimeError(msg)
        return response.text, final_origin

    def _solve_and_retry(
        self,
        session: Any,  # noqa: ANN401
        origin: str,
        query: str,
        *,
        deadline: float | None = None,
    ) -> tuple[str, str] | None:
        if self.bypass is None:
            return None
        solved = self.bypass.solve(
            f"{origin}/browse/?{urlencode({'q': query})}",
            timeout=None if deadline is None else _remaining(deadline),
        )
        result = self._request_search(session, origin, query, deadline=deadline)
        if result is not None:
            return result
        if (
            solved
            and solved.html
            and LexborHTMLParser(solved.html).css("table.search-table")
        ):
            if solved.final_url:
                self._require_tracker_origin(solved.final_url, origin)
            return solved.html, origin
        return None

    def _fetch_search_page(
        self, query: str, *, deadline: float | None = None
    ) -> tuple[str, Any, str]:
        last_error: Exception | None = None
        challenge_origins: list[str] = []
        plain = self._build_plain_session()
        try:
            for origin in self._ordered_mirrors():
                if health.stopped():
                    break
                try:
                    result = self._request_search(
                        plain, origin, query, deadline=deadline
                    )
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    health.note_exception(exc)
                    log.debug("EXT mirror failed (%s)", type(exc).__name__)
                    self._mirror_failed(origin)
                    continue
                if result is None:
                    challenge_origins.append(origin)
                    continue
                html, final_origin = result
                self._mirror_succeeded(origin)
                return html, plain, final_origin
        except Exception:
            _close_session(plain)
            raise

        _close_session(plain)

        if self._bypass_available() and not health.stopped():
            for origin in challenge_origins:
                session = self._build_cf_session()
                try:
                    result = self._request_search(
                        session, origin, query, deadline=deadline
                    )
                    if result is None:
                        result = self._solve_and_retry(
                            session, origin, query, deadline=deadline
                        )
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    log.debug("EXT mirror failed (%s)", type(exc).__name__)
                    self._mirror_failed(origin)
                    _close_session(session)
                    continue
                if result is None:
                    last_error = RuntimeError(
                        "browser session could not be established"
                    )
                    self._mirror_failed(origin)
                    _close_session(session)
                    continue
                html, final_origin = result
                self._mirror_succeeded(origin)
                return html, session, final_origin

        if last_error is not None:
            raise last_error
        # The mirror list is never empty, so no error means every mirror
        # challenged and the bypass was not available to solve it.
        msg = (
            f"EXT is behind Cloudflare on every mirror ({', '.join(challenge_origins)}) "
            "and the Cloudflare bypass is disabled. Enable it in System Settings."
        )
        raise ExtCloudflareBlockedError(msg)

    def _fetch_magnet(
        self,
        session: Any,  # noqa: ANN401
        origin: str,
        torrent_id: int,
        csrf: str,
        page_token: str,
        *,
        deadline: float | None = None,
    ) -> str | None:
        timestamp = int(time.time())
        signature = hashlib.sha256(
            f"{torrent_id}|{timestamp}|{page_token}".encode()
        ).hexdigest()
        # Session credentials belong only to the page origin, even if a
        # redirect points at a different configured mirror.
        if health.stopped():
            return None
        url = f"{origin}/ajax/getSearchMagnet.php"
        data = {
            "torrent_id": str(torrent_id),
            "hash": "",
            "name": "",
            "timestamp": str(timestamp),
            "hmac": signature,
            "sessid": csrf,
        }
        headers = {
            "Referer": f"{origin}/browse/",
            "X-CSRF-Token": csrf,
            "X-Requested-With": "XMLHttpRequest",
        }
        timeout = self._timeout_within(deadline)
        if isinstance(session, httpx2.Client):
            response = bounded_request(
                session,
                url,
                headers=headers,
                data=data,
                timeout=timeout,
                deadline=deadline,
            )
        else:
            response = session.post(
                url, data=data, headers=headers, timeout=timeout, allow_redirects=False
            )
        if reason := health.note_response(response):
            raise InvalidResponseError(reason)
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise InvalidResponseError(reason="too_large")
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            return None
        magnet = payload.get("url") if payload.get("success") else None
        return (
            magnet
            if isinstance(magnet, str) and magnet.startswith("magnet:?")
            else None
        )

    def _timeout_within(self, deadline: float | None) -> float:
        """Per-request timeout, clamped to what is left of the search budget."""
        if deadline is None:
            return float(self.timeout)
        return min(float(self.timeout), _remaining(deadline))

    def _parse_row(
        self, row: LexborNode, *, now: datetime | None = None
    ) -> _ExtRow | None:
        title_link = row.css_first("a.torrent-title-link")
        magnet_link = row.css_first("a.search-magnet-btn[data-id]")
        if title_link is None or magnet_link is None:
            return None
        title = parse_ext_title(title_link)
        try:
            torrent_id = int(magnet_link.attributes.get("data-id") or "")
        except ValueError:
            return None
        if not title or torrent_id <= 0:
            return None

        cells: dict[str, LexborNode] = {}
        for wrapper in row.css("div.add-block-wrapper"):
            label = wrapper.css_first("span.add-block")
            spans = wrapper.css("span")
            if label is not None and len(spans) > 1:
                cells[label.text(strip=True).lower()] = spans[-1]

        seeders = (
            parse_seeders(cells["seeds"].text(strip=True)) if "seeds" in cells else None
        )
        size_text = cells["size"].text(strip=True) if "size" in cells else ""
        return {
            "torrent_id": torrent_id,
            "title": title,
            "seeders": seeders,
            "size": parse_size_to_bytes(size_text),
            "age": parse_ext_age_days(cells.get("age"), now=now),
        }
