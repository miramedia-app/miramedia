"""Immutable notification provider tuple labelled with its settings revision.

Settings apply paths publish a NEW tuple after their required steps succeed.
Senders capture the tuple and its revision together, so an older capture keeps
its original provider objects (and their config sections) while a newer apply
publishes.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

from miramedia.config import MiraMediaConfig
from miramedia.notifications.delivery_health import ProviderId
from miramedia.notifications.service_providers.abstract_notification_service_provider import (
    AbstractNotificationServiceProvider,
)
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
from miramedia.notifications.service_providers.webhook import (
    WebhookNotificationServiceProvider,
)
from miramedia.settings.service import _live_apply_lock

logger = logging.getLogger(__name__)

_PROVIDER_IDS_BY_CLASS: dict[type, ProviderId] = {
    EmailNotificationServiceProvider: "email",
    GotifyNotificationServiceProvider: "gotify",
    NtfyNotificationServiceProvider: "ntfy",
    PushoverNotificationServiceProvider: "pushover",
    WebhookNotificationServiceProvider: "webhook",
}


@dataclass(frozen=True, slots=True)
class ProviderBuildCapture:
    providers: tuple[AbstractNotificationServiceProvider, ...]
    attempt_revision: int


_snapshot: ProviderBuildCapture | None = None
_snapshot_lock = threading.Lock()


def provider_id_for(provider: object) -> ProviderId | None:
    """Known adapter id; unknown (injected) classes have none."""
    return _PROVIDER_IDS_BY_CLASS.get(type(provider))


def _build_providers() -> tuple[AbstractNotificationServiceProvider, ...]:
    config = MiraMediaConfig().notifications
    enabled: list[type[AbstractNotificationServiceProvider]] = [
        provider
        for provider, section in (
            (EmailNotificationServiceProvider, config.email_notifications),
            (GotifyNotificationServiceProvider, config.gotify),
            (NtfyNotificationServiceProvider, config.ntfy),
            (PushoverNotificationServiceProvider, config.pushover),
            (WebhookNotificationServiceProvider, config.webhook),
        )
        if section.enabled
    ]
    providers: list[AbstractNotificationServiceProvider] = []
    for provider in enabled:
        try:
            providers.append(provider())
        except Exception:
            logger.exception("Failed to initialize %s", provider.__name__)

    logger.debug("Initialized %d notification providers", len(providers))
    return tuple(providers)


def ensure_provider_build_snapshot() -> None:
    """Publish providers from live config once when no snapshot exists yet.

    API and scheduler lifespans publish during startup; standalone sends use
    this path so enabled providers are never skipped in a fresh process.
    """
    with _snapshot_lock:
        if _snapshot is not None:
            return
    from miramedia.settings.reload import get_local_committed_revision

    publish_provider_build_snapshot(get_local_committed_revision())


def publish_provider_build_snapshot(revision: int) -> None:
    """Build a new tuple from live config and label it with ``revision``.

    A failure outside per-provider construction leaves the previous pair in
    place and propagates.
    """
    global _snapshot
    with _live_apply_lock:
        providers = _build_providers()
        with _snapshot_lock:
            _snapshot = ProviderBuildCapture(
                providers=providers, attempt_revision=revision
            )


def capture_provider_build(
    injected: tuple[AbstractNotificationServiceProvider, ...] | None = None,
) -> ProviderBuildCapture:
    """Return one consistent (providers, revision) pair.

    Injected providers are returned with the published revision and never
    stored. With nothing published, the tuple is empty.
    """
    with _snapshot_lock:
        published = _snapshot
    revision = published.attempt_revision if published is not None else 0
    if injected is not None:
        return ProviderBuildCapture(providers=injected, attempt_revision=revision)
    if published is None:
        return ProviderBuildCapture(providers=(), attempt_revision=0)
    return published


def swap_provider_snapshot_for_tests(
    snapshot: ProviderBuildCapture | None,
) -> ProviderBuildCapture | None:
    global _snapshot
    with _snapshot_lock:
        previous = _snapshot
        _snapshot = snapshot
    return previous
