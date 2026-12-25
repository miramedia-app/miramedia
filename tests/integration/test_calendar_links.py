"""PostgreSQL: a private calendar link opens the feed and nothing else."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime, timedelta

import httpx2 as httpx
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia.auth import calendar_tokens
from miramedia.auth.calendar_tokens import CalendarFeedToken
from miramedia.auth.db import User
from miramedia.auth.users import current_active_user, current_interactive_user
from miramedia.config import MiraMediaConfig
from miramedia.database import get_session
from miramedia.exceptions import register_exception_handlers
from miramedia.movies.models import Movie
from miramedia.rate_limit import SlidingWindowLimiter
from miramedia.upcoming import router as calendar

pytestmark = pytest.mark.integration
LINKS = "/users/me/calendar-feed-tokens"


def _user() -> User:
    return User(
        id=uuid.uuid4(),
        email=f"{uuid.uuid4().hex}@example.test",
        hashed_password="x",
        is_active=True,
        is_verified=True,
    )


@pytest.fixture
def api(
    session_factory: async_sessionmaker[AsyncSession],
    run_async: Callable,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(calendar, "_address_limiter", SlidingWindowLimiter(60, 60))
    monkeypatch.setattr(calendar, "_link_limiter", SlidingWindowLimiter(60, 60))
    monkeypatch.setattr(MiraMediaConfig().watchlists.native, "enabled", True)
    monkeypatch.setattr(MiraMediaConfig().watchlists.native, "upcoming", True)
    app = FastAPI(root_path="/media")
    app.include_router(calendar.router)
    register_exception_handlers(app)

    async def session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as db:
            yield db
            await db.commit()

    async def _seed() -> User:
        async with session_factory() as db:
            user = _user()
            db.add(user)
            await db.commit()
            return user

    app.state.user = run_async(_seed())
    app.dependency_overrides[get_session] = session
    for dependency in (current_active_user, current_interactive_user):
        app.dependency_overrides[dependency] = lambda: app.state.user

    def call(method: str, path: str, **options) -> httpx.Response:
        async def _call() -> httpx.Response:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                return await client.request(method, path, **options)

        return run_async(_call())

    call.app = app  # type: ignore[attr-defined]
    call.seed = lambda: run_async(_seed())  # type: ignore[attr-defined]
    return call


def _new_link(api, **body) -> dict:
    answer = api("POST", LINKS, json={"name": "Phone", **body})
    assert answer.status_code == 201, answer.text
    return answer.json()


def _feed(api, link: dict, **options) -> httpx.Response:
    return api("GET", link["feed_path"].removeprefix("/media"), **options)


def test_link_opens_the_feed_until_it_is_rotated_or_deleted(
    api, session_factory, run_async
) -> None:
    async def _movie() -> None:
        async with session_factory() as db:
            db.add(
                Movie(
                    id=uuid.uuid4(),
                    external_id=uuid.uuid4().hex,
                    metadata_provider="tmdb",
                    name="Metropolis; Part 1, uncut",
                    overview="",
                    release_date=date.today() + timedelta(days=2),  # noqa: DTZ011
                )
            )
            await db.commit()

    run_async(_movie())
    link = _new_link(api)
    assert link["feed_path"].startswith("/media/calendar/feed/mmcal_")

    first = _feed(api, link)
    assert first.status_code == 200
    assert first.headers["content-type"] == "text/calendar; charset=utf-8"
    assert "SUMMARY:Metropolis\\; Part 1\\, uncut\r\n" in first.text
    again = _feed(api, link, headers={"If-None-Match": first.headers["etag"]})
    assert (again.status_code, again.text) == (304, "")

    listed = api("GET", LINKS).json()
    assert listed[0]["preview"] == link["preview"]
    assert listed[0]["last_used_at"] is not None
    assert "feed_path" not in listed[0]

    rotated = api("POST", f"{LINKS}/{link['id']}/rotate").json()
    assert _feed(api, link).status_code == 401
    assert _feed(api, rotated).status_code == 200
    assert api("DELETE", f"{LINKS}/{link['id']}").status_code == 204
    assert _feed(api, rotated).status_code == 401


@pytest.mark.parametrize("reason", ["expired", "inactive", "unverified", "unknown"])
def test_refused_links_all_give_the_same_answer(
    api, session_factory, run_async, reason: str
) -> None:
    link = _new_link(api)
    owner = api.app.state.user.id
    changes = {
        "expired": update(CalendarFeedToken).values(
            expires_at=datetime.now(UTC) - timedelta(seconds=1)
        ),
        "inactive": update(User).where(User.id == owner).values(is_active=False),
        "unverified": update(User).where(User.id == owner).values(is_verified=False),
        "unknown": update(CalendarFeedToken).values(token_hash="0" * 64),
    }

    async def _change() -> None:
        async with session_factory() as db:
            await db.execute(changes[reason])
            await db.commit()

    run_async(_change())
    answer = _feed(api, link)
    assert answer.status_code == 401
    assert answer.json() == {"detail": "This calendar link does not work"}


def test_a_user_cannot_change_the_link_of_another_user(
    api, session_factory, run_async
) -> None:
    link = _new_link(api)
    api.app.state.user = api.seed()
    assert api("GET", LINKS).json() == []
    assert api("POST", f"{LINKS}/{link['id']}/rotate").status_code == 404
    assert api("DELETE", f"{LINKS}/{link['id']}").status_code == 404
    assert _feed(api, link).status_code == 200

    async def _hash() -> str | None:
        async with session_factory() as db:
            return await db.scalar(
                select(CalendarFeedToken.token_hash).where(
                    CalendarFeedToken.id == uuid.UUID(link["id"])
                )
            )

    secret = link["feed_path"].rsplit("/", 1)[1].removesuffix(".ics")
    assert run_async(_hash()) == calendar_tokens.hash_token(secret)


def test_the_number_of_links_has_a_limit(api, monkeypatch) -> None:
    monkeypatch.setattr(calendar_tokens, "MAX_LINKS_PER_USER", 1)
    _new_link(api)
    assert api("POST", LINKS, json={"name": "TV"}).status_code == 409


def test_one_link_has_a_rate_limit(api, monkeypatch) -> None:
    link = _new_link(api)
    monkeypatch.setattr(calendar, "_link_limiter", SlidingWindowLimiter(1, 60))
    assert _feed(api, link).status_code == 200
    assert _feed(api, link).status_code == HTTPException(429).status_code
