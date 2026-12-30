"""HTTP polling for Torznab/Newznab recent-search feeds."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from urllib.parse import urljoin
from xml.etree.ElementTree import ParseError

import requests
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.config import MiraMediaConfig
from miramedia.feeds.envelope import FeedTorznabParser, envelope_from_result
from miramedia.feeds.schemas import FeedEnvelope
from miramedia.indexers import health
from miramedia.indexers.http_retry import same_origin
from miramedia.indexers.models import IndexerSite
from miramedia.indexers.schemas import IndexerSiteRead

log = logging.getLogger(__name__)

_FEED_RESULT_LIMIT = 500
_MAX_FEED_BYTES = 32 * 1024 * 1024
_MAX_FEED_SECONDS = 120.0
_PARSER = FeedTorznabParser()


@dataclass(frozen=True)
class FeedPollResult:
    envelopes: list[FeedEnvelope]
    http_error: str | None = None
    parse_error: str | None = None


class FeedRedirectRefusedError(requests.RequestException):
    """The feed redirected to another origin."""


class FeedTooLargeError(requests.RequestException):
    """The feed body is above the size limit."""


class _FeedSession(requests.Session):
    """Every redirect must stay on the exact original scheme, host and port."""

    def get_redirect_target(self, resp: requests.Response) -> str | None:
        target = super().get_redirect_target(resp)
        if target is None:
            return None
        # requests reads a redirect body in full, without a limit, unless closed.
        resp.close()
        try:
            same_origin(urljoin(resp.url, target), resp.url)
        except ValueError as exc:
            raise FeedRedirectRefusedError from exc
        if health.stopped():
            raise requests.Timeout
        return target


def _fetch(
    url: str,
    *,
    params: dict[str, str | int] | None = None,
    headers: dict[str, str] | None,
    timeout: int,
) -> tuple[int, bytes]:
    """Return the status, and the size-limited body of a 200 answer."""
    try:
        same_origin(url, url)
    except ValueError as exc:
        raise FeedRedirectRefusedError from exc
    if health.stopped():
        raise requests.Timeout
    deadline = time.monotonic() + _MAX_FEED_SECONDS
    with (
        _FeedSession() as session,
        session.get(
            url, params=params, headers=headers, timeout=timeout, stream=True
        ) as response,
    ):
        body = bytearray()
        if health.current() is not None:
            # Avoid reading an unbounded error body through Response.text.
            if response.status_code != 200:
                from types import SimpleNamespace

                health.note_response(
                    SimpleNamespace(
                        status_code=response.status_code,
                        headers=response.headers,
                        url=response.url,
                        text="",
                    )
                )
            elif health.note_response(response) == "challenge":
                return 403, b""
        if response.status_code == 200:
            for chunk in response.iter_content(chunk_size=1 << 16):
                body += chunk
                if len(body) > _MAX_FEED_BYTES:
                    raise FeedTooLargeError
                # ``timeout`` starts again with each part.
                if health.stopped() or time.monotonic() > deadline:
                    msg = "The feed took too long"
                    raise requests.Timeout(msg)
        return response.status_code, bytes(body)


class FeedPoller:
    def poll_jackett(self, indexer_key: str) -> FeedPollResult:
        cfg = MiraMediaConfig().indexers
        jackett = cfg.jackett
        url = f"{jackett.url.rstrip('/')}/api/v2.0/indexers/{indexer_key}/results/torznab/api"
        params = {
            "apikey": jackett.api_key,
            "t": "search",
            "extended": "1",
            "cat": "2000,5000",
            "limit": _FEED_RESULT_LIMIT,
        }
        return self._get_torznab(url, params, timeout=cfg.timeout_seconds)

    def poll_prowlarr(self, indexer_id: int) -> FeedPollResult:
        cfg = MiraMediaConfig().indexers
        prowlarr = cfg.prowlarr
        url = f"{prowlarr.url.rstrip('/')}/api/v1/indexer/{indexer_id}/newznab"
        headers = {"X-Api-Key": prowlarr.api_key}
        params = {
            "t": "search",
            "extended": "1",
            "cat": "2000,5000",
            "limit": _FEED_RESULT_LIMIT,
        }
        return self._get_newznab(
            url, params, headers=headers, timeout=cfg.timeout_seconds
        )

    def poll_native_site(self, site: IndexerSiteRead) -> FeedPollResult:
        """Read the newest releases of a built-in site that publishes a list."""
        from miramedia.indexers.backends.native import NativeIndexer

        if site.enabled is False:
            return FeedPollResult(envelopes=[])
        try:
            results = NativeIndexer([site]).sites[0].latest()
        except Exception as exc:  # noqa: BLE001
            health.note_exception(exc)
            return FeedPollResult(envelopes=[], http_error=type(exc).__name__)
        return FeedPollResult(
            envelopes=[envelope_from_result(result) for result in results]
        )

    def poll_torznab_site(self, site: IndexerSiteRead) -> FeedPollResult:
        if site.enabled is False:
            return FeedPollResult(envelopes=[])
        cfg = MiraMediaConfig().indexers
        cats = ",".join(
            cat
            for cat, supported in (
                (site.categories_movies, site.supports_movies),
                (site.categories_tv, site.supports_tv),
            )
            if supported and cat
        )
        params: dict[str, str | int] = {
            "t": "search",
            "extended": "1",
            "cat": cats,
            "limit": _FEED_RESULT_LIMIT,
        }
        if site.api_key:
            params["apikey"] = site.api_key
        return self._get_torznab(site.url, params, timeout=cfg.timeout_seconds)

    def _get_torznab(
        self, url: str, params: dict[str, str | int], timeout: int
    ) -> FeedPollResult:
        return self._get_newznab(url, params, headers=None, timeout=timeout)

    def _get_newznab(
        self,
        url: str,
        params: dict[str, str | int],
        headers: dict[str, str] | None,
        timeout: int,
    ) -> FeedPollResult:
        try:
            status, body = _fetch(url, params=params, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            if isinstance(exc, FeedRedirectRefusedError):
                health.note_failure("unsafe_redirect")
            elif isinstance(exc, FeedTooLargeError):
                health.note_failure("too_large")
            elif isinstance(exc, requests.Timeout):
                health.note_failure("timeout")
            else:
                health.note_failure("transport")
            return FeedPollResult(
                envelopes=[],
                http_error=f"{type(exc).__name__}",
            )
        if status != 200:
            return FeedPollResult(
                envelopes=[],
                http_error=f"HTTP {status}",
            )
        try:
            if health.current() is not None:
                health.validate("torznab", body.decode("utf-8-sig"))
            envelopes = _PARSER.process_feed_search_result(body)
        except (ParseError, ValueError) as exc:
            health.note_exception(exc)
            return FeedPollResult(
                envelopes=[],
                parse_error=type(exc).__name__,
            )
        return FeedPollResult(envelopes=envelopes)


def jackett_feed_indexer_keys() -> list[str]:
    indexers = MiraMediaConfig().indexers.jackett.indexers
    return [key for key in indexers if key and key.lower() != "all"]


def prowlarr_feed_indexer_ids() -> list[tuple[int, str]] | None:
    """Return the Prowlarr indexers, or ``None`` when Prowlarr did not answer."""
    cfg = MiraMediaConfig().indexers.prowlarr
    url = f"{cfg.url.rstrip('/')}/api/v1/indexer"
    headers = {"X-Api-Key": cfg.api_key}
    timeout = MiraMediaConfig().indexers.timeout_seconds
    try:
        status, body = _fetch(url, headers=headers, timeout=timeout)
        if status != 200:
            log.warning("Prowlarr indexer list failed: HTTP %s", status)
            return None
        indexers = json.loads(body)
        return [(int(i["id"]), i.get("name", str(i["id"]))) for i in indexers]
    except Exception as exc:  # noqa: BLE001
        # The message or traceback can hold the configured URL with its userinfo.
        log.warning("Prowlarr indexer list failed: %s", type(exc).__name__)
        return None


async def list_feed_sites(db: AsyncSession) -> list[IndexerSite]:
    """The enabled sites that can list their newest releases."""
    from miramedia.indexers.sites import get_preloaded_sites

    latest = [name for name, site in get_preloaded_sites().items() if site.has_latest]
    stmt = select(IndexerSite).where(
        IndexerSite.enabled.is_(True),
        or_(
            IndexerSite.site_type == "torznab",
            and_(IndexerSite.site_type == "native", IndexerSite.name.in_(latest)),
        ),
    )
    return list((await db.execute(stmt)).scalars().all())
