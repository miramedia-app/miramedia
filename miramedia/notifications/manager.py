"""
Notification Manager - Orchestrates sending notifications through all configured service providers
"""

import logging
import os
import threading
from time import monotonic

from miramedia.config import MiraMediaConfig
from miramedia.notifications.delivery_health import (
    PROVIDER_RETURNED_FALSE,
    SUPPRESSION_ID,
    DeliveryObservation,
    HealthId,
    HealthOutcome,
    publish_delivery_observation,
    safe_error_class,
)
from miramedia.notifications.provider_snapshot import (
    ProviderBuildCapture,
    capture_provider_build,
    ensure_provider_build_snapshot,
    provider_id_for,
)
from miramedia.notifications.schemas import MessageNotification

logger = logging.getLogger(__name__)

_SUPPRESS_WINDOW_S = float(os.environ.get("MIRAMEDIA_NOTIFY_SUPPRESS_SECONDS", "900"))
_MAX_RECENT_SENDS = 256


def _record(
    provider_id: HealthId,
    outcome: HealthOutcome,
    error_class: str | None,
    attempt_revision: int,
) -> None:
    """Publish one health observation. Never raise into the send path."""
    try:
        publish_delivery_observation(
            DeliveryObservation(
                provider_id=provider_id,
                outcome=outcome,
                error_class=error_class,
                attempt_revision=attempt_revision,
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Notification delivery health publish failed (%s)",
            safe_error_class(exc),
        )


class NotificationManager:
    """
    Manages and orchestrates notifications across all configured service providers.
    """

    def __init__(self) -> None:
        self._suppress_lock = threading.Lock()
        self._recent_sends: dict[tuple[str, str], float] = {}
        self._suppressed_counts: dict[tuple[str, str], int] = {}

    def _capture(self) -> ProviderBuildCapture:
        injected = getattr(self, "providers", None)
        if injected is None:
            ensure_provider_build_snapshot()
        return capture_provider_build(None if injected is None else tuple(injected))

    def _prune_recent_sends(self, now: float) -> None:
        if len(self._recent_sends) <= _MAX_RECENT_SENDS:
            return
        cutoff = now - _SUPPRESS_WINDOW_S
        stale = [key for key, sent_at in self._recent_sends.items() if sent_at < cutoff]
        for key in stale:
            del self._recent_sends[key]
            self._suppressed_counts.pop(key, None)

    def send_notification(self, title: str, message: str) -> None:
        # NotificationService writes the inbox. This sends to external providers only.
        dedup_key = (title, message)
        now = monotonic()

        capture = self._capture()
        providers = capture.providers
        revision = capture.attempt_revision
        if not providers:
            return

        with self._suppress_lock:
            last_sent = self._recent_sends.get(dedup_key, float("-inf"))
            if now - last_sent < _SUPPRESS_WINDOW_S:
                self._suppressed_counts[dedup_key] = (
                    self._suppressed_counts.get(dedup_key, 0) + 1
                )
                suppressed_now = True
            else:
                suppressed_now = False
                suppressed = self._suppressed_counts.pop(dedup_key, 0)
                self._recent_sends[dedup_key] = now
                self._prune_recent_sends(now)

        if suppressed_now:
            _record(SUPPRESSION_ID, "suppressed", None, revision)
            return

        prefix = (MiraMediaConfig().notifications.subject_prefix or "").strip()
        if prefix:
            title = f"{prefix} {title}"

        if suppressed:
            window_minutes = int(_SUPPRESS_WINDOW_S / 60)
            message = (
                f"{message} (+{suppressed} similar suppressed in the last "
                f"{window_minutes} min)"
            )

        notification = MessageNotification(title=title, message=message)

        delivered = False
        for provider in providers:
            provider_name = provider.__class__.__name__
            provider_id = provider_id_for(provider)
            try:
                success = provider.send_notification(notification)
                if success:
                    logger.info("Notification sent successfully via %s", provider_name)
                else:
                    logger.warning("Failed to send notification via %s", provider_name)

            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Error sending notification via %s: %s",
                    provider_name,
                    exc.__class__.__name__,
                )
                if provider_id is not None:
                    _record(provider_id, "failure", safe_error_class(exc), revision)
                continue

            delivered = delivered or success
            if provider_id is None:
                continue
            if success:
                _record(provider_id, "success", None, revision)
            else:
                _record(provider_id, "failure", PROVIDER_RETURNED_FALSE, revision)

        if not delivered:
            # Nobody got this message, so the next equal one must go out.
            with self._suppress_lock:
                self._recent_sends.pop(dedup_key, None)

    def get_configured_providers(self) -> list[str]:
        return [provider.__class__.__name__ for provider in self._capture().providers]

    def is_configured(self) -> bool:
        return len(self._capture().providers) > 0


notification_manager = NotificationManager()
