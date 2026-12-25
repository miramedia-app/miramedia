import base64

import requests

from miramedia.config import MiraMediaConfig
from miramedia.notifications.destination_policy import check_integration_target
from miramedia.notifications.schemas import MessageNotification
from miramedia.notifications.service_providers.abstract_notification_service_provider import (
    AbstractNotificationServiceProvider,
)
from miramedia.notifications.utils import (
    POST_TIMEOUT_S,
    post_with_retry,
    sanitize_notification_title,
)


class NtfyNotificationServiceProvider(AbstractNotificationServiceProvider):
    """
    Ntfy Notification Service Provider
    """

    def __init__(self) -> None:
        self.config = MiraMediaConfig().notifications.ntfy

    def send_notification(self, message: MessageNotification) -> bool:
        check_integration_target(self.config.url or "")
        title = "MiraMedia - " + sanitize_notification_title(message.title)
        if not title.isascii():
            # ntfy decodes RFC 2047: https://docs.ntfy.sh/publish/
            title = f"=?UTF-8?B?{base64.b64encode(title.encode()).decode()}?="
        return post_with_retry(
            lambda: requests.post(
                url=self.config.url,
                data=message.message.encode(encoding="utf-8"),
                headers={"Title": title},
                timeout=POST_TIMEOUT_S,
                allow_redirects=False,
            )
        )
