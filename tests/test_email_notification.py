"""Tests for email notification content escaping and subject sanitization."""

import logging
import ssl
from types import SimpleNamespace
from typing import ClassVar

import pytest

from miramedia.notifications.config import EmailConfig
from miramedia.notifications.schemas import MessageNotification
from miramedia.notifications.service_providers.email import (
    EmailNotificationServiceProvider,
)
from miramedia.notifications.utils import send_email
from miramedia.settings.integration_tests import SmtpTestConfig, test_smtp


class _FakeEmailConfig:
    emails: ClassVar[list[str]] = ["admin@example.com"]


class _FakeEmailConfigMulti:
    emails: ClassVar[list[str]] = [
        "first@example.com",
        "second@example.com",
        "third@example.com",
    ]


class _FakeSmtpConfig:
    smtp_host = "smtp.example.com"
    smtp_port = 587
    smtp_user = "user"
    smtp_password = "pass"
    from_email = "from@example.com"
    use_tls = False
    allow_self_signed = False


class _FakeNotifications:
    email_notifications = _FakeEmailConfig()
    smtp_config = _FakeSmtpConfig()


class _FakeNotificationsMulti:
    email_notifications = _FakeEmailConfigMulti()
    smtp_config = _FakeSmtpConfig()


class _FakeMiraMediaConfig:
    notifications = _FakeNotifications()


class _FakeMiraMediaConfigMulti:
    notifications = _FakeNotificationsMulti()


@pytest.fixture
def sent_emails(monkeypatch):
    captured: list[dict[str, str]] = []

    def capture_send_email(*, subject: str, html: str, addressee: str) -> None:
        captured.append(
            {"subject": subject, "html": html, "addressee": addressee},
        )

    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        capture_send_email,
    )
    monkeypatch.setattr(
        "miramedia.notifications.service_providers.email.MiraMediaConfig",
        _FakeMiraMediaConfig,
    )
    return captured


def test_email_escapes_html_in_message(sent_emails):
    provider = EmailNotificationServiceProvider()
    assert provider.send_notification(
        MessageNotification(
            title="Alert",
            message="<script>alert(1)</script>",
        ),
    )

    assert len(sent_emails) == 1
    assert "<script>" not in sent_emails[0]["html"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in sent_emails[0]["html"]


def test_email_subject_strips_crlf(sent_emails):
    provider = EmailNotificationServiceProvider()
    assert provider.send_notification(
        MessageNotification(
            title="Evil\r\nBcc: x@y",
            message="body",
        ),
    )

    assert len(sent_emails) == 1
    subject = sent_emails[0]["subject"]
    assert "\r" not in subject
    assert "\n" not in subject
    assert subject == "MiraMedia - Evil Bcc: x@y"


def test_send_email_passes_smtp_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    smtp_calls: list[dict[str, object]] = []

    class FakeSMTP:
        def __init__(
            self,
            host: str,
            port: int,
            timeout: float | None = None,
        ) -> None:
            smtp_calls.append({"host": host, "port": port, "timeout": timeout})

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def starttls(self) -> None:
            pass

        def login(self, user: str, password: str) -> None:
            pass

        def sendmail(self, from_addr: str, to_addrs: str, msg: str) -> None:
            pass

    monkeypatch.setattr(
        "miramedia.notifications.utils.MiraMediaConfig",
        _FakeMiraMediaConfig,
    )
    monkeypatch.setattr("miramedia.notifications.utils.smtplib.SMTP", FakeSMTP)

    send_email(subject="Test", html="<p>hi</p>", addressee="to@example.com")

    assert len(smtp_calls) == 1
    assert smtp_calls[0]["timeout"] == 60


def test_send_email_log_has_no_recipient_address(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    recipients: list[str] = []

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def login(self, user: str, password: str) -> None:
            pass

        def sendmail(self, _from_addr: str, to_addrs: str, _msg: str) -> None:
            recipients.append(to_addrs)

    monkeypatch.setattr(
        "miramedia.notifications.utils.MiraMediaConfig",
        _FakeMiraMediaConfig,
    )
    monkeypatch.setattr("miramedia.notifications.utils.smtplib.SMTP", FakeSMTP)

    with caplog.at_level(logging.DEBUG):
        send_email(
            subject="Password Reset", html="<p>hi</p>", addressee="to@example.com"
        )

    assert recipients == ["to@example.com"]
    assert "to@example.com" not in caplog.text
    assert "1 recipient" in caplog.text
    assert "Password Reset" in caplog.text


def test_email_continues_after_recipient_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def send_email_fail_first(
        *,
        subject: str,
        html: str,
        addressee: str,
    ) -> None:
        del subject, html
        calls.append(addressee)
        if addressee == "first@example.com":
            err = "connection refused"
            raise OSError(err)

    monkeypatch.setattr(
        "miramedia.notifications.utils.send_email",
        send_email_fail_first,
    )
    monkeypatch.setattr(
        "miramedia.notifications.service_providers.email.MiraMediaConfig",
        _FakeMiraMediaConfigMulti,
    )

    provider = EmailNotificationServiceProvider()
    result = provider.send_notification(
        MessageNotification(title="Alert", message="body"),
    )

    assert calls == [
        "first@example.com",
        "second@example.com",
        "third@example.com",
    ]
    assert result is False


@pytest.fixture
def tls_contexts(monkeypatch: pytest.MonkeyPatch) -> dict[str, ssl.SSLContext | None]:
    """Fake both SMTP clients and record the TLS context each mode receives."""
    contexts: dict[str, ssl.SSLContext | None] = {}

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def starttls(self, *, context: ssl.SSLContext | None = None) -> None:
            contexts["starttls"] = context

        def login(self, user: str, password: str) -> None:
            pass

        def sendmail(self, from_addr: str, to_addrs: str, msg: str) -> None:
            pass

        def noop(self) -> None:
            pass

        def quit(self) -> None:
            pass

    class FakeSMTPSSL(FakeSMTP):
        def __init__(
            self,
            host: str,
            port: int,
            timeout: float,
            context: ssl.SSLContext | None = None,
        ) -> None:
            super().__init__(host, port, timeout)
            contexts["implicit"] = context

    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSMTPSSL)
    return contexts


def _send_through_send_email(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, object]
) -> None:
    config = SimpleNamespace(
        notifications=SimpleNamespace(smtp_config=EmailConfig.model_validate(settings))
    )
    monkeypatch.setattr("miramedia.notifications.utils.MiraMediaConfig", lambda: config)
    send_email(subject="Test", html="<p>hi</p>", addressee="to@example.com")


def _send_through_settings_test(
    _monkeypatch: pytest.MonkeyPatch, settings: dict[str, object]
) -> None:
    assert test_smtp(SmtpTestConfig.model_validate(settings)).ok is True


_SMTP_CALLERS = pytest.mark.parametrize(
    "connect", [_send_through_send_email, _send_through_settings_test]
)
_TLS_MODES = pytest.mark.parametrize(
    ("port", "mode"), [(587, "starttls"), (465, "implicit")]
)


@_SMTP_CALLERS
@_TLS_MODES
def test_smtp_tls_checks_certificate_by_default(
    monkeypatch, tls_contexts, connect, port, mode
) -> None:
    connect(
        monkeypatch,
        {"smtp_host": "smtp.example.com", "smtp_port": port, "use_tls": True},
    )

    assert list(tls_contexts) == [mode]
    context = tls_contexts[mode]
    assert context is not None
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


@_SMTP_CALLERS
@_TLS_MODES
def test_smtp_allow_self_signed_skips_certificate_check(
    monkeypatch, tls_contexts, connect, port, mode
) -> None:
    connect(
        monkeypatch,
        {
            "smtp_host": "smtp.example.com",
            "smtp_port": port,
            "use_tls": True,
            "allow_self_signed": True,
        },
    )

    assert list(tls_contexts) == [mode]
    context = tls_contexts[mode]
    assert context is not None
    assert context.verify_mode == ssl.CERT_NONE
    assert context.check_hostname is False


@_SMTP_CALLERS
@pytest.mark.parametrize("port", [587, 465])
def test_smtp_without_tls_stays_plain_text(
    monkeypatch, tls_contexts, connect, port
) -> None:
    connect(monkeypatch, {"smtp_host": "smtp.example.com", "smtp_port": port})

    assert tls_contexts == {}


def test_settings_test_names_the_option_when_the_certificate_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        reason = "certificate verify failed"
        raise ssl.SSLCertVerificationError(reason)

    monkeypatch.setattr("smtplib.SMTP_SSL", refuse)

    result = test_smtp(
        SmtpTestConfig(smtp_host="smtp.example.com", smtp_port=465, use_tls=True)
    )

    assert result.ok is False
    assert "Allow self-signed certificate" in result.message
