import requests

from miramedia.config import MiraMediaConfig
from miramedia.notifications.schemas import MessageNotification
from miramedia.notifications.service_providers.abstract_notification_service_provider import (
    AbstractNotificationServiceProvider,
)
from miramedia.notifications.utils import (
    POST_TIMEOUT_S,
    post_with_retry,
    sanitize_notification_title,
)


class PushoverNotificationServiceProvider(AbstractNotificationServiceProvider):
    def __init__(self) -> None:
        self.config = MiraMediaConfig().notifications.pushover

    def send_notification(self, message: MessageNotification) -> bool:
        return post_with_retry(
            lambda: requests.post(
                url="https://api.pushover.net/1/messages.json",
                data={
                    "token": self.config.api_key,
                    "user": self.config.user,
                    "message": message.message,
                    "title": "MiraMedia - "
                    + sanitize_notification_title(message.title),
                },
                timeout=POST_TIMEOUT_S,
                allow_redirects=False,
            )
        )
