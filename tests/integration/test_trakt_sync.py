"""PostgreSQL: a user connects Trakt, and the plays arrive in MiraMedia."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia.auth.db import User
from miramedia.auth.users import current_active_user, current_interactive_user
from miramedia.config import MiraMediaConfig
from miramedia.database import get_session
from miramedia.exceptions import register_exception_handlers
from miramedia.playback.models import MediaWatchState, PlaybackProgress
from miramedia.rate_limit import SlidingWindowLimiter
from miramedia.viewing_sync.service import ViewingSyncService
from miramedia.viewing_sync.trakt import client as trakt
from miramedia.viewing_sync.trakt import router as trakt_router
from miramedia.viewing_sync.trakt.accounts import TraktAccount
from tests.integration.builders import insert_movie_file

pytestmark = pytest.mark.integration
ME = "/users/me/trakt"


class FakeTrakt:
    def __init__(self) -> None:
        self.answered = False
        self.token = "access-1"
        self.refresh = "refresh-1"
        self.history: list[dict] = []
        self.playback: list[dict] = []
        self.calls: list[str] = []

    def _tokens(self) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "access_token": self.token,
                "refresh_token": self.refresh,
                "expires_in": 7 * 24 * 3600,
            },
        )

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.calls.append(request.url.path)
        assert request.headers["trakt-api-key"] == "client"
        if request.url.host == "auth.trakt.tv":
            body = json.loads(request.content)
            assert body["client_id"] == "client"
            if request.url.path == "/oauth/device/code":
                return httpx2.Response(
                    200,
                    json={
                        "device_code": "device",
                        "user_code": "ABCD1234",
                        "verification_url": "https://auth.trakt.tv/activate",
                        "expires_in": 600,
                        "interval": 5,
                    },
                )
            if request.url.path == "/oauth/device/token":
                assert body["code"] == "device"
                return self._tokens() if self.answered else httpx2.Response(400)
            if request.url.path == "/oauth/token":
                if body["refresh_token"] != self.refresh:
                    return httpx2.Response(400, json={"error": "invalid_grant"})
                self.token, self.refresh = "access-2", "refresh-2"
                return self._tokens()
            assert request.url.path == "/oauth/revoke"
            return httpx2.Response(200, json={})
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return httpx2.Response(401)
        rows = self.history if "history" in request.url.path else self.playback
        page = int(request.url.params["page"])
        return httpx2.Response(200, json=rows if page == 1 else [])


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeTrakt:
    fake = FakeTrakt()
    init = trakt.TraktClient.__init__

    def connect(self, client_id: str, access_token: str = "") -> None:
        init(self, client_id, access_token)
        self._client = httpx2.Client(
            headers=self._client.headers, transport=httpx2.MockTransport(fake)
        )

    monkeypatch.setattr(trakt.TraktClient, "__init__", connect)
    cfg = MiraMediaConfig().viewing_sync
    for name in ("enabled", "apply_progress", "apply_watched"):
        monkeypatch.setattr(cfg, name, True)
    monkeypatch.setattr(cfg.trakt, "client_id", "client")
    monkeypatch.setattr(trakt_router, "_limiter", SlidingWindowLimiter(100, 60))
    return fake


async def _new_user(db: AsyncSession) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"{uuid.uuid4().hex}@example.test",
        hashed_password="x",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    return user


def _movie(imdb_id: str) -> dict:
    return {
        "title": "The General",
        "year": 1926,
        "runtime": 80,
        "ids": {"trakt": 5, "imdb": imdb_id},
    }


def test_user_connects_and_disconnects(
    session_factory: async_sessionmaker[AsyncSession],
    run_async: Callable,
    server: FakeTrakt,
) -> None:
    async def body() -> None:
        async with session_factory() as db:
            user = await _new_user(db)
        app = FastAPI()
        app.include_router(trakt_router.router)
        register_exception_handlers(app)

        async def session() -> AsyncIterator[AsyncSession]:
            async with session_factory() as db:
                yield db
                await db.commit()

        app.dependency_overrides[get_session] = session
        for dependency in (current_active_user, current_interactive_user):
            app.dependency_overrides[dependency] = lambda: user
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://test"
        ) as http:
            code = (await http.post(f"{ME}/code")).json()
            assert code["user_code"] == "ABCD1234"
            check = {"device_code": code["device_code"]}
            assert (await http.post(f"{ME}/check", json=check)).json()[
                "status"
            ] == "none"
            server.answered = True
            answer = await http.post(f"{ME}/check", json=check)
            assert answer.json()["status"] == "connected"
            # The browser never gets a token.
            assert "access-1" not in answer.text
            assert (await http.get(ME)).json()["status"] == "connected"

            assert (await http.delete(ME)).status_code == 204
            assert "/oauth/revoke" in server.calls
            assert (await http.get(ME)).json()["status"] == "none"

    run_async(body())


def test_plays_arrive_and_the_connection_can_end(
    db: AsyncSession, run_async: Callable, server: FakeTrakt
) -> None:
    async def body() -> None:
        await db.execute(update(TraktAccount).values(access_token="", refresh_token=""))
        user = await _new_user(db)
        watched, _ = await insert_movie_file(db)
        paused, _ = await insert_movie_file(db)
        watched.imdb_id, paused.imdb_id = "tt9100001", "tt9100002"
        db.add(
            TraktAccount(
                user_id=user.id,
                access_token="access-1",
                refresh_token="refresh-1",
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
        )
        await db.commit()
        server.history = [
            {
                "type": "movie",
                "watched_at": "2026-05-01T20:00:00.000Z",
                "movie": _movie("tt9100001"),
            }
        ]
        server.playback = [
            {
                "type": "movie",
                "progress": 25,
                "paused_at": "2026-05-02T20:00:00.000Z",
                "movie": {
                    **_movie("tt9100002"),
                    "ids": {"trakt": 6, "imdb": "tt9100002"},
                },
            }
        ]

        metrics = await ViewingSyncService(db).poll_trakt()
        await db.commit()

        assert metrics is not None
        assert metrics.applied == 2
        states = (
            await db.scalars(
                select(MediaWatchState).where(MediaWatchState.user_id == user.id)
            )
        ).all()
        assert [row.movie_id for row in states if row.watched] == [watched.id]
        positions = (
            await db.scalars(
                select(PlaybackProgress.position_ms).where(
                    PlaybackProgress.user_id == user.id,
                    PlaybackProgress.completed.is_(False),
                )
            )
        ).all()
        assert positions == [20 * 60_000]
        account = await db.get(TraktAccount, user.id, populate_existing=True)
        assert account is not None
        # A refresh token works one time, so the new pair must be stored.
        assert (account.access_token, account.refresh_token) == (
            "access-2",
            "refresh-2",
        )

        # The user removed the application on the Trakt website.
        server.token = "different"
        metrics = await ViewingSyncService(db).poll_trakt()
        await db.commit()
        assert metrics is not None
        assert metrics.errors == 1
        account = await db.get(TraktAccount, user.id, populate_existing=True)
        assert account is not None
        assert account.access_token == ""
        assert await ViewingSyncService(db).poll_trakt() is None

    run_async(body())
