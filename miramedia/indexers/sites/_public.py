"""Input limits and normalized public magnet releases for native sites."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, NamedTuple

from miramedia.indexers.release_identity import canonical_btih, usable_title
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.indexers.seeders import parse_seeders
from miramedia.indexers.sites.base import build_magnet, parse_size_to_bytes

if TYPE_CHECKING:
    from miramedia.indexers.contracts import Missing

_MAX_BYTES = 2**63 - 1


def usable_query(query: str) -> bool:
    """A date or an episode suffix cannot make a short title safe to list."""
    terms = re.sub(
        r"\b(?:s\d{1,3}(?:e\d{1,4})?|e\d{1,4}|(?:19|20)\d{2})\b",
        "",
        query,
        flags=re.IGNORECASE,
    )
    return len(query) <= 256 and sum(c.isalnum() for c in terms) >= 3


def _row_list(payload: object, key: str, limit: int) -> list:
    rows = payload.get(key) if isinstance(payload, dict) else None
    if isinstance(rows, list):
        return rows[:limit]
    msg = "Invalid indexer response structure"
    raise ValueError(msg)


class PublicRows(NamedTuple):
    """Only counts and canonical missing fields enter a health report."""

    count: int
    accepted: list[dict]
    missing: set[Missing]

    def validated(self) -> list[dict]:
        if self.count and not self.accepted:
            msg = "Invalid indexer response rows"
            raise ValueError(msg)
        return self.accepted


def json_rows(
    payload: object, key: str, *, limit: int, required: tuple[str, ...] = ()
) -> list[dict]:
    """An existing, empty list is valid. A nonempty list needs a known row."""
    rows = _row_list(payload, key, limit)
    items = [
        row
        for row in rows
        if isinstance(row, dict) and all(field in row for field in required)
    ]
    return PublicRows(len(rows), items, set()).validated()


def byte_count(value: object) -> int | None:
    if isinstance(value, str):
        value = value.strip()
        if re.fullmatch(r"[0-9]{1,19}", value):
            value = int(value)
        elif re.fullmatch(
            r"[0-9]{1,19}(?:\.[0-9]+)?\s*[KMGT]i?B", value, re.IGNORECASE
        ):
            value = parse_size_to_bytes(value)
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 0 < value <= _MAX_BYTES
    ):
        return value
    return None


def optional_count(value: object) -> int:
    """Optional API byte sizes and millisecond timestamps fit a signed bigint."""
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value.strip()):
        value = int(value)
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 < value <= _MAX_BYTES
    ):
        return int(value)
    return 0


def public_rows(
    payload: object,
    key: str,
    *,
    limit: int,
    title: str,
    digest: str,
    size: str,
    valid_row: Callable[[dict], bool],
) -> PublicRows:
    """Count usable records before applying any media or query restrictions."""
    rows = _row_list(payload, key, limit)
    accepted = []
    missing: set[Missing] = set()
    for row in rows:
        if not isinstance(row, dict):
            missing.add("row")
            continue
        errors: set[Missing] = set()
        if not usable_title(row.get(title)):
            errors.add("title")
        if not canonical_btih(row.get(digest)):
            errors.add("hash")
        if not byte_count(row.get(size)):
            errors.add("size")
        if not valid_row(row):
            errors.add("row")
        if errors:
            missing.update(errors)
        else:
            accepted.append(row)
    return PublicRows(len(rows), accepted, missing)


def public_release(
    site: str,
    *,
    title: object,
    digest: object,
    size: object,
    seeders: object = None,
    age: int | None = None,
) -> IndexerQueryResult | None:
    if not usable_title(title):
        return None
    normalized = canonical_btih(digest)
    length = byte_count(size)
    if not normalized or not length:
        return None
    title = title.strip()
    return IndexerQueryResult(
        title=title,
        download_url=build_magnet(normalized, title),
        indexer=site,
        usenet=False,
        size=length,
        seeders=parse_seeders(seeders),
        age=age,
        flags=[],
    )


def imdb_number(value: object) -> str | None:
    if not isinstance(value, str | int):
        return None
    match = re.fullmatch(r"(?:tt)?([0-9]{1,10})", str(value), re.IGNORECASE)
    return match[1].zfill(7) if match and int(match[1]) else None
