from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient


def test_preview_requires_superuser(monkeypatch) -> None:
    from fastapi import HTTPException

    import miramedia.logging as mm_logging
    from miramedia.auth.users import current_superuser

    monkeypatch.setattr(mm_logging, "setup_logging", lambda: None)
    from miramedia.main import app

    prior = dict(app.dependency_overrides)

    async def unauthorized():
        raise HTTPException(status_code=401)

    app.dependency_overrides[current_superuser] = unauthorized
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/v1/prune/preview")
    assert response.status_code in (401, 403)
    app.dependency_overrides.clear()
    app.dependency_overrides.update(prior)


def test_preview_and_run_are_superuser_routes(monkeypatch) -> None:
    import miramedia.logging as mm_logging

    monkeypatch.setattr(mm_logging, "setup_logging", lambda: None)
    from miramedia.auth.users import current_superuser
    from miramedia.main import app
    from miramedia.prune.dependencies import get_prune_service
    from miramedia.prune.eligibility import PruneCandidate, PrunePlan

    item = PruneCandidate(
        kind="movie",
        media_id=uuid.uuid4(),
        show_id=None,
        title="Movie",
        library="Default",
        volume_path="/media",
        size_bytes=42,
        imported_at=None,
        released_on=None,
        file_ids=(uuid.uuid4(),),
    )
    service = MagicMock()
    service.preview = AsyncMock(
        return_value=(
            PrunePlan((item,), (item,), {item.media_id: "watched 45d ago"}),
            [item],
            {"/media": 100},
        )
    )

    async def superuser() -> Any:
        return MagicMock(is_superuser=True, id=uuid.uuid4())

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[current_superuser] = superuser
    app.dependency_overrides[get_prune_service] = lambda: service
    queued = AsyncMock()
    monkeypatch.setattr("miramedia.scheduler.prune_task", MagicMock(enqueue=queued))
    client = TestClient(app, raise_server_exceptions=False)
    preview = client.get("/api/v1/prune/preview")
    assert preview.status_code == 200
    assert preview.json()["selected"][0]["title"] == "Movie"
    run = client.post("/api/v1/prune/run")
    assert run.status_code == 202
    assert run.json() == {"queued": True}
    queued.assert_awaited_once_with(trigger="manual")
    app.dependency_overrides.clear()
    app.dependency_overrides.update(prior_overrides)
