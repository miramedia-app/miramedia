"""Regression tests for request field forwarding and text limits."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, Callable
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from miramedia.requests.backends.composite import CompositeRequestProvider
from miramedia.requests.backends.native import NativeRequestProvider
from miramedia.requests.schemas import (
    MediaRequest,
    MediaRequestId,
    MediaRequestUpdate,
    MediaType,
    RequestSource,
    RequestStatus,
)
from miramedia.requests.service import RequestService
from tests.fakes.repositories import FakeRequestRepository
from tests.fakes.services import run_async

_USER_ID = UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_DECIDED_BY = UUID("11111111-2222-3333-4444-555555555555")


def _seed_request() -> tuple[FakeRequestRepository, MediaRequest]:
    repo = FakeRequestRepository()
    request = MediaRequest(
        id=MediaRequestId(uuid.uuid4()),
        media_type=MediaType.movie,
        title="Test Movie",
        external_id="tt1234567",
        status=RequestStatus.pending,
        wanted_quality=1080,
        note="initial note",
        requested_by_id=_USER_ID,
        decided_by_id=_DECIDED_BY,
        source=RequestSource.native,
        seerr_request_id=42,
        seerr_media_id=99,
    )
    repo.seed(request)
    return repo, request


_UPDATE_CASES: list[tuple[dict[str, Any], int | None, str | None]] = [
    ({}, 1080, "initial note"),
    ({"wanted_quality": 720}, 720, "initial note"),
    ({"note": "updated note"}, 1080, "updated note"),
    ({"wanted_quality": None}, None, "initial note"),
    ({"note": None}, 1080, None),
    ({"wanted_quality": None, "note": None}, None, None),
    ({"wanted_quality": 2160, "note": "4k please"}, 2160, "4k please"),
    ({"note": ""}, 1080, ""),
]


@pytest.mark.parametrize("use_composite", [False, True], ids=["native", "composite"])
@pytest.mark.parametrize(
    ("payload", "expected_quality", "expected_note"),
    _UPDATE_CASES,
    ids=[
        "omit_both",
        "change_quality_only",
        "change_note_only",
        "clear_quality",
        "clear_note",
        "clear_both",
        "replace_both",
        "empty_string_note",
    ],
)
def test_update_fields_preserves_omission_and_clears_null(
    use_composite: bool,
    payload: dict[str, Any],
    expected_quality: int | None,
    expected_note: str | None,
) -> None:
    repo, request = _seed_request()
    before = request.model_copy(deep=True)
    native = NativeRequestProvider(repo)  # type: ignore[arg-type]
    provider: NativeRequestProvider | CompositeRequestProvider = (
        CompositeRequestProvider(native, repo, None)  # type: ignore[arg-type]
        if use_composite
        else native
    )

    data = MediaRequestUpdate.model_validate(payload)
    updated = run_async(provider.update_request(request.id, data, _USER_ID))
    stored = repo.by_id[request.id]

    assert updated.wanted_quality == expected_quality
    assert updated.note == expected_note
    assert stored.wanted_quality == expected_quality
    assert stored.note == expected_note

    for row in (updated, stored):
        assert row.id == before.id
        assert row.status == before.status
        assert row.requested_by_id == before.requested_by_id
        assert row.decided_by_id == before.decided_by_id
        assert row.seerr_request_id == before.seerr_request_id
        assert row.seerr_media_id == before.seerr_media_id
        assert row.title == before.title
        assert row.media_type == before.media_type


@pytest.fixture
def client(
    override_dependency: Callable[[Callable, object], None],
) -> tuple[TestClient, MediaRequest]:
    from miramedia.auth.users import current_active_user
    from miramedia.database import get_session
    from miramedia.main import app
    from miramedia.requests.dependencies import (
        get_request_service,
        require_requests_enabled,
    )

    repo, request = _seed_request()
    service = RequestService(NativeRequestProvider(repo))  # type: ignore[arg-type]

    async def _no_session() -> AsyncGenerator[None]:
        yield None

    override_dependency(get_session, _no_session)
    override_dependency(require_requests_enabled, lambda: None)
    override_dependency(get_request_service, lambda: service)
    override_dependency(
        current_active_user, lambda: MagicMock(id=_USER_ID, is_superuser=False)
    )
    return TestClient(app), request


_TEXT_LIMITS = {
    "title": 1000,
    "external_id": 255,
    "imdb_id": 255,
    "metadata_provider": 255,
    "note": 5000,
}


@pytest.mark.parametrize(("field", "limit"), _TEXT_LIMITS.items())
def test_create_request_limits_text_length(
    client: tuple[TestClient, MediaRequest], field: str, limit: int
) -> None:
    http, _request = client
    body = {
        "media_type": "movie",
        "title": "The Circus",
        "external_id": "tt0018773",
        "imdb_id": "tt0018773",
    }

    longest = http.post("/api/v1/requests", json={**body, field: "x" * limit})
    too_long = http.post("/api/v1/requests", json={**body, field: "x" * (limit + 1)})

    assert longest.status_code == 201, longest.text
    assert longest.json()[field] == "x" * limit
    assert too_long.status_code == 422
    assert too_long.json()["detail"][0]["loc"] == ["body", field]


def test_update_request_limits_note_length(
    client: tuple[TestClient, MediaRequest],
) -> None:
    http, request = client
    url = f"/api/v1/requests/{request.id}"

    longest = http.put(url, json={"note": "x" * 5000})
    too_long = http.put(url, json={"note": "x" * 5001})

    assert longest.status_code == 200, longest.text
    assert too_long.status_code == 422
    assert http.get(url).json()["note"] == "x" * 5000
