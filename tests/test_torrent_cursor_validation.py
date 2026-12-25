"""Regression tests for torrent pagination cursor shape validation."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Callable
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from miramedia.pagination import (
    decode_cursor,
    encode_cursor,
    parse_datetime,
    parse_uuid,
)
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.service import TorrentService

TORRENTS_LIST = "/api/v1/torrents"
INVALID_CURSOR_MSG = "Invalid torrent pagination cursor"


def _cursor_from_json(value: object) -> str:
    raw = json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


@pytest.mark.parametrize(
    "payload",
    [
        None,
        True,
        False,
        1,
        1.5,
        "plain-string",
        [],
        ["a"],
        {},
    ],
    ids=[
        "json-null",
        "bool-true",
        "bool-false",
        "number-int",
        "number-float",
        "string",
        "empty-array",
        "nonempty-array",
        "empty-object",
    ],
)
def test_decode_cursor_rejects_non_object_shapes(payload: object) -> None:
    if payload == {}:
        assert decode_cursor(_cursor_from_json(payload)) == {}
        return
    assert decode_cursor(_cursor_from_json(payload)) is None


@pytest.mark.parametrize(
    "field_value",
    [1, True, [], {}],
)
def test_parse_datetime_rejects_non_string(field_value: object) -> None:
    assert parse_datetime(field_value) is None  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "field_value",
    [1, True, [], {}],
)
def test_parse_uuid_rejects_non_string(field_value: object) -> None:
    assert parse_uuid(field_value) is None  # type: ignore[arg-type]


def test_parse_datetime_accepts_offset_aware_iso() -> None:
    value = "2026-01-15T12:00:00+00:00"
    parsed = parse_datetime(value)
    assert parsed == datetime.fromisoformat(value)
    assert parsed is not None
    assert parsed.tzinfo is not None


def test_valid_cursor_roundtrip_offset_aware() -> None:
    torrent_id = uuid4()
    payload = {
        "id": str(torrent_id),
        "created_at": datetime(2026, 1, 15, 12, 0, tzinfo=UTC).isoformat(),
    }
    cursor = encode_cursor(payload)
    decoded = decode_cursor(cursor)
    assert decoded == payload
    assert parse_datetime(decoded["created_at"]) is not None
    assert parse_uuid(decoded["id"]) == torrent_id


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(
            {"id": 1, "created_at": "2026-01-15T12:00:00"},
            id="numeric-id",
        ),
        pytest.param(
            {"id": str(uuid4()), "created_at": 123},
            id="numeric-created-at",
        ),
        pytest.param(
            {"id": str(uuid4()), "created_at": []},
            id="array-created-at",
        ),
        pytest.param(
            {"id": [], "created_at": "2026-01-15T12:00:00"},
            id="array-id",
        ),
    ],
)
def test_repository_invalid_cursor_raises_before_db(
    payload: dict[str, object],
) -> None:
    db = MagicMock()
    db.scalar = AsyncMock()
    db.execute = AsyncMock()
    repo = TorrentRepository(db)
    cursor = _cursor_from_json(payload)

    with pytest.raises(ValueError, match=INVALID_CURSOR_MSG):
        asyncio.run(repo.get_torrents_paginated(offset=0, limit=10, cursor=cursor))

    db.scalar.assert_not_awaited()
    db.execute.assert_not_awaited()


@pytest.mark.parametrize(
    "payload",
    [
        None,
        True,
        [],
        "scalar",
        {},
        {"id": 1, "created_at": "2026-01-15T12:00:00"},
    ],
    ids=["null", "bool", "array", "string", "empty-object", "wrong-types"],
)
def test_repository_non_dict_or_invalid_fields_no_db(
    payload: object,
) -> None:
    db = MagicMock()
    db.scalar = AsyncMock()
    db.execute = AsyncMock()
    repo = TorrentRepository(db)
    cursor = _cursor_from_json(payload)

    with pytest.raises(ValueError, match=INVALID_CURSOR_MSG):
        asyncio.run(repo.get_torrents_paginated(offset=0, limit=10, cursor=cursor))

    db.scalar.assert_not_awaited()
    db.execute.assert_not_awaited()


@pytest.fixture
def torrent_list_client(
    override_dependency: Callable[[Callable, object], None],
) -> tuple[TestClient, MagicMock]:
    from miramedia.auth.users import current_active_user
    from miramedia.database import get_session
    from miramedia.main import app
    from miramedia.torrents.dependencies import get_torrent_service

    db = MagicMock()
    db.scalar = AsyncMock()
    db.execute = AsyncMock()

    async def stub_session():
        yield db

    async def active_user():
        return object()

    repo = TorrentRepository(db)
    service = TorrentService(torrent_repository=repo)  # type: ignore[arg-type]

    override_dependency(get_session, stub_session)
    override_dependency(current_active_user, active_user)
    override_dependency(get_torrent_service, lambda: service)

    return TestClient(app, raise_server_exceptions=False), db


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {"id": 1, "created_at": "2026-01-15T12:00:00"},
    ],
    ids=["json-null", "array", "wrong-field-types"],
)
def test_list_torrents_invalid_cursor_returns_400_before_db(
    torrent_list_client: tuple[TestClient, MagicMock],
    payload: object,
) -> None:
    client, db = torrent_list_client
    cursor = _cursor_from_json(payload)
    response = client.get(TORRENTS_LIST, params={"limit": 10, "cursor": cursor})
    assert response.status_code == 400
    assert response.json()["detail"] == INVALID_CURSOR_MSG
    db.scalar.assert_not_awaited()
    db.execute.assert_not_awaited()


def test_list_torrents_offset_path_without_cursor(
    torrent_list_client: tuple[TestClient, MagicMock],
) -> None:
    client, db = torrent_list_client
    db.scalar = AsyncMock(return_value=0)
    db.execute = AsyncMock(
        return_value=MagicMock(scalars=MagicMock(return_value=MagicMock(all=list)))
    )
    response = client.get(
        TORRENTS_LIST, params={"limit": 10, "offset": 0, "live": "false"}
    )
    assert response.status_code == 200
    db.scalar.assert_awaited()
    db.execute.assert_awaited()


def test_list_torrents_valid_cursor_returns_200(
    torrent_list_client: tuple[TestClient, MagicMock],
) -> None:
    client, db = torrent_list_client
    cursor = encode_cursor({"id": str(uuid4()), "created_at": "2026-01-15T12:00:00"})
    db.scalar = AsyncMock(return_value=0)
    db.execute = AsyncMock(
        return_value=MagicMock(scalars=MagicMock(return_value=MagicMock(all=list)))
    )
    response = client.get(
        TORRENTS_LIST,
        params={"limit": 10, "cursor": cursor, "live": "false"},
    )
    assert response.status_code == 200
    db.scalar.assert_awaited()
    db.execute.assert_awaited()


def test_list_torrents_service_runtime_error_is_not_400(
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.auth.users import current_active_user
    from miramedia.database import get_session
    from miramedia.main import app
    from miramedia.torrents.dependencies import get_torrent_service

    class BrokenTorrentService:
        async def get_paginated_torrents_with_context(
            self, **_kwargs: object
        ) -> object:
            msg = "database unavailable"
            raise RuntimeError(msg)

    async def stub_session():
        yield MagicMock()

    async def active_user():
        return object()

    override_dependency(get_session, stub_session)
    override_dependency(current_active_user, active_user)
    override_dependency(get_torrent_service, lambda: BrokenTorrentService())

    client = TestClient(app, raise_server_exceptions=False)
    cursor = encode_cursor({"id": str(uuid4()), "created_at": "2026-01-15T12:00:00"})
    response = client.get(TORRENTS_LIST, params={"limit": 10, "cursor": cursor})
    assert response.status_code == 500


@pytest.mark.parametrize(
    "query",
    ["status=abc", "status=9", "quality=9", "sort=size", f"q={'a' * 201}", "limit=501"],
)
def test_list_refuses_an_unknown_filter(
    torrent_list_client: tuple[TestClient, MagicMock], query: str
) -> None:
    client, _ = torrent_list_client
    assert client.get(f"{TORRENTS_LIST}?{query}").status_code == 422
