"""Tests that auth logging never leaks verification or reset tokens."""

from __future__ import annotations

import asyncio
import logging
import smtplib
import threading
import types
import uuid
from collections.abc import Mapping, Sequence
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import AnyHttpUrl


def _make_user_manager():
    from miramedia.auth.users import UserManager

    return UserManager.__new__(UserManager)


def _make_stub_user():
    return types.SimpleNamespace(id=uuid.uuid4(), email="stub@example.com")


def _assert_no_secret_in_value(
    value: object,
    *,
    token: str,
    path: str,
    seen: set[int],
) -> None:
    if isinstance(value, (str, bytes, bytearray)):
        text = (
            value.decode("utf-8", errors="replace")
            if isinstance(value, (bytes, bytearray))
            else value
        )
        assert token not in text, f"Token found in log field {path}: {text!r}"
        token_url = f"token={token}"
        assert token_url not in text, (
            f"Token-bearing URL found in log field {path}: {text!r}"
        )
        return

    obj_id = id(value)
    if obj_id in seen:
        return
    seen.add(obj_id)

    if isinstance(value, Mapping):
        for key, nested in value.items():
            _assert_no_secret_in_value(
                key, token=token, path=f"{path}.key[{key!r}]", seen=seen
            )
            _assert_no_secret_in_value(
                nested, token=token, path=f"{path}[{key!r}]", seen=seen
            )
        return

    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for index, nested in enumerate(value):
            _assert_no_secret_in_value(
                nested, token=token, path=f"{path}[{index}]", seen=seen
            )
        return

    representation = repr(value)
    assert token not in representation, (
        f"Token found in repr at {path}: {representation!r}"
    )


def _assert_no_secret_in_log_record(record: logging.LogRecord, token: str) -> None:
    seen: set[int] = set()
    _assert_no_secret_in_value(record.msg, token=token, path="msg", seen=seen)
    _assert_no_secret_in_value(record.args, token=token, path="args", seen=seen)
    _assert_no_secret_in_value(record.__dict__, token=token, path="record", seen=seen)
    _assert_no_secret_in_value(record, token=token, path="repr(record)", seen=seen)


def test_token_not_logged_when_email_enabled(monkeypatch, caplog):
    """When email resets are enabled, the reset token must not appear in any log record."""
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **_kwargs: None,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    token = "supersecrettoken123"

    with caplog.at_level(logging.DEBUG, logger="miramedia.auth.users"):
        asyncio.run(manager.on_after_forgot_password(user, token))

    for record in caplog.records:
        _assert_no_secret_in_log_record(record, token)


def test_verification_token_not_logged(caplog):
    """Verification tokens must not appear anywhere in captured log records."""
    manager = _make_user_manager()
    user = _make_stub_user()
    token = "unique-verification-sentinel-abc123"

    with caplog.at_level(logging.DEBUG, logger="miramedia.auth.users"):
        asyncio.run(manager.on_after_request_verify(user, token))

    for record in caplog.records:
        _assert_no_secret_in_log_record(record, token)

    info_records = [r for r in caplog.records if r.levelno == logging.INFO]
    assert info_records, "Expected an INFO log for verification request"
    assert str(user.id) in info_records[0].getMessage()


def test_token_not_logged_when_email_disabled(monkeypatch, caplog):
    """When email resets are disabled, the reset token must not appear in any log record."""
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", False)

    manager = _make_user_manager()
    user = _make_stub_user()
    token = "supersecrettoken456"

    with caplog.at_level(logging.DEBUG, logger="miramedia.auth.users"):
        asyncio.run(manager.on_after_forgot_password(user, token))

    for record in caplog.records:
        _assert_no_secret_in_log_record(record, token)

    warning_records = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warning_records) == 1, (
        f"Expected exactly 1 WARNING record, got {len(warning_records)}. "
        f"Records: {[r.getMessage() for r in caplog.records]}"
    )
    warning_message = warning_records[0].getMessage().lower()
    assert "disabled" in warning_message, (
        f"Expected credential-free disabled-delivery diagnostic, got: "
        f"{warning_records[0].getMessage()!r}"
    )
    assert str(user.id) in warning_records[0].getMessage()


def test_password_reset_email_allows_event_loop_progress(monkeypatch):
    """Blocking delivery must run off the event loop so other coroutines can proceed."""
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)

    started = threading.Event()
    proceed = threading.Event()
    send_active = threading.Event()
    send_completed = threading.Event()
    concurrent_during_send = threading.Event()

    def blocking_send_email(**_kwargs: object) -> None:
        started.set()
        send_active.set()
        try:
            if not proceed.wait(timeout=2.0):
                msg = "delivery was not released before timeout"
                raise TimeoutError(msg)
        finally:
            send_active.clear()
            send_completed.set()

    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        blocking_send_email,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    token = "loop-progress-token-not-in-logs"

    async def release_when_send_starts() -> None:
        if not await asyncio.to_thread(started.wait, timeout=2.0):
            msg = "send did not start before timeout"
            raise TimeoutError(msg)
        if send_active.is_set():
            concurrent_during_send.set()
        proceed.set()

    async def run_hook() -> None:
        release_task = asyncio.create_task(release_when_send_starts())
        try:
            await manager.on_after_forgot_password(user, token)
            assert send_completed.is_set(), (
                "Password-reset delivery must finish before the hook returns"
            )
            assert concurrent_during_send.is_set(), (
                "Expected concurrent coroutine progress while blocking send was active"
            )
        finally:
            proceed.set()
            await release_task

    try:
        asyncio.run(run_hook())
    finally:
        proceed.set()


def test_password_reset_email_disabled_does_not_start_delivery(monkeypatch, caplog):
    """When resets are disabled, delivery must not start."""
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", False)
    delivery_started = threading.Event()

    def must_not_run(**_kwargs: object) -> None:
        delivery_started.set()
        msg = "send_email must not run when resets are disabled"
        raise AssertionError(msg)

    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        must_not_run,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    token = "disabled-delivery-token-not-in-logs"

    with caplog.at_level(logging.DEBUG, logger="miramedia.auth.users"):
        asyncio.run(manager.on_after_forgot_password(user, token))

    assert not delivery_started.is_set()
    for record in caplog.records:
        _assert_no_secret_in_log_record(record, token)
    assert not any(
        "sent password reset email" in r.getMessage().lower() for r in caplog.records
    )


def _refuse_recipient(*, addressee: str, **_kwargs: object) -> None:
    # smtplib puts the address in the text of this error.
    raise smtplib.SMTPRecipientsRefused({addressee: (550, b"no such mailbox")})


def test_password_reset_email_failure_is_logged_without_address(monkeypatch, caplog):
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        _refuse_recipient,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    token = "failure-token-not-in-logs"

    with caplog.at_level(logging.DEBUG, logger="miramedia.auth.users"):
        asyncio.run(manager.on_after_forgot_password(user, token))

    assert manager.password_reset_email_sent is False
    for record in caplog.records:
        _assert_no_secret_in_log_record(record, token)
    assert user.email not in caplog.text
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert str(user.id) in errors[0]


def test_password_reset_email_success_log_has_no_address(monkeypatch, caplog):
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **_kwargs: None,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    with caplog.at_level(logging.DEBUG, logger="miramedia.auth.users"):
        asyncio.run(manager.on_after_forgot_password(user, "success-token"))

    assert manager.password_reset_email_sent is True
    assert user.email not in caplog.text
    assert str(user.id) in caplog.text


def test_forgot_password_answer_is_the_same_when_delivery_fails(monkeypatch):
    from miramedia.auth.account_routes import get_reset_password_router
    from miramedia.auth.users import UserManager, get_user_manager
    from miramedia.config import MiraMediaConfig
    from tests.fakes.auth import MemoryUserDatabase

    attempts: list[str] = []

    def failing_send(*, addressee: str, **kwargs: object) -> None:
        attempts.append(addressee)
        _refuse_recipient(addressee=addressee, **kwargs)

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr("miramedia.notifications.utils.send_email", failing_send)
    user_db = MemoryUserDatabase()
    user_db.session = AsyncMock()
    user_db.add_local_user(email="known@example.com")
    app = FastAPI()
    app.include_router(get_reset_password_router())
    app.dependency_overrides[get_user_manager] = lambda: UserManager(user_db)
    client = TestClient(app, raise_server_exceptions=False)

    known, unknown = (
        client.post("/forgot-password", json={"email": email})
        for email in ("known@example.com", "unknown@example.com")
    )

    assert attempts == ["known@example.com"]
    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content


@pytest.mark.parametrize(
    "frontend_url",
    ["https://example.com/media", "https://example.com/media/"],
)
def test_password_reset_email_link_and_content(monkeypatch, frontend_url):
    from miramedia.config import MiraMediaConfig

    sent: list[dict[str, str]] = []
    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(
        MiraMediaConfig().misc, "frontend_url", AnyHttpUrl(frontend_url)
    )
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **kwargs: sent.append(kwargs),
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    user.email = "<b>x</b>&y@example.com"
    asyncio.run(manager.on_after_forgot_password(user, "link-token"))

    (mail,) = sent
    link = "https://example.com/media/web/login/reset-password?token=link-token"
    assert f'href="{link}"' in mail["html"]
    assert mail["html"].count(link) == 2
    assert "<b>" not in mail["html"]
    assert "&lt;b&gt;x&lt;/b&gt;&amp;y@example.com" in mail["html"]
    assert mail["addressee"] == user.email


def test_password_reset_email_sent_false_when_disabled(monkeypatch):
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", False)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **_kwargs: None,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    asyncio.run(manager.on_after_forgot_password(user, "outcome-token-disabled"))
    assert manager.password_reset_email_sent is False


def test_password_reset_email_sent_true_after_successful_send(monkeypatch):
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **_kwargs: None,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    asyncio.run(manager.on_after_forgot_password(user, "outcome-token-success"))
    assert manager.password_reset_email_sent is True


def test_password_reset_email_sent_false_when_send_raises(monkeypatch):
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)

    def failing_send(**_kwargs: object) -> None:
        msg = "smtp delivery failed"
        raise RuntimeError(msg)

    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        failing_send,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    asyncio.run(manager.on_after_forgot_password(user, "outcome-token-failure"))
    assert manager.password_reset_email_sent is False


def test_password_reset_email_sent_clears_after_success_then_disabled(monkeypatch):
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **_kwargs: None,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    asyncio.run(manager.on_after_forgot_password(user, "outcome-token-first"))
    assert manager.password_reset_email_sent is True

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", False)
    asyncio.run(manager.on_after_forgot_password(user, "outcome-token-second"))
    assert manager.password_reset_email_sent is False


def test_password_reset_email_sent_clears_after_success_then_failure(monkeypatch):
    from miramedia.config import MiraMediaConfig

    monkeypatch.setattr(MiraMediaConfig().auth, "email_password_resets", True)
    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        lambda **_kwargs: None,
    )

    manager = _make_user_manager()
    user = _make_stub_user()
    asyncio.run(manager.on_after_forgot_password(user, "outcome-token-first"))
    assert manager.password_reset_email_sent is True

    def failing_send(**_kwargs: object) -> None:
        msg = "smtp delivery failed"
        raise RuntimeError(msg)

    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        failing_send,
    )
    asyncio.run(manager.on_after_forgot_password(user, "outcome-token-second"))
    assert manager.password_reset_email_sent is False
