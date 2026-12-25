"""Viewing-sync routes that answer without a database."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from miramedia.auth.users import current_superuser
from miramedia.main import app
from miramedia.viewing_sync.jellyfin.client import JellyfinError


@pytest.fixture
def client(override_dependency) -> TestClient:
    override_dependency(current_superuser, lambda: SimpleNamespace(is_superuser=True))
    return TestClient(app)


def test_user_list_hides_the_api_key_in_an_error(client: TestClient) -> None:
    with (
        patch("miramedia.viewing_sync.router.MiraMediaConfig") as cfg,
        patch(
            "miramedia.viewing_sync.router._read_users",
            side_effect=JellyfinError("refused s3cret"),
        ),
    ):
        cfg.return_value.viewing_sync.jellyfin.api_key = "s3cret"
        response = client.get("/api/v1/viewing-sync/jellyfin-users")

    assert response.status_code == 502
    assert response.json()["detail"] == "refused ***"


def test_run_is_refused_while_viewing_sync_is_off(client: TestClient) -> None:
    assert client.post("/api/v1/viewing-sync/run").status_code == 409
