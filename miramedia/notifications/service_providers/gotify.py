import requests

from miramedia.config import MiraMediaConfig
from miramedia.notifications.destination_policy import check_integration_target
from miramedia.notifications.schemas import MessageNotification
from miramedia.notifications.service_providers.abstract_notification_service_provider import (
    AbstractNotificationServiceProvider,
)
from miramedia.notifications.utils import POST_TIMEOUT_S, post_with_retry


class GotifyNotificationServiceProvider(AbstractNotificationServiceProvider):
    """
    Gotify Notification Service Provider
    """

    def __init__(self) -> None:
        self.config = MiraMediaConfig().notifications.gotify

    def send_notification(self, message: MessageNotification) -> bool:
        api_key = self.config.api_key or ""
        check_integration_target(self.config.url or "")
        return post_with_retry(
            lambda: requests.post(
                url=f"{(self.config.url or '').rstrip('/')}/message",
                headers={"X-Gotify-Key": api_key},
                json={
                    "message": message.message,
                    "title": message.title,
                },
                timeout=POST_TIMEOUT_S,
                allow_redirects=False,
            )
        )
