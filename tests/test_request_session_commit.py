"""The request session commits before the client gets the response."""

from __future__ import annotations

import asyncio
from collections.abc import MutableMapping
from typing import Any, Self

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import iter_route_contexts
from sqlalchemy.exc import IntegrityError

from miramedia import database
from miramedia.auth.users import UserManagerDep
from miramedia.database import DbSessionDependency, get_session
from miramedia.exceptions import register_exception_handlers


class _Session:
    def __init__(self, order: list[str], error: Exception | None) -> None:
        self.order = order
        self.error = error

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        self.order.append("close")

    async def commit(self) -> None:
        self.order.append("commit")
        if self.error is not None:
            raise self.error

    async def rollback(self) -> None:
        self.order.append("rollback")


def _call(
    monkeypatch: pytest.MonkeyPatch, error: Exception | None = None
) -> tuple[list[str], int]:
    order: list[str] = []
    monkeypatch.setattr(database, "SessionLocal", lambda: _Session(order, error))
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/thing", status_code=201)
    async def create(
        db: DbSessionDependency,
        manager: UserManagerDep,
    ) -> dict[str, bool]:
        return {"same": manager.user_db.session is db}

    statuses: list[int] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        order.append(message["type"])
        if message["type"] == "http.response.start":
            statuses.append(message["status"])
        elif error is None:
            assert message["body"] == b'{"same":true}'

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/thing",
        "raw_path": b"/thing",
        "query_string": b"",
        "headers": [],
        "app": app,
    }
    asyncio.run(app(scope, receive, send))
    return order, statuses[0]


def test_a_change_is_saved_before_the_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order, status = _call(monkeypatch)

    assert status == 201
    assert order == ["commit", "close", "http.response.start", "http.response.body"]


def test_a_commit_that_fails_gives_an_error_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order, status = _call(monkeypatch, IntegrityError("", {}, Exception("duplicate")))

    assert status == 409
    assert order[:3] == ["commit", "rollback", "close"]


def test_each_route_ends_its_session_before_the_response() -> None:
    from miramedia.main import app

    def scopes(dependant: Dependant) -> set[str | None]:
        found = {dependant.scope} if dependant.call is get_session else set()
        return found.union(*(scopes(d) for d in dependant.dependencies))

    used = {
        context.path: scopes(context.dependant)
        for context in iter_route_contexts(app.routes)
        if getattr(context, "dependant", None) is not None
    }

    assert sum(found == {"function"} for found in used.values()) > 100
    assert [path for path, found in used.items() if found - {"function"}] == []
