from miramedia.config import MiraMediaConfig
from miramedia.notifications.schemas import MessageNotification
from miramedia.notifications.service_providers.abstract_notification_service_provider import (
    AbstractNotificationServiceProvider,
)
from miramedia.notifications.webhook_client import WebhookDestination, deliver_webhook


class WebhookNotificationServiceProvider(AbstractNotificationServiceProvider):
    """Post a signed JSON message to a URL. See ``envelope_signing``."""

    def __init__(self) -> None:
        self.config = MiraMediaConfig().notifications.webhook

    def send_notification(self, message: MessageNotification) -> bool:
        return deliver_webhook(
            message.title,
            message.message,
            destination=WebhookDestination(
                url=self.config.url or "",
                signing_secret=self.config.signing_secret or "",
                allow_private_network=self.config.allow_private_network,
                allow_insecure_transport=self.config.allow_insecure_transport,
            ),
        )
