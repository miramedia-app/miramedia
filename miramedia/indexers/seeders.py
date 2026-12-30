"""Normalize swarm counts for indexer results and PostgreSQL ``INTEGER`` columns."""

from __future__ import annotations

import math

_MAX_POSTGRES_INT = 2_147_483_647


def parse_seeders(value: object) -> int | None:
    """Return a non-negative seeder count, or ``None`` when unknown.

    Negative, boolean, absent, and unparseable values map to ``None``.
    Values above PostgreSQL ``int4`` max are clamped.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        if value < 0:
            return None
        return min(value, _MAX_POSTGRES_INT)
    if isinstance(value, float):
        if not math.isfinite(value) or value < 0:
            return None
        return min(int(value), _MAX_POSTGRES_INT)
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            parsed = int(text)
        except ValueError:
            return None
        if parsed < 0:
            return None
        return min(parsed, _MAX_POSTGRES_INT)
    return None
