"""PostgreSQL: the second login factor and the list of active sessions."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator

import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from miramedia.auth import second_factor
from miramedia.auth.db import User, UserSession
from miramedia.auth.passwords import password_hasher
from miramedia.auth.second_factor import UserSecondFactor, totp
from miramedia.auth.users import get_jwt_strategy, invalidate_auth_cache
from miramedia.database import get_session
from miramedia.events.bus import Event, EventBus
from miramedia.main import _login_limiter, app

pytestmark = pytest.mark.integration
PASSWORD = "correct horse battery"
FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"


class Browser:
    """One client with its own cookies."""

    def __init__(self, run: Callable, user_agent: str = FIREFOX) -> None:
        self._run = run
        self._agent = user_agent
        self.cookies: dict[str, str] = {}

    def __call__(self, method: str, path: str, **kwargs: object) -> httpx2.Response:
        async def call() -> httpx2.Response:
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="https://testserver/api/v1",
                headers={"User-Agent": self._agent},
                cookies=self.cookies,
            ) as client:
                answer = await client.request(method, path, **kwargs)
                self.cookies.update(dict(answer.cookies))
                return answer

        return self._run(call())

    def login(self, email: str, code: str | None = None) -> httpx2.Response:
        form = {"username": email, "password": PASSWORD}
        if code is not None:
            form["code"] = code
        return self("POST", "/auth/cookie/login", data=form)


@pytest.fixture
def new_user(
    session_factory: async_sessionmaker[AsyncSession],
    run_async: Callable,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[..., uuid.UUID]]:
    async def session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as db:
            try:
                yield db
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    def create(email: str, **flags: bool) -> uuid.UUID:
        async def _create() -> uuid.UUID:
            async with session_factory() as db:
                user = User(
                    email=email,
                    hashed_password=password_hasher.hash(PASSWORD),
                    is_verified=True,
                    **flags,
                )
                db.add(user)
                await db.commit()
                return user.id

        return run_async(_create())

    monkeypatch.setitem(app.dependency_overrides, get_session, session)
    _login_limiter._buckets.clear()
    second_factor.attempt_limiter._buckets.clear()
    invalidate_auth_cache()
    yield create
    invalidate_auth_cache()


def _turn_on(browser: Browser) -> tuple[str, list[str]]:
    started = browser(
        "POST", "/users/me/second-factor", json={"current_password": PASSWORD}
    )
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    # The step before this one, so that the next login can use the current code.
    code = totp(secret, int(time.time()) // 30 - 1)
    confirmed = browser("POST", "/users/me/second-factor/confirm", json={"code": code})
    assert confirmed.status_code == 200, confirmed.text
    return secret, confirmed.json()["recovery_codes"]


def _code(secret: str) -> str:
    return totp(secret, int(time.time()) // 30)


def test_the_login_needs_a_code_that_works_one_time(new_user, run_async) -> None:
    new_user("ada@example.com")
    browser = Browser(run_async)
    assert browser.login("ada@example.com").status_code == 204

    # A setup that is not confirmed changes nothing.
    wrong = browser(
        "POST", "/users/me/second-factor", json={"current_password": "wrong"}
    )
    assert wrong.json()["detail"] == "UPDATE_USER_INVALID_CURRENT_PASSWORD"
    browser("POST", "/users/me/second-factor", json={"current_password": PASSWORD})
    assert Browser(run_async).login("ada@example.com").status_code == 204

    secret, recovery = _turn_on(browser)
    again = browser(
        "POST", "/users/me/second-factor", json={"current_password": PASSWORD}
    )
    assert again.status_code == 409

    other = Browser(run_async)
    missing = other.login("ada@example.com")
    assert (missing.status_code, missing.json()["detail"]) == (
        400,
        "LOGIN_SECOND_FACTOR_REQUIRED",
    )
    assert other.login("ada@example.com", "000000").json()["detail"] == (
        "LOGIN_SECOND_FACTOR_INVALID"
    )
    assert other.cookies == {}
    code = _code(secret)
    assert other.login("ada@example.com", code).status_code == 204
    assert Browser(run_async).login("ada@example.com", code).status_code == 400

    # A recovery code works with another spelling, and one time only.
    spelled = recovery[0].upper().replace("-", " ")
    assert Browser(run_async).login("ada@example.com", spelled).status_code == 204
    assert Browser(run_async).login("ada@example.com", spelled).status_code == 400
    state = browser("GET", "/users/me/second-factor").json()
    assert state["enabled"]
    assert state["recovery_codes_left"] == 7


def test_the_number_of_attempts_has_a_limit(new_user, run_async) -> None:
    new_user("ada@example.com")
    browser = Browser(run_async)
    browser.login("ada@example.com")
    secret, _ = _turn_on(browser)
    _login_limiter._buckets.clear()
    answers = []
    for _ in range(12):
        _login_limiter._buckets.clear()
        answers.append(Browser(run_async).login("ada@example.com", "123").status_code)
    assert answers[-1] == 429
    _login_limiter._buckets.clear()
    assert Browser(run_async).login("ada@example.com", _code(secret)).status_code == 429


def test_two_logins_in_parallel_cannot_use_one_code(
    new_user, run_async, session_factory
) -> None:
    user_id = new_user("ada@example.com")
    browser = Browser(run_async)
    browser.login("ada@example.com")
    secret, _ = _turn_on(browser)
    code = _code(secret)

    async def use() -> bool:
        async with session_factory() as db:
            accepted = await second_factor.use_code(db, user_id, code)
            await asyncio.sleep(0.05)
            await db.commit()
            return accepted

    async def both() -> list[bool]:
        return list(await asyncio.gather(use(), use()))

    assert sorted(run_async(both())) == [False, True]


def test_turning_off_needs_the_password_and_a_code(new_user, run_async) -> None:
    new_user("ada@example.com")
    browser = Browser(run_async)
    browser.login("ada@example.com")
    _secret, recovery = _turn_on(browser)

    def change(action: str, password: str, code: str) -> httpx2.Response:
        return browser(
            "POST",
            f"/users/me/second-factor/{action}",
            json={"current_password": password, "code": code},
        )

    assert change("disable", "wrong", recovery[0]).status_code == 400
    assert change("disable", PASSWORD, "000000").status_code == 400
    renewed = change("recovery-codes", PASSWORD, recovery[0])
    new_codes = renewed.json()["recovery_codes"]
    assert len(new_codes) == 8
    assert change("disable", PASSWORD, recovery[1]).status_code == 400
    assert change("disable", PASSWORD, new_codes[0]).status_code == 204
    assert Browser(run_async).login("ada@example.com").status_code == 204


def test_only_an_administrator_removes_the_factor_of_another_user(
    new_user, run_async
) -> None:
    ada = new_user("ada@example.com")
    new_user("eve@example.com")
    new_user("root@example.com", is_superuser=True)
    browser, eve, root = (Browser(run_async) for _ in range(3))
    browser.login("ada@example.com")
    _turn_on(browser)
    eve.login("eve@example.com")
    root.login("root@example.com")

    path = f"/users/{ada}/second-factor"
    assert eve("GET", path).status_code == 403
    assert eve("DELETE", path).status_code == 403
    assert root("GET", path).json()["enabled"]
    assert root("DELETE", path).status_code == 204
    assert Browser(run_async).login("ada@example.com").status_code == 204


def test_a_user_sees_and_ends_only_own_sessions(new_user, run_async) -> None:
    new_user("ada@example.com")
    new_user("eve@example.com")
    laptop = Browser(run_async)
    phone = Browser(run_async, "Phone/1 " + "x" * 500)
    tablet = Browser(run_async)
    eve = Browser(run_async)
    for browser in (laptop, phone, tablet):
        assert browser.login("ada@example.com").status_code == 204
    eve.login("eve@example.com")

    rows = laptop("GET", "/users/me/sessions").json()
    assert len(rows) == 3
    assert [row["user_agent"] for row in rows if row["current"]] == [FIREFOX]
    assert "token" not in str(rows)
    phone_row = next(r for r in rows if (r["user_agent"] or "").startswith("Phone"))

    assert phone("GET", "/users/me").status_code == 200
    path = f"/users/me/sessions/{phone_row['id']}"
    assert eve("DELETE", path).status_code == 404
    assert phone("GET", "/users/me").status_code == 200
    assert laptop("DELETE", path).status_code == 204
    assert phone("GET", "/users/me").status_code == 401
    assert laptop("DELETE", path).status_code == 404

    assert laptop("POST", "/users/me/sessions/end-others").json() == {"ended": 1}
    assert tablet("GET", "/users/me").status_code == 401
    assert laptop("GET", "/users/me").status_code == 200
    assert len(eve("GET", "/users/me/sessions").json()) == 1


def test_a_logout_and_a_new_password_empty_the_list(
    new_user, run_async, session_factory
) -> None:
    user_id = new_user("ada@example.com")
    first, second = Browser(run_async), Browser(run_async)
    first.login("ada@example.com")
    second.login("ada@example.com")
    assert first("POST", "/auth/cookie/logout").status_code == 204
    assert len(second("GET", "/users/me/sessions").json()) == 1
    changed = second(
        "PATCH",
        "/users/me",
        json={"current_password": PASSWORD, "password": "another long password"},
    )
    assert changed.status_code == 200
    # The login and the change can have the same second.
    assert second("GET", "/users/me").status_code == 401

    async def rows() -> int:
        async with session_factory() as db:
            found = await db.scalars(
                select(UserSession).where(UserSession.user_id == user_id)
            )
            return len(found.all())

    assert run_async(rows()) == 0


def test_a_session_without_a_row_appears_when_it_is_used(
    new_user, run_async, session_factory
) -> None:
    user_id = new_user("ada@example.com")

    async def old_token() -> str:
        async with session_factory() as db:
            return await get_jwt_strategy().write_token(await db.get(User, user_id))

    headers = {"Authorization": f"Bearer {run_async(old_token())}"}
    rows = Browser(run_async)("GET", "/users/me/sessions", headers=headers).json()
    assert [(row["user_agent"], row["current"]) for row in rows] == [(None, True)]


def test_a_password_reset_keeps_the_factor(
    new_user, run_async, session_factory
) -> None:
    from miramedia.auth.db import UserDatabase
    from miramedia.auth.schemas import UserUpdate
    from miramedia.auth.users import UserManager

    user_id = new_user("ada@example.com")
    browser = Browser(run_async)
    browser.login("ada@example.com")
    _turn_on(browser)

    async def new_password() -> bool:
        async with session_factory() as db:
            manager = UserManager(UserDatabase(db))
            user = await manager.get(user_id)
            await manager.update(UserUpdate(password=PASSWORD + "2"), user)
            return await db.get(UserSecondFactor, user_id) is not None

    assert run_async(new_password())


def test_a_change_reaches_the_session_cache_of_another_process(
    run_async, session_factory
) -> None:
    async def _run() -> tuple[list[dict], int]:
        async with session_factory() as db:
            url = db.bind.url if db.bind is not None else None
            assert url is not None
        dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
        sender, receiver = EventBus(), EventBus()
        seen: list[dict] = []
        receiver.on_internal("auth.cache", seen.append)
        await sender.start_postgres_bridge(dsn, "test_auth_cache")
        await receiver.start_postgres_bridge(dsn, "test_auth_cache")
        _, browser_queue = await receiver.subscribe()
        try:
            for _ in range(100):
                sender.publish_internal(Event("auth.cache", {"user_id": "u"}))
                await asyncio.sleep(0.05)
                if {"user_id": "u"} in seen:
                    break
        finally:
            await sender.stop_postgres_bridge()
            await receiver.stop_postgres_bridge()
        return seen, browser_queue.qsize()

    seen, for_browsers = run_async(_run())
    # Empty data after the connection: messages can have been lost before.
    assert seen[0] == {}
    assert {"user_id": "u"} in seen
    assert for_browsers == 0
