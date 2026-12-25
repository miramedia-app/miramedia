"""Last external notification adapter result per provider.

Provider threads publish into a process-local mailbox with one slot for each ID. One drain task
on the owning event loop upserts the newest slots. A health write never blocks or
resends a notification. Rows hold only provider id, outcome, a safe exception
class name, the settings revision, a generation and a database timestamp.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Integer,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.orm import Mapped, mapped_column

from miramedia.database import Base
from miramedia.owned_tasks import settle_owned
from miramedia.scheduler_leadership import LEADERSHIP_CHECK_TIMEOUT_SECONDS

log = logging.getLogger(__name__)

ProviderId = Literal["email", "gotify", "ntfy", "pushover", "webhook"]
HealthId = Literal["email", "gotify", "ntfy", "pushover", "webhook", "suppression"]
HealthOutcome = Literal["success", "failure", "suppressed"]

PROVIDER_IDS: tuple[ProviderId, ...] = (
    "email",
    "gotify",
    "ntfy",
    "pushover",
    "webhook",
)
SUPPRESSION_ID: Literal["suppression"] = "suppression"
HEALTH_IDS: tuple[HealthId, ...] = (*PROVIDER_IDS, SUPPRESSION_ID)

ERROR_CLASS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
INVALID_ERROR_CLASS = "InvalidErrorClass"
PROVIDER_RETURNED_FALSE = "ProviderReturnedFalse"

_PROVIDER_OUTCOME_CHECK = (
    "(provider_id IN ('email', 'gotify', 'ntfy', 'pushover', 'webhook') "
    "AND outcome IN ('success', 'failure')) OR "
    "(provider_id = 'suppression' AND outcome = 'suppressed')"
)
_ERROR_CLASS_CHECK = (
    "(outcome = 'failure' AND error_class IS NOT NULL "
    "AND error_class ~ '^[A-Za-z_][A-Za-z0-9_]{0,127}$') OR "
    "(outcome <> 'failure' AND error_class IS NULL)"
)
_ATTEMPT_REVISION_CHECK = "attempt_revision >= 0"
_GENERATION_CHECK = "generation >= 1"


class NotificationDeliveryHealth(Base):
    __tablename__ = "notification_delivery_health"
    __table_args__ = (
        CheckConstraint(
            _PROVIDER_OUTCOME_CHECK,
            name="ck_notification_delivery_health_provider_outcome",
        ),
        CheckConstraint(
            _ERROR_CLASS_CHECK, name="ck_notification_delivery_health_error_class"
        ),
        CheckConstraint(
            _ATTEMPT_REVISION_CHECK,
            name="ck_notification_delivery_health_attempt_revision",
        ),
        CheckConstraint(
            _GENERATION_CHECK, name="ck_notification_delivery_health_generation"
        ),
    )

    provider_id: Mapped[str] = mapped_column(Text, primary_key=True)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    error_class: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


@dataclass(frozen=True, slots=True)
class DeliveryObservation:
    provider_id: HealthId
    outcome: HealthOutcome
    error_class: str | None
    attempt_revision: int


def safe_error_class(exc: BaseException) -> str:
    name = type(exc).__name__
    return name if ERROR_CLASS_RE.fullmatch(name) else INVALID_ERROR_CLASS


def build_delivery_health_upsert(batch: Iterable[DeliveryObservation]) -> Insert:
    """One ordered upsert. The database assigns time and increments generation."""
    by_id = {obs.provider_id: obs for obs in batch}
    rows = [
        {
            "provider_id": by_id[health_id].provider_id,
            "outcome": by_id[health_id].outcome,
            "error_class": by_id[health_id].error_class,
            "attempt_revision": by_id[health_id].attempt_revision,
            "generation": 1,
            "observed_at": func.clock_timestamp(),
        }
        for health_id in HEALTH_IDS
        if health_id in by_id
    ]
    stmt = insert(NotificationDeliveryHealth).values(rows)
    return stmt.on_conflict_do_update(
        index_elements=[NotificationDeliveryHealth.provider_id],
        set_={
            "outcome": stmt.excluded.outcome,
            "error_class": stmt.excluded.error_class,
            "attempt_revision": stmt.excluded.attempt_revision,
            "observed_at": func.clock_timestamp(),
            "generation": NotificationDeliveryHealth.generation + 1,
        },
    )


async def write_delivery_health_batch(
    batch: list[DeliveryObservation],
    own_session_close: Callable[[asyncio.Task[None]], None] | None = None,
) -> None:
    """Upsert one batch in its own background session.

    The session close runs as its own task and is handed to
    ``own_session_close`` before it is awaited. Cancelling this coroutine
    therefore cannot leave an unowned close running, which ``async with``
    (``AsyncSession.__aexit__`` shields a private close task) would.
    """
    from miramedia import database

    factory = database.SessionLocalBackground
    if factory is None:
        msg = "background sessionmaker is not initialised"
        raise RuntimeError(msg)
    session = factory()
    try:
        await session.execute(build_delivery_health_upsert(batch))
        await session.commit()
    finally:
        close = asyncio.get_running_loop().create_task(
            session.close(), name="notification-delivery-health-session-close"
        )
        if own_session_close is not None:
            own_session_close(close)
        await asyncio.wait({close})
        if own_session_close is None and not close.cancelled():
            close.result()


class DeliveryHealthMailbox:
    """One lifespan generation of slots, wakeup and drain on one event loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._lock = threading.Lock()
        self._slots: dict[HealthId, DeliveryObservation] = {}
        self._closed = False
        self._wakeup_pending = False
        self._draining = False
        self._drain_task: asyncio.Task[None] | None = None
        self._cleanup_task: asyncio.Task[None] | None = None
        self._session_closes: set[asyncio.Task[None]] = set()

    def publish(self, observation: DeliveryObservation) -> None:
        """Replace one slot. Schedule at most one wakeup. Never raise."""
        with self._lock:
            if self._closed:
                return
            self._slots[observation.provider_id] = observation
            if self._wakeup_pending or self._draining:
                return
            self._wakeup_pending = True
            try:
                self._loop.call_soon_threadsafe(self._on_wakeup)
            except RuntimeError:
                self._wakeup_pending = False
                self._slots.clear()

    def _take_batch(self) -> list[DeliveryObservation]:
        batch = [self._slots[hid] for hid in HEALTH_IDS if hid in self._slots]
        self._slots.clear()
        return batch

    def _on_wakeup(self) -> None:
        with self._lock:
            if self._closed:
                self._wakeup_pending = False
                self._slots.clear()
                return
            self._wakeup_pending = False
            batch = self._take_batch()
            if not batch:
                return
            self._draining = True
        try:
            self._drain_task = self._loop.create_task(
                self._drain(batch), name="notification-delivery-health-drain"
            )
        except RuntimeError:
            with self._lock:
                self._draining = False
                self._slots.clear()

    async def _drain(self, batch: list[DeliveryObservation]) -> None:
        """Write batches until no newer slot exists. Failed batches are dropped."""
        try:
            while True:
                try:
                    await write_delivery_health_batch(batch, self._own_session_close)
                except Exception as exc:  # noqa: BLE001
                    log.warning(
                        "Notification delivery health write failed (%s)",
                        safe_error_class(exc),
                    )
                with self._lock:
                    if self._closed:
                        self._slots.clear()
                    batch = self._take_batch()
                    if not batch:
                        # Same critical section as the empty check, so a
                        # concurrent publish either lands here or schedules.
                        self._draining = False
                        return
        except BaseException:
            with self._lock:
                self._draining = False
            raise

    def _own_session_close(self, task: asyncio.Task[None]) -> None:
        self._session_closes.add(task)
        task.add_done_callback(self._session_close_done)

    def _session_close_done(self, task: asyncio.Task[None]) -> None:
        self._session_closes.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log.warning(
                "Notification delivery health session close failed (%s)",
                safe_error_class(exc),
            )

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop

    def close_publication(self) -> None:
        with self._lock:
            self._closed = True
            self._slots.clear()

    async def _settle(self) -> None:
        """Bound the first drain wait, then cancel and wait for settlement."""
        drain = self._drain_task
        if drain is None:
            return
        if not drain.done():
            try:
                await asyncio.wait({drain}, timeout=LEADERSHIP_CHECK_TIMEOUT_SECONDS)
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "Notification delivery health drain wait failed (%s)",
                    safe_error_class(exc),
                )
        if not drain.done():
            drain.cancel()
            # No second timeout: wait until the session cleanup has run.
            while not drain.done():
                try:
                    await asyncio.wait({drain})
                except Exception as exc:  # noqa: BLE001
                    log.warning(
                        "Notification delivery health drain cancel failed (%s)",
                        safe_error_class(exc),
                    )
        if not drain.cancelled():
            exc = drain.exception()
            if exc is not None:
                log.warning(
                    "Notification delivery health drain failed (%s)",
                    safe_error_class(exc),
                )
        # A drain cancelled during session close finishes before the close does.
        while pending := {task for task in self._session_closes if not task.done()}:
            await asyncio.wait(pending)

    def cleanup_task(self) -> asyncio.Task[None]:
        """Close publication and return the shared settle task (idempotent)."""
        self.close_publication()
        if self._cleanup_task is None:
            self._cleanup_task = asyncio.get_running_loop().create_task(
                self._settle(), name="notification-delivery-health-close"
            )
        return self._cleanup_task

    def has_live_drain(self) -> bool:
        if any(not task.done() for task in self._session_closes):
            return True
        return self._drain_task is not None and not self._drain_task.done()


_mailbox: DeliveryHealthMailbox | None = None


def delivery_health_loop() -> asyncio.AbstractEventLoop | None:
    """The event loop of the running app, or None outside its lifespan."""
    return _mailbox.loop if _mailbox is not None else None


def publish_delivery_observation(observation: DeliveryObservation) -> None:
    mailbox = _mailbox
    if mailbox is None:
        return
    mailbox.publish(observation)


async def _join_cleanup(task: asyncio.Task[None]) -> asyncio.CancelledError | None:
    """Wait for the shared cleanup. Return this caller's first cancellation."""
    caller_cancelled = await settle_owned(task)
    if not task.cancelled():
        exc = task.exception()
        if exc is not None:
            log.warning(
                "Notification delivery health close failed (%s)",
                safe_error_class(exc),
            )
    return caller_cancelled


async def close_delivery_health_mailbox() -> asyncio.CancelledError | None:
    """Close the current generation and settle its drain.

    Concurrent and repeated closers join the same cleanup. Returns the calling
    task's cancellation when it was cancelled while waiting; the caller
    re-raises it after its own later cleanup.
    """
    global _mailbox
    mailbox = _mailbox
    if mailbox is None:
        return None
    if mailbox.loop is not asyncio.get_running_loop():
        # A drain owned by another loop cannot be awaited from this one.
        mailbox.close_publication()
        if _mailbox is mailbox:
            _mailbox = None
        log.warning("Notification delivery health mailbox from another loop dropped")
        return None
    try:
        task = mailbox.cleanup_task()
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "Notification delivery health close failed (%s)", safe_error_class(exc)
        )
        if _mailbox is mailbox:
            _mailbox = None
        return None
    caller_cancelled = await _join_cleanup(task)
    if _mailbox is mailbox:
        _mailbox = None
    return caller_cancelled


async def open_delivery_health_mailbox() -> None:
    """Allocate this lifespan's mailbox on the running loop.

    A previous generation is settled first; it is never reopened.
    """
    global _mailbox
    if _mailbox is not None:
        cancelled = await close_delivery_health_mailbox()
        if cancelled is not None:
            raise cancelled
    _mailbox = DeliveryHealthMailbox(asyncio.get_running_loop())


def swap_delivery_health_mailbox_for_tests(
    mailbox: DeliveryHealthMailbox | None,
) -> DeliveryHealthMailbox | None:
    global _mailbox
    previous = _mailbox
    _mailbox = mailbox
    return previous
