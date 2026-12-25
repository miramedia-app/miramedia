from __future__ import annotations

import base64
import json
from datetime import datetime
from uuid import UUID


def encode_cursor(payload: dict) -> str:
    raw = json.dumps(payload, default=str, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> dict | None:
    if not cursor:
        return None
    try:
        padded = cursor + ("=" * (-len(cursor) % 4))
        decoded = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(decoded, dict):
        return None
    return decoded


def parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def parse_uuid(value: str | None) -> UUID | None:
    if not value:
        return None
    if not isinstance(value, str):
        return None
    try:
        return UUID(value)
    except ValueError:
        return None
