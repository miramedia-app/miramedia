"""POST /shows/{id}/alternative-titles: cleaning and the franchise guard."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from miramedia.shows.schemas import PublicShow, Show


def _show() -> Show:
    return Show(
        name="Law & Order: Special Victims Unit",
        year=1999,
        library="Default",
        overview="",
        external_id="tt0203259",
        metadata_provider="native",
        prune_exempt=False,
    )


@pytest.fixture
def client(
    override_dependency: Callable[[Callable, object], None],
) -> tuple[TestClient, Any]:
    from miramedia.auth.users import current_active_user, current_superuser
    from miramedia.database import get_session
    from miramedia.main import app
    from miramedia.shows.dependencies import get_show_by_id, get_show_service

    show = _show()
    service = MagicMock()
    service.set_show_custom_alternative_titles = AsyncMock(return_value=show)
    service.get_public_show_by_id = AsyncMock(
        return_value=PublicShow.model_validate(show)
    )

    async def _stub_session() -> Any:
        yield MagicMock()

    override_dependency(get_session, _stub_session)
    override_dependency(current_active_user, lambda: MagicMock(is_superuser=True))
    override_dependency(current_superuser, lambda: MagicMock(is_superuser=True))
    override_dependency(get_show_by_id, lambda: show)
    override_dependency(get_show_service, lambda: service)
    return TestClient(app), service


def _post(client: TestClient, titles: list[str]) -> Any:
    return client.post(
        "/api/v1/shows/00000000-0000-0000-0000-000000000001/alternative-titles",
        json={"custom_alternative_titles": titles},
    )


def test_saves_cleaned_titles(client: tuple[TestClient, Any]) -> None:
    http, service = client

    response = _post(
        http,
        [
            "  Law and Order SVU ",
            "law.and.order.svu",
            "Law & Order: Special Victims Unit",
        ],
    )

    assert response.status_code == 200
    saved = service.set_show_custom_alternative_titles.await_args.kwargs["titles"]
    assert saved == ["Law and Order SVU"]


def test_refuses_title_that_is_only_the_start_of_the_name(
    client: tuple[TestClient, Any],
) -> None:
    http, service = client

    response = _post(http, ["Law and Order SVU", "Law & Order"])

    assert response.status_code == 400
    assert "Law & Order" in response.json()["detail"]
    service.set_show_custom_alternative_titles.assert_not_awaited()


@pytest.mark.parametrize("titles", [["x" * 201], [f"Title {i}" for i in range(11)]])
def test_rejects_oversized_input(
    client: tuple[TestClient, Any], titles: list[str]
) -> None:
    http, service = client

    assert _post(http, titles).status_code == 422
    service.set_show_custom_alternative_titles.assert_not_awaited()
