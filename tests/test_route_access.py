"""Access rules that hold for every route, and for lists with server paths."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from miramedia.auth import users
from miramedia.config import LibraryItem, MiraMediaConfig
from miramedia.subtitles.arr_shim.auth import require_shim_api_key

GUARDS = {
    users.current_active_user,
    users.current_superuser,
    users.current_interactive_user,
    users.current_user_allow_unverified,
    users.current_superuser_allow_unverified,
    require_shim_api_key,
    # Public only when the owner sets `misc.metrics_public`.
    users.require_metrics_access,
}

# Review the reason before you add a route: each one answers without an account.
PUBLIC_ROUTES = {
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/features"),
    ("GET", "/api/v1/static/image/{filename}"),
    ("POST", "/api/v1/auth/jwt/login"),
    ("POST", "/api/v1/auth/cookie/login"),
    ("GET", "/api/v1/auth/setup"),
    ("POST", "/api/v1/auth/setup"),
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/forgot-password"),
    ("POST", "/api/v1/auth/reset-password"),
    ("POST", "/api/v1/auth/request-verify-token"),
    ("POST", "/api/v1/auth/verify"),
    ("GET", "/api/v1/auth/metadata"),
    ("GET", "/api/v1/auth/oauth/authorize"),
    ("GET", "/api/v1/auth/oauth/callback"),
    ("POST", "/api/v1/analytics/vitals"),
    ("GET", "/api/v1/analytics/budgets"),
    ("POST", "/api/v1/analytics/csp"),
    # The secret in the path opens only this feed.
    ("GET", "/api/v1/calendar/feed/{token}.ics"),
    # The webhook secret opens it, and it only starts a read.
    ("POST", "/api/v1/viewing-sync/webhook"),
    # The same rule: it only starts the check for finished downloads.
    ("POST", "/api/v1/torrents/client-finished"),
    # The single-page app.
    ("*", ""),
}


def _calls(dependant: Dependant) -> Iterator[Any]:
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _calls(dependency)


def test_only_reviewed_routes_answer_without_an_account() -> None:
    from miramedia.main import app

    public: set[tuple[str, str]] = set()
    guarded = 0
    for context in iter_route_contexts(app.routes):
        dependant = getattr(context, "dependant", None)
        if dependant is not None and GUARDS & set(_calls(dependant)):
            guarded += 1
            continue
        methods = set(context.methods or {"*"}) - {"HEAD"}
        public |= {(method, context.path or "") for method in methods}

    assert public == PUBLIC_ROUTES
    # The walk must see the routes of the nested routers.
    assert guarded > 200


@pytest.mark.parametrize("media", ["shows", "movies"])
def test_library_list_has_no_server_paths(
    media: str,
    override_dependency: Callable[[Callable, object], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from miramedia.main import app

    library = LibraryItem(name="Anime", path="/srv/secret/anime")
    misc = MiraMediaConfig().misc
    monkeypatch.setattr(misc, "show_libraries", [library])
    monkeypatch.setattr(misc, "movie_libraries", [library])
    override_dependency(
        users.current_active_user, lambda: SimpleNamespace(is_superuser=True)
    )

    response = TestClient(app).get(f"/api/v1/{media}/libraries")

    assert response.json() == [{"name": "Anime"}]


def test_import_list_needs_a_superuser() -> None:
    from miramedia.main import app

    guards = {
        context.path: GUARDS & set(_calls(context.dependant))
        for context in iter_route_contexts(app.routes)
        if context.path == "/api/v1/imports"
    }
    assert guards == {"/api/v1/imports": {users.current_superuser}}
