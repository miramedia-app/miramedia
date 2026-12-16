from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from miramedia.encode.schemas import EncodeJobRead, EncodeStatus


def test_encode_status_route_returns_snapshot(
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.auth.users import current_superuser
    from miramedia.database import get_session
    from miramedia.encode.dependencies import get_encode_service
    from miramedia.main import app

    async def session():
        yield None

    async def superuser():
        user = MagicMock()
        user.id = uuid.uuid4()
        user.is_superuser = True
        return user

    snapshot = EncodeStatus(
        enabled=False,
        paused=False,
        in_window=True,
        ffmpeg_available=False,
        backend=None,
        running=0,
        pending=0,
        max_concurrent=1,
        running_jobs=[],
        failed_last=[],
        bytes_reclaimed=0,
    )
    service = MagicMock()
    service.status = AsyncMock(return_value=snapshot)
    override_dependency(get_session, session)
    override_dependency(current_superuser, superuser)
    override_dependency(get_encode_service, lambda: service)
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/v1/encode/status")
    with patch(
        "miramedia.scheduler.scan_encode_queue_task.enqueue", new_callable=AsyncMock
    ):
        scan_response = client.post("/api/v1/encode/scan")
    client.close()
    assert response.status_code == 200
    assert response.json()["enabled"] is False
    assert response.json()["backend"] is None
    assert scan_response.status_code == 202


def test_retry_returns_conflict_when_another_job_owns_the_file() -> None:
    from fastapi import HTTPException

    from miramedia.encode.router import retry_encode_job

    job_id = uuid.uuid4()
    row = MagicMock(status="failed", kind="movie", file_id=uuid.uuid4())
    service = MagicMock()
    service.retry = AsyncMock(return_value=False)
    service.get_job = AsyncMock(return_value=row)
    service.has_active_file = AsyncMock(return_value=True)

    with pytest.raises(HTTPException) as error:
        asyncio.run(retry_encode_job(job_id, service))

    assert error.value.status_code == 409


@contextmanager
def _jobs_client(
    override_dependency: Callable[[Callable, object], None],
    rows: list[object] | None = None,
    total: int = 0,
) -> Iterator[tuple[TestClient, MagicMock]]:
    from miramedia.auth.users import current_superuser
    from miramedia.database import get_session
    from miramedia.encode.dependencies import get_encode_service
    from miramedia.main import app

    async def session():
        yield None

    async def superuser():
        user = MagicMock()
        user.id = uuid.uuid4()
        user.is_superuser = True
        return user

    service = MagicMock()
    service.list_jobs = AsyncMock(return_value=(rows or [], total))
    service.job_titles = AsyncMock(return_value={})
    override_dependency(get_session, session)
    override_dependency(current_superuser, superuser)
    override_dependency(get_encode_service, lambda: service)
    client = TestClient(app, raise_server_exceptions=False)
    try:
        yield client, service
    finally:
        client.close()


def _job_row() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        kind="movie",
        file_id=uuid.uuid4(),
        status="completed",
        executor="native",
        progress_pct=100.0,
        fps=None,
        speed=None,
        eta_seconds=None,
        source_size_bytes=10,
        output_size_bytes=4,
        error=None,
        created_at=datetime(2026, 10, 2, tzinfo=UTC),
        started_at=None,
        finished_at=None,
    )


def test_list_jobs_keeps_single_status_and_unfiltered_calls(
    override_dependency: Callable[[Callable, object], None],
) -> None:
    with _jobs_client(override_dependency) as (client, service):
        unfiltered = client.get("/api/v1/encode/jobs")
        pending = client.get(
            "/api/v1/encode/jobs",
            params={"status": "pending", "offset": 10, "limit": 25},
        )

    assert unfiltered.status_code == 200
    assert pending.status_code == 200
    assert service.list_jobs.await_args_list[0].kwargs == {
        "status": None,
        "statuses": None,
        "offset": 0,
        "limit": 50,
    }
    assert service.list_jobs.await_args_list[1].kwargs == {
        "status": "pending",
        "statuses": None,
        "offset": 10,
        "limit": 25,
    }


@pytest.mark.parametrize(
    ("group", "statuses"),
    [
        ("active", ("pending", "running")),
        ("history", ("completed", "failed", "cancelled")),
    ],
)
def test_list_jobs_group_uses_fixed_status_set(
    override_dependency: Callable[[Callable, object], None],
    group: str,
    statuses: tuple[str, ...],
) -> None:
    row = _job_row()
    with _jobs_client(override_dependency, rows=[row], total=1) as (client, service):
        response = client.get(
            "/api/v1/encode/jobs",
            params={"group": group, "offset": 4950, "limit": 50},
        )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "total", "offset", "limit"}
    assert set(body["items"][0]) == set(EncodeJobRead.model_fields)
    assert body["total"] == 1
    assert body["offset"] == 4950
    assert body["limit"] == 50
    service.list_jobs.assert_awaited_once_with(
        status=None,
        statuses=statuses,
        offset=4950,
        limit=50,
    )


def test_list_jobs_rejects_status_and_group_together(
    override_dependency: Callable[[Callable, object], None],
) -> None:
    with _jobs_client(override_dependency) as (client, service):
        response = client.get(
            "/api/v1/encode/jobs", params={"status": "pending", "group": "active"}
        )
        blank = client.get(
            "/api/v1/encode/jobs", params={"status": "", "group": "history"}
        )

    assert response.status_code == 422
    assert response.json()["detail"] == "Specify status or group, not both"
    assert blank.status_code == 200
    service.list_jobs.assert_awaited_once_with(
        status=None,
        statuses=("completed", "failed", "cancelled"),
        offset=0,
        limit=50,
    )


@pytest.mark.parametrize(
    "params",
    [
        {"group": "queued"},
        {"status": "queued"},
        {"offset": -1},
        {"limit": 0},
        {"limit": 201},
    ],
)
def test_list_jobs_rejects_invalid_filters_and_page_bounds(
    override_dependency: Callable[[Callable, object], None],
    params: dict[str, object],
) -> None:
    with _jobs_client(override_dependency) as (client, service):
        response = client.get("/api/v1/encode/jobs", params=params)

    assert response.status_code == 422
    service.list_jobs.assert_not_awaited()


def test_list_jobs_returns_the_library_title_of_each_job(
    override_dependency: Callable[[Callable, object], None],
) -> None:
    from miramedia.encode.repository import episode_title, movie_title

    titled, untitled = _job_row(), _job_row()
    titled.kind = "episode"
    with _jobs_client(override_dependency, rows=[titled, untitled], total=2) as (
        client,
        service,
    ):
        service.job_titles = AsyncMock(
            return_value={("episode", titled.file_id): episode_title("Severance", 2, 3)}
        )
        response = client.get("/api/v1/encode/jobs")
    assert response.status_code == 200
    assert [item["title"] for item in response.json()["items"]] == [
        "Severance S02E03",
        None,
    ]
    assert movie_title("Heat", 1995) == "Heat (1995)"
    assert movie_title("Heat", None) == "Heat"
