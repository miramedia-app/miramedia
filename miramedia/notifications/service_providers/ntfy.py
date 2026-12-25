import requests

from miramedia.config import MiraMediaConfig
from miramedia.notifications.destination_policy import check_integration_target
from miramedia.notifications.schemas import MessageNotification
from miramedia.notifications.service_providers.abstract_notification_service_provider import (
    AbstractNotificationServiceProvider,
)
from miramedia.notifications.utils import sanitize_notification_title


class NtfyNotificationServiceProvider(AbstractNotificationServiceProvider):
    """
    Ntfy Notification Service Provider
    """

    def __init__(self) -> None:
        self.config = MiraMediaConfig().notifications.ntfy

    def send_notification(self, message: MessageNotification) -> bool:
        check_integration_target(self.config.url or "")
        response = requests.post(
            url=self.config.url,
            data=message.message.encode(encoding="utf-8"),
            headers={
                "Title": "MiraMedia - " + sanitize_notification_title(message.title),
            },
            timeout=60,
            allow_redirects=False,
        )
        if response.status_code not in range(200, 300):
            return False
        return True
