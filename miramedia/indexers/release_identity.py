"""Request-scoped release identity. No network, metadata fetch or magnet synthesis."""

from __future__ import annotations

import base64
import hmac
import json
import re
import time
from typing import TYPE_CHECKING, TypeGuard
from urllib.parse import parse_qsl
from uuid import UUID, uuid4

import libtorrent

if TYPE_CHECKING:
    from miramedia.indexers.schemas import IndexerQueryResult

_MAX_MAGNET = 16_384
_MAX_FIELDS = 128
_GROUP_SECONDS = 15 * 60


def usable_title(value: object) -> TypeGuard[str]:
    # NUL is invalid in PostgreSQL text. Lone surrogates cannot form a UTF-8 URI.
    return (
        isinstance(value, str)
        and 0 < len(value) <= 1024
        and bool(value.strip())
        and not re.search(r"[\x00\ud800-\udfff]", value)
    )


def canonical_btih(value: object) -> str | None:
    """Normalize the complete, bare v1 hash or refuse the placeholder."""
    if not isinstance(value, str):
        return None
    if re.fullmatch(r"[A-Fa-f0-9]{40}", value):
        normalized = value.lower()
    elif re.fullmatch(r"[A-Za-z2-7]{32}", value):
        normalized = base64.b32decode(value, casefold=True).hex()
    else:
        return None
    return normalized if normalized != "0" * 40 else None


def public_btih(url: str) -> str | None:
    """A single unambiguous v1 hash on which the URI and libtorrent agree."""
    if not url.startswith("magnet:?") or len(url) > _MAX_MAGNET or "\0" in url:
        return None
    try:
        fields = parse_qsl(
            url.partition("?")[2].partition("#")[0],
            max_num_fields=_MAX_FIELDS,
            keep_blank_values=True,
            errors="strict",
        )
        candidate = None
        for key, value in fields:
            if key.lower() != "xt" or not value.lower().startswith("urn:btih:"):
                continue
            normalized = canonical_btih(value[9:])
            if normalized is None:
                return None
            if candidate is not None and candidate != normalized:
                return None
            candidate = normalized
        if not candidate:
            return None
        params = libtorrent.parse_magnet_uri(url)
        if params.info_hashes.has_v1() and str(params.info_hash).lower() == candidate:
            return candidate
    except (ValueError, RuntimeError, OverflowError):
        return None
    return None


def deny_key(result: IndexerQueryResult) -> str | None:
    """Use the same deny-list identity in live searches and download screening."""
    if result.usenet:
        from miramedia.torrents.parsing import usenet_release_key

        return usenet_release_key(result.title, result.size)
    return public_btih(result.download_url)


def _url_key(result: IndexerQueryResult) -> tuple:
    """Unknown payloads may only match an exact URL at the same source."""
    if not result.download_url or (
        result.source_site_id is None and result.source_backend in (None, "native")
    ):
        return ("result", result.id)
    source = result.source_site_id or (result.source_backend, result.indexer)
    return ("url", result.usenet, source, result.download_url)


def dedupe_variants(results: list[IndexerQueryResult]) -> list[IndexerQueryResult]:
    """Keep different labels and eligibility until each candidate is scored."""
    by_key: dict[tuple, IndexerQueryResult] = {}
    for result in results:
        if release_key(result) is None:
            continue
        key = (
            _url_key(result),
            result.title,
            result.size,
            tuple(result.flags),
            result.id_matched,
            result.age,
        )
        old = by_key.get(key)
        if old is None or (
            result.seeders is not None
            and (old.seeders is None or result.seeders > old.seeders)
        ):
            by_key[key] = result
    return list(by_key.values())


def release_key(result: IndexerQueryResult) -> tuple | None:
    """An unresolved HTTP URL can be inspected later. A broken magnet cannot."""
    url = result.download_url
    if url.lstrip()[:7].casefold() == "magnet:":
        if result.usenet or not (value := public_btih(url)):
            return None
        return ("btih", value)
    return _url_key(result)


def _preferred(candidate: IndexerQueryResult, current: IndexerQueryResult) -> bool:
    from miramedia.torrents.parsing import is_malware_release_title

    # A manual title override may expose a flagged candidate. It must never
    # hide a safe label for the same payload, regardless of its quality.
    flagged = is_malware_release_title(candidate.title)
    if flagged != is_malware_release_title(current.title):
        return not flagged
    if candidate > current:
        return True
    if candidate < current:
        return False

    def tie(item: IndexerQueryResult) -> tuple:
        return (
            item.seeders is None,
            item.source_priority,
            (item.indexer or "").casefold(),
            str(item.source_site_id or item.source_backend or ""),
            item.title,
            item.download_url,
            tuple(item.flags),
            item.id,
        )

    return tie(candidate) < tie(current)


def group_results(results: list[IndexerQueryResult]) -> list[IndexerQueryResult]:
    """Keep one complete eligible result per payload in the evaluated order."""
    winners: dict[tuple, IndexerQueryResult] = {}
    for result in results:
        key = release_key(result)
        if key is None:
            continue
        if key not in winners or _preferred(result, winners[key]):
            winners[key] = result
    return list(winners.values())


class ReleaseGroups:
    """Presentation identities live for one search, never across accounts."""

    def __init__(self) -> None:
        self._ids: dict[tuple, UUID] = {}
        self._winners: dict[tuple, IndexerQueryResult] = {}
        self._scope_key: bytes | None = None

    @classmethod
    def for_search(
        cls,
        *,
        search_scope: UUID | None,
        user_id: UUID,
        media_type: str,
        media_id: UUID,
    ) -> ReleaseGroups:
        """Give parallel requests in one dialog the same opaque presentation keys."""
        groups = cls()
        if search_scope is not None:
            from miramedia.config import MiraMediaConfig

            # A queued request can start across a clock boundary. A recent
            # UUIDv7 keeps its first period. Other nonces use server time.
            now = int(time.time())
            epoch = now // _GROUP_SECONDS
            if search_scope.version == 7:
                started = int.from_bytes(search_scope.bytes[:6]) // 1000
                if now - _GROUP_SECONDS < started <= now + 60:
                    epoch = started // _GROUP_SECONDS
            # The client cannot derive a group from a known hash or link it
            # to another account or title. No result address leaves the server.
            scope = f"miramedia:release-group:v1:{epoch}:{user_id}:{media_type}:{media_id}:{search_scope}"
            groups._scope_key = hmac.digest(
                MiraMediaConfig().auth.token_secret.encode(), scope.encode(), "sha256"
            )
        return groups

    def _group_id(self, key: tuple) -> UUID:
        if key not in self._ids:
            if self._scope_key is None:
                self._ids[key] = uuid4()
            else:
                encoded = json.dumps(key, default=str, separators=(",", ":")).encode()
                digest = hmac.digest(self._scope_key, encoded, "sha256")
                self._ids[key] = UUID(bytes=digest[:16], version=4)
        return self._ids[key]

    def preview_id(self, info_hash: str) -> UUID | None:
        key = ("btih", info_hash)
        if key in self._winners:
            return None
        return self._group_id(key)

    def update(self, results: list[IndexerQueryResult]) -> list[IndexerQueryResult]:
        changed: dict[tuple, IndexerQueryResult] = {}
        for result in results:
            key = release_key(result)
            if key is None:
                continue
            if key in self._winners and not _preferred(result, self._winners[key]):
                continue
            self._winners[key] = result
            changed[key] = result.model_copy(update={"group_id": self._group_id(key)})
        return list(changed.values())
