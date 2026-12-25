"""Notification delivery health: upsert, mailbox lifecycle, sends and snapshots."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
import requests
from requests.adapters import HTTPAdapter
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

import miramedia.notifications.delivery_health as delivery_health
import miramedia.notifications.provider_snapshot as provider_snapshot
import miramedia.settings.reload as settings_reload
import miramedia.startup as startup
from miramedia.config import MiraMediaConfig
from miramedia.notifications.config import (
    GotifyConfig,
    NtfyConfig,
    PushoverConfig,
)
from miramedia.notifications.delivery_health import (
    INVALID_ERROR_CLASS,
    DeliveryHealthMailbox,
    DeliveryObservation,
    build_delivery_health_upsert,
    close_delivery_health_mailbox,
    open_delivery_health_mailbox,
    publish_delivery_observation,
    safe_error_class,
)
from miramedia.notifications.manager import NotificationManager
from miramedia.notifications.provider_snapshot import (
    ProviderBuildCapture,
    capture_provider_build,
    publish_provider_build_snapshot,
    swap_provider_snapshot_for_tests,
)
from miramedia.notifications.schemas import MessageNotification
from miramedia.notifications.service_providers.email import (
    EmailNotificationServiceProvider,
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
from miramedia.settings.mutation import (
    SettingsMutationError,
    execute_settings_mutation,
)
from miramedia.settings.reload import (
    get_local_committed_revision,
    reload_committed_settings,
)
from tests.fakes.repositories import FakeSettingsRepository

_MARKER = "SYNTHETIC_DELIVERY_MARKER_https://hooks.example.test/topic?token=Q9"
_GOTIFY_ON = {
    "notifications": {"gotify": {"enabled": True, "url": "https://gotify.example.test"}}
}


def _obs(
    provider_id: Any,
    outcome: Any = "success",
    error_class: str | None = None,
    revision: int = 1,
) -> DeliveryObservation:
    return DeliveryObservation(
        provider_id=provider_id,
        outcome=outcome,
        error_class=error_class,
        attempt_revision=revision,
    )


class _Writer:
    """Fake batch writer. ``gate`` holds a write open; cleanup always runs."""

    def __init__(self) -> None:
        self.batches: list[list[DeliveryObservation]] = []
        self.tasks: set[asyncio.Task[Any] | None] = set()
        self.entered = asyncio.Event()
        self.gate: asyncio.Event | None = None
        self.cleanup_gate: asyncio.Event | None = None
        self.cleanup_started = asyncio.Event()
        self.cleanups = 0
        self.raise_exc: BaseException | None = None

    async def __call__(
        self, batch: list[DeliveryObservation], _own_session_close: Any = None
    ) -> None:
        self.batches.append(list(batch))
        self.tasks.add(asyncio.current_task())
        self.entered.set()
        try:
            if self.gate is not None:
                await self.gate.wait()
            if self.raise_exc is not None:
                raise self.raise_exc
        finally:
            self.cleanup_started.set()
            if self.cleanup_gate is not None:
                await asyncio.shield(self.cleanup_gate.wait())
            self.cleanups += 1


def _install_writer(monkeypatch: pytest.MonkeyPatch) -> _Writer:
    writer = _Writer()
    monkeypatch.setattr(delivery_health, "write_delivery_health_batch", writer)
    return writer


def _count_wakeups(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    loop = asyncio.get_running_loop()
    calls = [0]
    original = loop.call_soon_threadsafe

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(loop, "call_soon_threadsafe", counting)
    return calls


async def _drain_done(mailbox: DeliveryHealthMailbox) -> None:
    task = mailbox._drain_task
    assert task is not None
    await asyncio.wait({task})


# ---- statement -----------------------------------------------------------------


def test_upsert_orders_ids_and_lets_database_assign_time_and_generation() -> None:
    batch = [
        _obs("suppression", "suppressed"),
        _obs("pushover", "failure", "ProviderReturnedFalse", 4),
        _obs("email"),
        _obs("ntfy", "failure", "TimeoutError"),
        _obs("gotify"),
    ]
    stmt = build_delivery_health_upsert(batch)
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled)

    assert "INSERT INTO notification_delivery_health" in sql
    for column in (
        "provider_id",
        "outcome",
        "error_class",
        "attempt_revision",
        "generation",
        "observed_at",
    ):
        assert column in sql
    assert "ON CONFLICT (provider_id) DO UPDATE" in sql
    assert "generation = (notification_delivery_health.generation + " in sql
    assert sql.count("clock_timestamp()") == 6  # five inserts + one update

    ids = [
        value for key, value in compiled.params.items() if key.startswith("provider_id")
    ]
    assert ids == ["email", "gotify", "ntfy", "pushover", "suppression"]
    generations = [
        value for key, value in compiled.params.items() if key.startswith("generation")
    ]
    assert generations[:5] == [1, 1, 1, 1, 1]


def test_safe_error_class_keeps_only_pattern_names() -> None:
    assert safe_error_class(TimeoutError()) == "TimeoutError"
    unicode_cls = type("Fehlerß", (Exception,), {})
    assert safe_error_class(unicode_cls()) == INVALID_ERROR_CLASS
    long_cls = type("E" * 129, (Exception,), {})
    assert safe_error_class(long_cls()) == INVALID_ERROR_CLASS
    assert safe_error_class(type("E" * 128, (Exception,), {})()) == "E" * 128


# ---- mailbox ---------------------------------------------------------------------


def test_burst_replaces_slots_with_one_wakeup_and_one_drain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        wakeups = _count_wakeups(monkeypatch)
        await open_delivery_health_mailbox()
        mailbox = delivery_health._mailbox
        assert mailbox is not None

        publish_delivery_observation(_obs("email", revision=1))
        publish_delivery_observation(_obs("email", "failure", "OSError", 2))
        publish_delivery_observation(_obs("gotify", revision=2))
        publish_delivery_observation(_obs("email", revision=3))
        assert wakeups[0] == 1

        await writer.entered.wait()
        await _drain_done(mailbox)
        assert writer.batches == [
            [_obs("email", revision=3), _obs("gotify", revision=2)]
        ]
        assert len(writer.tasks) == 1
        assert await close_delivery_health_mailbox() is None

    asyncio.run(run())


def test_publish_during_write_is_written_by_the_same_drain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        wakeups = _count_wakeups(monkeypatch)
        await open_delivery_health_mailbox()
        mailbox = delivery_health._mailbox
        assert mailbox is not None

        publish_delivery_observation(_obs("ntfy"))
        await writer.entered.wait()
        publish_delivery_observation(_obs("pushover", revision=5))
        publish_delivery_observation(_obs("email", revision=5))
        assert wakeups[0] == 1
        assert mailbox._draining is True
        assert mailbox._wakeup_pending is False

        writer.gate.set()
        await _drain_done(mailbox)
        assert writer.batches == [
            [_obs("ntfy")],
            [_obs("email", revision=5), _obs("pushover", revision=5)],
        ]
        assert len(writer.tasks) == 1
        assert wakeups[0] == 1
        await close_delivery_health_mailbox()

    asyncio.run(run())


def test_write_failure_drops_batch_logs_class_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        writer.raise_exc = RuntimeError(_MARKER)
        await open_delivery_health_mailbox()
        mailbox = delivery_health._mailbox
        assert mailbox is not None

        publish_delivery_observation(_obs("email"))
        await writer.entered.wait()
        publish_delivery_observation(_obs("gotify"))
        writer.gate.set()
        await _drain_done(mailbox)
        # The failed batch is not requeued; only the newer slot follows it.
        assert writer.batches == [[_obs("email")], [_obs("gotify")]]
        await close_delivery_health_mailbox()

    with caplog.at_level(logging.DEBUG, logger="miramedia.notifications"):
        asyncio.run(run())
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "Notification delivery health write failed (RuntimeError)" in text
    assert _MARKER not in text
    assert all(record.exc_info is None for record in caplog.records)


def test_no_mailbox_and_closed_mailbox_drop_publications(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        publish_delivery_observation(_obs("email"))

        await open_delivery_health_mailbox()
        mailbox = delivery_health._mailbox
        assert mailbox is not None
        await close_delivery_health_mailbox()
        mailbox.publish(_obs("email"))
        assert mailbox._slots == {}
        assert mailbox._wakeup_pending is False
        await asyncio.sleep(0)
        assert writer.batches == []

    asyncio.run(run())


def test_schedule_failure_on_closed_loop_drops_without_raising() -> None:
    loop = asyncio.new_event_loop()
    loop.close()
    mailbox = DeliveryHealthMailbox(loop)

    mailbox.publish(_obs("email"))

    assert mailbox._wakeup_pending is False
    assert mailbox._slots == {}


def test_queued_wakeup_after_close_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        await open_delivery_health_mailbox()
        publish_delivery_observation(_obs("email"))
        assert await close_delivery_health_mailbox() is None
        await asyncio.sleep(0)
        assert writer.batches == []

    asyncio.run(run())


def test_close_lets_copied_batch_finish_and_discards_newer_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        await open_delivery_health_mailbox()
        publish_delivery_observation(_obs("email"))
        await writer.entered.wait()
        publish_delivery_observation(_obs("gotify"))

        closer = asyncio.create_task(close_delivery_health_mailbox())
        await asyncio.sleep(0)
        assert not closer.done()
        writer.gate.set()
        assert await closer is None
        assert writer.batches == [[_obs("email")]]
        assert writer.cleanups == 1

    asyncio.run(run())


def test_timeout_cancels_drain_and_waits_for_session_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        monkeypatch.setattr(delivery_health, "LEADERSHIP_CHECK_TIMEOUT_SECONDS", 0.01)
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()  # never set: the drain must be cancelled
        writer.cleanup_gate = asyncio.Event()
        await open_delivery_health_mailbox()
        mailbox = delivery_health._mailbox
        assert mailbox is not None
        publish_delivery_observation(_obs("email"))
        await writer.entered.wait()

        closer = asyncio.create_task(close_delivery_health_mailbox())
        await writer.cleanup_started.wait()
        assert not closer.done()
        writer.cleanup_gate.set()
        assert await closer is None
        assert writer.cleanups == 1
        assert mailbox._drain_task is not None
        assert mailbox._drain_task.cancelled()

    asyncio.run(run())


def test_timeout_during_session_close_waits_for_the_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        monkeypatch.setattr(delivery_health, "LEADERSHIP_CHECK_TIMEOUT_SECONDS", 0.01)
        session = AsyncSession()
        close_started = asyncio.Event()
        close_gate = asyncio.Event()
        closed: list[bool] = []

        async def _execute(*_args: Any, **_kwargs: Any) -> None:
            return None

        async def _close() -> None:
            close_started.set()
            await close_gate.wait()
            closed.append(True)

        monkeypatch.setattr(session, "execute", _execute)
        monkeypatch.setattr(session, "commit", _execute)
        monkeypatch.setattr(session, "close", _close)
        monkeypatch.setattr(
            "miramedia.database.SessionLocalBackground", lambda: session
        )
        await open_delivery_health_mailbox()
        mailbox = delivery_health._mailbox
        assert mailbox is not None
        publish_delivery_observation(_obs("email"))
        await close_started.wait()

        closer = asyncio.create_task(close_delivery_health_mailbox())
        drain = mailbox._drain_task
        assert drain is not None
        await asyncio.wait({drain})
        assert drain.cancelled()
        await asyncio.sleep(0.05)
        assert not closer.done()
        assert mailbox.has_live_drain()

        close_gate.set()
        assert await closer is None
        assert closed == [True]
        assert not mailbox.has_live_drain()

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["first_wait", "after_timeout"])
def test_caller_cancel_is_saved_and_drain_still_settles(
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
) -> None:
    async def run() -> None:
        if phase == "after_timeout":
            monkeypatch.setattr(
                delivery_health, "LEADERSHIP_CHECK_TIMEOUT_SECONDS", 0.01
            )
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        writer.cleanup_gate = asyncio.Event()
        await open_delivery_health_mailbox()
        publish_delivery_observation(_obs("email"))
        await writer.entered.wait()

        closer = asyncio.create_task(close_delivery_health_mailbox())
        if phase == "after_timeout":
            await writer.cleanup_started.wait()
        else:
            await asyncio.sleep(0)
        closer.cancel()
        await asyncio.sleep(0)
        assert not closer.done()
        if phase == "first_wait":
            writer.gate.set()
        writer.cleanup_gate.set()
        cancelled = await closer
        assert isinstance(cancelled, asyncio.CancelledError)
        assert closer.cancelling() == 1
        assert writer.cleanups == 1
        assert delivery_health._mailbox is None

    asyncio.run(run())


def test_independent_drain_cancel_is_not_caller_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        await open_delivery_health_mailbox()
        mailbox = delivery_health._mailbox
        assert mailbox is not None
        publish_delivery_observation(_obs("email"))
        await writer.entered.wait()

        closer = asyncio.create_task(close_delivery_health_mailbox())
        await asyncio.sleep(0)
        assert mailbox._drain_task is not None
        mailbox._drain_task.cancel()
        assert await closer is None
        assert writer.cleanups == 1

    asyncio.run(run())


def test_drain_error_with_caller_cancel_logs_class_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gates: list[asyncio.Event] = []

    class _BrokenDrain(DeliveryHealthMailbox):
        async def _drain(self, _batch: list[DeliveryObservation]) -> None:
            await gates[0].wait()
            raise ValueError(_MARKER)

    async def run() -> None:
        gate = asyncio.Event()
        gates.append(gate)
        mailbox = _BrokenDrain(asyncio.get_running_loop())
        delivery_health.swap_delivery_health_mailbox_for_tests(mailbox)
        mailbox.publish(_obs("email"))
        await asyncio.sleep(0)
        assert mailbox._drain_task is not None

        closer = asyncio.create_task(close_delivery_health_mailbox())
        await asyncio.sleep(0)
        closer.cancel()
        await asyncio.sleep(0)
        gate.set()
        assert isinstance(await closer, asyncio.CancelledError)

    with caplog.at_level(logging.DEBUG, logger="miramedia.notifications"):
        asyncio.run(run())
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "Notification delivery health drain failed (ValueError)" in text
    assert _MARKER not in text


def test_close_error_is_logged_and_clears_mailbox(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        await open_delivery_health_mailbox()
        mailbox = delivery_health._mailbox
        assert mailbox is not None

        def broken() -> asyncio.Task[None]:
            raise LookupError(_MARKER)

        monkeypatch.setattr(mailbox, "cleanup_task", broken)
        assert await close_delivery_health_mailbox() is None
        assert delivery_health._mailbox is None

    with caplog.at_level(logging.DEBUG, logger="miramedia.notifications"):
        asyncio.run(run())
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "(LookupError)" in text
    assert _MARKER not in text


def test_concurrent_and_repeated_close_share_one_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        await open_delivery_health_mailbox()
        mailbox = delivery_health._mailbox
        assert mailbox is not None
        publish_delivery_observation(_obs("email"))
        await writer.entered.wait()

        first = asyncio.create_task(close_delivery_health_mailbox())
        second = asyncio.create_task(close_delivery_health_mailbox())
        await asyncio.sleep(0)
        assert mailbox._cleanup_task is not None
        cleanup = mailbox._cleanup_task
        writer.gate.set()
        assert await asyncio.gather(first, second) == [None, None]
        assert mailbox._cleanup_task is cleanup
        assert await close_delivery_health_mailbox() is None
        assert writer.cleanups == 1

    asyncio.run(run())


def test_next_generation_waits_for_previous_drain_and_old_callbacks_stay_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        await open_delivery_health_mailbox()
        old = delivery_health._mailbox
        assert old is not None
        publish_delivery_observation(_obs("email"))
        await writer.entered.wait()

        opener = asyncio.create_task(open_delivery_health_mailbox())
        await asyncio.sleep(0)
        assert not opener.done()
        assert delivery_health._mailbox is old
        writer.gate.set()
        await opener
        new = delivery_health._mailbox
        assert new is not None
        assert new is not old
        assert writer.cleanups == 1

        old.publish(_obs("gotify"))
        old._on_wakeup()
        assert old._slots == {}
        assert new._slots == {}
        assert writer.batches == [[_obs("email")]]
        await close_delivery_health_mailbox()

    asyncio.run(run())


# ---- manager instrumentation ----------------------------------------------------


def _bare(cls: type) -> Any:
    return cls.__new__(cls)


def _recording_manager(
    monkeypatch: pytest.MonkeyPatch,
    providers: list[Any],
) -> tuple[NotificationManager, list[DeliveryObservation]]:
    recorded: list[DeliveryObservation] = []
    monkeypatch.setattr(
        "miramedia.notifications.manager.publish_delivery_observation",
        recorded.append,
    )
    manager = NotificationManager()
    manager.providers = providers  # type: ignore[attr-defined]
    return manager, recorded


def test_send_records_each_known_adapter_result_with_captured_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[str] = []

    class _Unknown:
        def send_notification(self, _message: MessageNotification) -> bool:
            sent.append("unknown")
            return True

    def _ok(_self: Any, _message: MessageNotification) -> bool:
        sent.append("email")
        return True

    def _false(_self: Any, _message: MessageNotification) -> bool:
        sent.append("gotify")
        return False

    def _boom(_self: Any, _message: MessageNotification) -> bool:
        sent.append("ntfy")
        raise ConnectionError(_MARKER)

    monkeypatch.setattr(EmailNotificationServiceProvider, "send_notification", _ok)
    monkeypatch.setattr(GotifyNotificationServiceProvider, "send_notification", _false)
    monkeypatch.setattr(NtfyNotificationServiceProvider, "send_notification", _boom)
    swap_provider_snapshot_for_tests(ProviderBuildCapture((), 7))
    manager, recorded = _recording_manager(
        monkeypatch,
        [
            _bare(EmailNotificationServiceProvider),
            _bare(GotifyNotificationServiceProvider),
            _bare(NtfyNotificationServiceProvider),
            _Unknown(),
        ],
    )

    manager.send_notification("Title", "Body")

    assert sent == ["email", "gotify", "ntfy", "unknown"]
    assert recorded == [
        _obs("email", "success", None, 7),
        _obs("gotify", "failure", "ProviderReturnedFalse", 7),
        _obs("ntfy", "failure", "ConnectionError", 7),
    ]
    assert _MARKER not in repr(recorded)


@pytest.mark.parametrize("status_code", [302, 307])
@pytest.mark.parametrize(
    ("provider_cls", "health_id", "config", "expected_url"),
    [
        (
            GotifyNotificationServiceProvider,
            "gotify",
            GotifyConfig(url="https://push.example.test", api_key="key"),
            "https://push.example.test/message",
        ),
        (
            NtfyNotificationServiceProvider,
            "ntfy",
            NtfyConfig(url="https://push.example.test/topic"),
            "https://push.example.test/topic",
        ),
        (
            PushoverNotificationServiceProvider,
            "pushover",
            PushoverConfig(api_key="key", user="user"),
            "https://api.pushover.net/1/messages.json",
        ),
    ],
    ids=["gotify", "ntfy", "pushover"],
)
def test_push_redirect_is_a_failure_and_is_not_followed(
    monkeypatch: pytest.MonkeyPatch,
    provider_cls: type,
    health_id: str,
    config: Any,
    expected_url: str,
    status_code: int,
) -> None:
    urls: list[str | None] = []

    def fake_send(
        _self: HTTPAdapter, request: requests.PreparedRequest, **_kwargs: Any
    ) -> requests.Response:
        urls.append(request.url)
        response = requests.Response()
        response.request = request
        response.url = request.url or ""
        response._content = b""
        response.status_code = 200
        if len(urls) == 1:
            response.status_code = status_code
            response.headers["Location"] = "https://other.example.test/steal"
        return response

    monkeypatch.setattr(HTTPAdapter, "send", fake_send)
    provider = _bare(provider_cls)
    provider.config = config
    swap_provider_snapshot_for_tests(ProviderBuildCapture((), 7))
    manager, recorded = _recording_manager(monkeypatch, [provider])

    manager.send_notification("Title", "Body")

    assert urls == [expected_url]
    assert recorded == [_obs(health_id, "failure", "ProviderReturnedFalse", 7)]


@pytest.mark.parametrize(
    "url", ["https://push.example.test/gotify", "https://push.example.test/gotify/"]
)
def test_gotify_delivers_with_and_without_a_trailing_slash(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    urls: list[str | None] = []

    def fake_send(
        _self: HTTPAdapter, request: requests.PreparedRequest, **_kwargs: Any
    ) -> requests.Response:
        urls.append(request.url)
        response = requests.Response()
        response.request = request
        response.url = request.url or ""
        response._content = b""
        response.status_code = 200
        return response

    monkeypatch.setattr(HTTPAdapter, "send", fake_send)
    provider = _bare(GotifyNotificationServiceProvider)
    provider.config = GotifyConfig(url=url, api_key="key")

    assert provider.send_notification(MessageNotification(title="T", message="B"))
    assert urls == ["https://push.example.test/gotify/message"]


def test_suppressed_duplicate_records_only_suppression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        EmailNotificationServiceProvider, "send_notification", lambda *_a: True
    )
    swap_provider_snapshot_for_tests(ProviderBuildCapture((), 3))
    manager, recorded = _recording_manager(
        monkeypatch, [_bare(EmailNotificationServiceProvider)]
    )

    manager.send_notification("Title", "Body")
    manager.send_notification("Title", "Body")

    assert recorded == [
        _obs("email", "success", None, 3),
        _obs("suppression", "suppressed", None, 3),
    ]


def test_no_providers_records_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    manager, recorded = _recording_manager(monkeypatch, [])
    manager.send_notification("Title", "Body")
    assert recorded == []


def test_publication_error_does_not_stop_next_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[str] = []

    def _publish(_observation: DeliveryObservation) -> None:
        raise RuntimeError(_MARKER)

    monkeypatch.setattr(
        "miramedia.notifications.manager.publish_delivery_observation", _publish
    )
    monkeypatch.setattr(
        EmailNotificationServiceProvider,
        "send_notification",
        lambda *_a: sent.append("email") or True,
    )
    monkeypatch.setattr(
        GotifyNotificationServiceProvider,
        "send_notification",
        lambda *_a: sent.append("gotify") or True,
    )
    manager = NotificationManager()
    manager.providers = [  # type: ignore[attr-defined]
        _bare(EmailNotificationServiceProvider),
        _bare(GotifyNotificationServiceProvider),
    ]

    manager.send_notification("Title", "Body")

    assert sent == ["email", "gotify"]


def test_provider_thread_send_does_not_wait_for_health_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        monkeypatch.setattr(
            EmailNotificationServiceProvider, "send_notification", lambda *_a: True
        )
        await open_delivery_health_mailbox()
        manager = NotificationManager()
        manager.providers = [_bare(EmailNotificationServiceProvider)]  # type: ignore[attr-defined]

        await asyncio.to_thread(manager.send_notification, "One", "first")
        await writer.entered.wait()
        # The drain is held open; a second provider-thread send still returns.
        await asyncio.to_thread(manager.send_notification, "Two", "second")
        assert not writer.gate.is_set()

        writer.gate.set()
        await close_delivery_health_mailbox()
        assert writer.batches[0] == [_obs("email", revision=0)]

    asyncio.run(run())


# ---- provider snapshot ------------------------------------------------------------


def _provider_types(capture: ProviderBuildCapture) -> list[str]:
    return [type(provider).__name__ for provider in capture.providers]


def test_missing_snapshot_returns_empty_tuple_and_injected_tuples_are_not_stored() -> (
    None
):
    empty = capture_provider_build()
    assert empty.providers == ()
    assert empty.attempt_revision == 0

    swap_provider_snapshot_for_tests(ProviderBuildCapture((), 4))
    injected = (object(),)
    capture = capture_provider_build(injected)  # type: ignore[arg-type]
    assert capture.providers is injected
    assert capture.attempt_revision == 4
    assert capture_provider_build().providers == ()


def test_old_capture_keeps_tuple_revision_and_config_across_reload() -> None:
    async def run() -> None:
        publish_provider_build_snapshot(0)
        await reload_committed_settings(_GOTIFY_ON, revision=1)
        old = capture_provider_build()
        old_provider = old.providers[0]
        old_config = old_provider.config  # type: ignore[attr-defined]

        await reload_committed_settings(
            {
                "notifications": {
                    "gotify": {"enabled": True, "url": "https://other.example.test"}
                }
            },
            revision=2,
        )
        new = capture_provider_build()

        assert old.attempt_revision == 1
        assert new.attempt_revision == 2
        assert new.providers[0] is not old_provider
        assert old_provider.config is old_config  # type: ignore[attr-defined]
        assert old_config.url == "https://gotify.example.test"

    asyncio.run(run())


def test_reload_publication_failure_keeps_snapshot_and_revision_then_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_build = provider_snapshot._build_providers
    attempts = [0]

    def flaky_build() -> tuple[Any, ...]:
        attempts[0] += 1
        if attempts[0] == 1:
            raise RuntimeError(_MARKER)
        return real_build()

    async def run() -> None:
        publish_provider_build_snapshot(0)
        before = capture_provider_build()
        monkeypatch.setattr(provider_snapshot, "_build_providers", flaky_build)

        with pytest.raises(RuntimeError):
            await reload_committed_settings(_GOTIFY_ON, revision=3)
        assert get_local_committed_revision() == 0
        assert capture_provider_build() is before

        await reload_committed_settings(_GOTIFY_ON, revision=3)
        assert get_local_committed_revision() == 3
        after = capture_provider_build()
        assert after.attempt_revision == 3
        assert _provider_types(after) == ["GotifyNotificationServiceProvider"]

    asyncio.run(run())


@pytest.mark.parametrize("failing", ["auth", "apply"])
def test_reload_hook_failure_publishes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    failing: str,
) -> None:
    async def _fail(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError(_MARKER)

    def _fail_sync(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError(_MARKER)

    async def run() -> None:
        publish_provider_build_snapshot(0)
        before = capture_provider_build()
        if failing == "auth":
            monkeypatch.setattr(
                settings_reload, "prepare_auth_runtime_for_overrides", _fail
            )
        else:
            monkeypatch.setattr(
                settings_reload, "apply_live_config_from_overrides", _fail_sync
            )
        with pytest.raises(RuntimeError):
            await reload_committed_settings(_GOTIFY_ON, revision=2)
        assert capture_provider_build() is before
        assert get_local_committed_revision() == 0

    asyncio.run(run())


def _mutation_kwargs(repo: FakeSettingsRepository, overrides: dict) -> dict:
    async def _prepare() -> tuple[dict, dict, int]:
        current, revision = await repo.get_overrides_with_revision()
        return overrides, current, revision

    async def _fetch() -> tuple[dict, int]:
        return await repo.get_overrides_with_revision()

    return {
        "prepare": _prepare,
        "persist_overrides_cas": repo.save_overrides_cas,
        "fetch_current": _fetch,
    }


def test_mutation_publishes_committed_revision_before_revision_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    real_publish = provider_snapshot.publish_provider_build_snapshot
    real_store = settings_reload.set_local_committed_revision

    def _publish(revision: int) -> None:
        order.append(f"publish:{revision}")
        real_publish(revision)

    def _store(revision: int) -> None:
        order.append(f"store:{revision}")
        real_store(revision)

    monkeypatch.setattr(provider_snapshot, "publish_provider_build_snapshot", _publish)
    monkeypatch.setattr(
        "miramedia.settings.mutation.set_local_committed_revision", _store
    )

    async def run() -> None:
        repo = FakeSettingsRepository()
        await execute_settings_mutation(**_mutation_kwargs(repo, _GOTIFY_ON))
        capture = capture_provider_build()
        assert capture.attempt_revision == 1
        assert _provider_types(capture) == ["GotifyNotificationServiceProvider"]

    asyncio.run(run())
    assert order == ["publish:1", "store:1"]


def test_mutation_publication_failure_uses_postcommit_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_publish = provider_snapshot.publish_provider_build_snapshot
    attempts: list[int] = []

    def flaky(revision: int) -> None:
        attempts.append(revision)
        if len(attempts) == 1:
            raise RuntimeError(_MARKER)
        real_publish(revision)

    monkeypatch.setattr(provider_snapshot, "publish_provider_build_snapshot", flaky)

    async def run() -> None:
        repo = FakeSettingsRepository()
        with pytest.raises(SettingsMutationError):
            await execute_settings_mutation(**_mutation_kwargs(repo, _GOTIFY_ON))
        # Same positive revision retried by the reconcile reload.
        assert attempts == [1, 1]
        assert get_local_committed_revision() == 1
        assert capture_provider_build().attempt_revision == 1

    asyncio.run(run())


def test_mutation_apply_failure_publishes_rollback_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_apply = settings_reload.apply_live_config_from_overrides
    calls = [0]

    def flaky_apply(overrides: dict) -> None:
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError(_MARKER)
        real_apply(overrides)

    monkeypatch.setattr(
        "miramedia.settings.mutation.apply_live_config_from_overrides", flaky_apply
    )

    async def run() -> None:
        publish_provider_build_snapshot(0)
        repo = FakeSettingsRepository()
        with pytest.raises(SettingsMutationError):
            await execute_settings_mutation(**_mutation_kwargs(repo, _GOTIFY_ON))
        capture = capture_provider_build()
        assert capture.attempt_revision == 2
        assert capture.providers == ()
        assert get_local_committed_revision() == 2

    asyncio.run(run())


def test_rollback_publication_failure_keeps_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_apply(_overrides: dict) -> None:
        raise RuntimeError(_MARKER)

    def failing_publish(_revision: int) -> None:
        raise RuntimeError(_MARKER)

    monkeypatch.setattr(
        "miramedia.settings.mutation.apply_live_config_from_overrides",
        lambda overrides: (
            failing_apply(overrides)
            if overrides
            else settings_reload.apply_live_config_from_overrides(overrides)
        ),
    )
    monkeypatch.setattr(
        provider_snapshot, "publish_provider_build_snapshot", failing_publish
    )

    async def run() -> None:
        swap_provider_snapshot_for_tests(ProviderBuildCapture((), 0))
        before = capture_provider_build()
        repo = FakeSettingsRepository()
        with pytest.raises(SettingsMutationError):
            await execute_settings_mutation(**_mutation_kwargs(repo, _GOTIFY_ON))
        assert get_local_committed_revision() == 0
        assert capture_provider_build() is before

    asyncio.run(run())


def test_activation_publishes_empty_revision_zero_after_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []

    async def _auth() -> None:
        order.append("auth")

    async def _subscriber() -> asyncio.Task[None]:
        order.append("subscriber")
        return asyncio.create_task(asyncio.sleep(0))

    real_publish = provider_snapshot.publish_provider_build_snapshot

    def _publish(revision: int) -> None:
        order.append(f"publish:{revision}")
        real_publish(revision)

    monkeypatch.setattr("miramedia.auth.runtime.initialize_auth_runtime", _auth)
    monkeypatch.setattr(
        settings_reload, "start_settings_revision_subscriber", _subscriber
    )
    monkeypatch.setattr(provider_snapshot, "publish_provider_build_snapshot", _publish)

    async def run() -> None:
        task = await startup.activate_committed_settings_runtime({}, 0)
        await task

    asyncio.run(run())
    assert order == ["auth", "publish:0", "subscriber"]
    assert capture_provider_build().attempt_revision == 0


def test_activation_auth_failure_publishes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _auth() -> None:
        raise RuntimeError(_MARKER)

    monkeypatch.setattr("miramedia.auth.runtime.initialize_auth_runtime", _auth)

    async def run() -> None:
        with pytest.raises(RuntimeError):
            await startup.activate_committed_settings_runtime(_GOTIFY_ON, 4)

    asyncio.run(run())
    assert provider_snapshot._snapshot is None
    assert get_local_committed_revision() == 0
    assert MiraMediaConfig().notifications.gotify.enabled is True


# ---- shutdown integration ---------------------------------------------------------


def test_cancelled_api_shutdown_runs_later_cleanup_before_reraising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop_calls = [0]
    original_stop = settings_reload.stop_settings_revision_subscriber

    async def counting_stop() -> None:
        stop_calls[0] += 1
        await original_stop()

    monkeypatch.setattr(
        settings_reload, "stop_settings_revision_subscriber", counting_stop
    )

    async def run() -> None:
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        await open_delivery_health_mailbox()
        publish_delivery_observation(_obs("email"))
        await writer.entered.wait()

        shutdown = asyncio.create_task(
            startup.shutdown_startup(startup.SchedulerContext(), None)
        )
        await asyncio.sleep(0)
        shutdown.cancel()
        await asyncio.sleep(0)
        assert stop_calls[0] == 0
        writer.gate.set()
        with pytest.raises(asyncio.CancelledError):
            await shutdown
        assert stop_calls[0] == 1
        assert writer.cleanups == 1
        assert delivery_health._mailbox is None

    asyncio.run(run())


def test_cancelled_scheduler_settings_shutdown_stops_subscriber_then_reraises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop_calls = [0]

    async def counting_stop() -> None:
        stop_calls[0] += 1

    monkeypatch.setattr(
        settings_reload, "stop_settings_revision_subscriber", counting_stop
    )

    async def run() -> None:
        writer = _install_writer(monkeypatch)
        writer.gate = asyncio.Event()
        await open_delivery_health_mailbox()
        publish_delivery_observation(_obs("email"))
        await writer.entered.wait()

        shutdown = asyncio.create_task(
            startup.shutdown_scheduler_settings_runtime(event_bridge_started=False)
        )
        await asyncio.sleep(0)
        shutdown.cancel()
        await asyncio.sleep(0)
        writer.gate.set()
        with pytest.raises(asyncio.CancelledError):
            await shutdown
        assert stop_calls[0] == 1
        assert writer.cleanups == 1

    asyncio.run(run())
