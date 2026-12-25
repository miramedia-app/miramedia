"""Characterization tests for notification fan-out and HTTP provider payloads."""

from __future__ import annotations

import logging
from email.header import decode_header
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import parse_qsl, urlparse

import pytest
import requests

from miramedia.notifications.manager import NotificationManager
from miramedia.notifications.schemas import MessageNotification
from miramedia.notifications.service_providers.abstract_notification_service_provider import (
    AbstractNotificationServiceProvider,
)
from miramedia.notifications.service_providers.gotify import (
    GotifyNotificationServiceProvider,
)
from miramedia.notifications.service_providers.ntfy import (
    NtfyNotificationServiceProvider,
)
from miramedia.notifications.service_providers.pushover import (
    PushoverNotificationServiceProvider,
)


class _RecordingProvider(AbstractNotificationServiceProvider):
    def __init__(
        self,
        *,
        name: str,
        behavior: str = "ok",
    ) -> None:
        self.name = name
        self.behavior = behavior
        self.calls: list[MessageNotification] = []

    def send_notification(self, message: MessageNotification) -> bool:
        self.calls.append(message)
        if self.behavior == "raise":
            err = f"{self.name} failed"
            raise RuntimeError(err)
        if self.behavior == "false":
            return False
        return True


def _manager_with_providers(
    providers: list[AbstractNotificationServiceProvider],
) -> NotificationManager:
    manager = NotificationManager.__new__(NotificationManager)
    manager.__init__()
    manager.providers = providers
    return manager


def test_failing_provider_does_not_block_others() -> None:
    first = _RecordingProvider(name="first", behavior="raise")
    second = _RecordingProvider(name="second", behavior="false")
    third = _RecordingProvider(name="third", behavior="ok")
    manager = _manager_with_providers([first, second, third])

    manager.send_notification("Title", "Body")

    assert len(first.calls) == 1
    assert len(second.calls) == 1
    assert len(third.calls) == 1


def test_subject_prefix_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _RecordingProvider(name="only")
    manager = _manager_with_providers([provider])
    monkeypatch.setattr(
        "miramedia.notifications.manager.MiraMediaConfig",
        lambda: SimpleNamespace(
            notifications=SimpleNamespace(subject_prefix="[MM]"),
        ),
    )

    manager.send_notification("Download done", "Episode imported")

    assert len(provider.calls) == 1
    assert provider.calls[0].title == "[MM] Download done"
    assert provider.calls[0].message == "Episode imported"


def _fake_response(status_code: int) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.ok = status_code < 400
    response.is_redirect = False
    return response


def test_gotify_payload_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_post(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        return _fake_response(200)

    monkeypatch.setattr(
        "miramedia.notifications.service_providers.gotify.MiraMediaConfig",
        lambda: SimpleNamespace(
            notifications=SimpleNamespace(
                gotify=SimpleNamespace(
                    enabled=True,
                    api_key="test-token",
                    url="https://gotify.example.test",
                ),
            ),
        ),
    )
    monkeypatch.setattr(
        "miramedia.notifications.service_providers.gotify.requests.post",
        fake_post,
    )

    provider = GotifyNotificationServiceProvider()
    ok = provider.send_notification(
        MessageNotification(title="Gotify Title", message="Gotify body"),
    )
    assert ok is True
    assert captured["url"] == "https://gotify.example.test/message"
    assert captured["headers"] == {"X-Gotify-Key": "test-token"}
    assert "token=" not in captured["url"]
    assert captured["json"] == {
        "message": "Gotify body",
        "title": "Gotify Title",
    }
    assert captured["timeout"] == 20

    # Error status returns False
    monkeypatch.setattr(
        "miramedia.notifications.service_providers.gotify.requests.post",
        lambda **_kwargs: _fake_response(500),
    )
    assert (
        provider.send_notification(
            MessageNotification(title="x", message="y"),
        )
        is False
    )


def test_ntfy_payload_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_post(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        return _fake_response(201)

    monkeypatch.setattr(
        "miramedia.notifications.service_providers.ntfy.MiraMediaConfig",
        lambda: SimpleNamespace(
            notifications=SimpleNamespace(
                ntfy=SimpleNamespace(
                    enabled=True,
                    url="https://ntfy.example.test/my-topic",
                ),
            ),
        ),
    )
    monkeypatch.setattr(
        "miramedia.notifications.service_providers.ntfy.requests.post",
        fake_post,
    )

    provider = NtfyNotificationServiceProvider()
    ok = provider.send_notification(
        MessageNotification(title="Ntfy Title", message="Ntfy body"),
    )
    assert ok is True
    assert captured["url"] == "https://ntfy.example.test/my-topic"
    assert captured["data"] == b"Ntfy body"
    assert captured["headers"] == {"Title": "MiraMedia - Ntfy Title"}
    assert captured["timeout"] == 20

    monkeypatch.setattr(
        "miramedia.notifications.service_providers.ntfy.requests.post",
        lambda **_kwargs: _fake_response(403),
    )
    assert (
        provider.send_notification(
            MessageNotification(title="x", message="y"),
        )
        is False
    )


def test_pushover_payload_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_post(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        return _fake_response(200)

    monkeypatch.setattr(
        "miramedia.notifications.service_providers.pushover.MiraMediaConfig",
        lambda: SimpleNamespace(
            notifications=SimpleNamespace(
                pushover=SimpleNamespace(
                    enabled=True,
                    api_key="test-token",
                    user="test-user",
                ),
            ),
        ),
    )
    monkeypatch.setattr(
        "miramedia.notifications.service_providers.pushover.requests.post",
        fake_post,
    )

    provider = PushoverNotificationServiceProvider()
    ok = provider.send_notification(
        MessageNotification(title="Push Title", message="Push body"),
    )
    assert ok is True
    assert captured["timeout"] == 20
    assert "params" not in captured

    prepared = requests.Request(
        method="POST",
        url=captured["url"],
        data=captured["data"],
    ).prepare()
    assert prepared.url == "https://api.pushover.net/1/messages.json"
    assert urlparse(prepared.url).query == ""
    assert prepared.body is not None
    body_text = (
        prepared.body.decode("utf-8")
        if isinstance(prepared.body, bytes)
        else prepared.body
    )
    form_fields = dict(parse_qsl(body_text))
    assert form_fields == {
        "token": "test-token",
        "user": "test-user",
        "message": "Push body",
        "title": "MiraMedia - Push Title",
    }

    monkeypatch.setattr(
        "miramedia.notifications.service_providers.pushover.requests.post",
        lambda **_kwargs: _fake_response(400),
    )
    assert (
        provider.send_notification(
            MessageNotification(title="x", message="y"),
        )
        is False
    )


def _ntfy(
    monkeypatch: pytest.MonkeyPatch, post: Any
) -> NtfyNotificationServiceProvider:
    monkeypatch.setattr(
        "miramedia.notifications.service_providers.ntfy.MiraMediaConfig",
        lambda: SimpleNamespace(
            notifications=SimpleNamespace(
                ntfy=SimpleNamespace(enabled=True, url="https://ntfy.example.test/t")
            )
        ),
    )
    monkeypatch.setattr(
        "miramedia.notifications.service_providers.ntfy.requests.post", post
    )
    monkeypatch.setattr("miramedia.notifications.utils.time.sleep", lambda _s: None)
    return NtfyNotificationServiceProvider()


def test_ntfy_title_with_other_letters_is_encoded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_post(**kwargs: Any) -> MagicMock:
        captured.update(kwargs)
        return _fake_response(200)

    provider = _ntfy(monkeypatch, fake_post)
    assert provider.send_notification(MessageNotification(title="Amélie", message="m"))
    ((raw, charset),) = decode_header(captured["headers"]["Title"])
    assert raw.decode(charset) == "MiraMedia - Amélie"


@pytest.mark.parametrize(
    ("answers", "delivered", "calls"),
    [
        ([503, 200], True, 2),
        ([429, 429, 429], False, 3),
        ([requests.ConnectionError("down"), 200], True, 2),
        ([400], False, 1),
    ],
)
def test_a_message_is_sent_again_after_a_temporary_failure(
    monkeypatch: pytest.MonkeyPatch,
    answers: list[int | Exception],
    delivered: bool,
    calls: int,
) -> None:
    post = MagicMock(
        side_effect=[
            a if isinstance(a, Exception) else _fake_response(a) for a in answers
        ]
    )
    provider = _ntfy(monkeypatch, post)
    message = MessageNotification(title="t", message="m")
    assert provider.send_notification(message) is delivered
    assert post.call_count == calls


def test_a_read_timeout_is_not_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    post = MagicMock(side_effect=requests.ReadTimeout("slow"))
    provider = _ntfy(monkeypatch, post)
    with pytest.raises(requests.ReadTimeout):
        provider.send_notification(MessageNotification(title="t", message="m"))
    assert post.call_count == 1


def test_an_equal_message_goes_out_again_when_nobody_got_the_first() -> None:
    provider = _RecordingProvider(name="only", behavior="false")
    manager = _manager_with_providers([provider])
    manager.send_notification("Title", "Body")
    provider.behavior = "ok"
    manager.send_notification("Title", "Body")
    manager.send_notification("Title", "Body")
    assert len(provider.calls) == 2


_MARKER_APP = "SYNTH_PUSHOVER_APP_TOKEN_645"
_MARKER_USER = "SYNTH_PUSHOVER_USER_KEY_645"
_MARKER_TOPIC = "https://ntfy.example.test/SYNTH_TOPIC_645"
_MARKER_MSG = "SYNTH_NOTIFICATION_BODY_645"
_MARKER_CHAIN = "SYNTH_CHAIN_CAUSE_645"


class _RequestsTransportFailingProvider(AbstractNotificationServiceProvider):
    def send_notification(self, message: MessageNotification) -> bool:
        cause = OSError(_MARKER_CHAIN)
        exc = requests.exceptions.ConnectionError(
            "HTTPSConnectionPool(host='api.pushover.net'): transport failed "
            f"token={_MARKER_APP} user={_MARKER_USER} topic={_MARKER_TOPIC} "
            f"body={message.message}",
        )
        exc.__cause__ = cause
        raise exc


def test_delivery_exception_logs_without_sensitive_formatted_output(
    caplog: pytest.LogCaptureFixture,
) -> None:
    failing = _RequestsTransportFailingProvider()
    second = _RecordingProvider(name="second")
    manager = _manager_with_providers([failing, second])
    formatter = logging.Formatter(
        "%(levelname)s:%(name)s:%(message)s",
    )
    markers = (
        _MARKER_APP,
        _MARKER_USER,
        _MARKER_TOPIC,
        _MARKER_MSG,
        _MARKER_CHAIN,
    )

    with caplog.at_level(logging.WARNING, logger="miramedia.notifications.manager"):
        manager.send_notification("Title", _MARKER_MSG)

    assert len(second.calls) == 1
    assert second.calls[0].message == _MARKER_MSG

    manager_records = [
        record
        for record in caplog.records
        if record.name == "miramedia.notifications.manager"
    ]
    assert manager_records
    combined = "\n".join(formatter.format(record) for record in manager_records)
    for marker in markers:
        assert marker not in combined

    assert "_RequestsTransportFailingProvider" in combined
    assert "ConnectionError" in combined
    error_records = [
        record
        for record in manager_records
        if "_RequestsTransportFailingProvider" in record.getMessage()
    ]
    assert error_records
    for record in error_records:
        assert record.exc_info is None
