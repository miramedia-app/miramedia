# ruff: noqa: RUF012 -- pydantic copies mutable defaults; ruff cannot see the base class.
from miramedia.settings_base import NotNegative, Port, SettingsSection


class EmailConfig(SettingsSection):
    smtp_host: str = ""
    smtp_port: Port = 587
    smtp_user: str = ""
    smtp_password: str = ""
    from_email: str = ""
    use_tls: bool = False
    # Skip the certificate and host name check. The connection stays encrypted.
    allow_self_signed: bool = False


class EmailNotificationsConfig(SettingsSection):
    enabled: bool = False
    emails: list[str] = []  # the email addresses to send notifications to


class GotifyConfig(SettingsSection):
    enabled: bool = False
    api_key: str | None = None
    url: str | None = (
        None  # e.g. https://gotify.example.com (note lack of trailing slash)
    )


class NtfyConfig(SettingsSection):
    enabled: bool = False
    url: str | None = (
        None  # e.g. https://ntfy.sh/your-topic (note lack of trailing slash)
    )


class PushoverConfig(SettingsSection):
    enabled: bool = False
    api_key: str | None = None
    user: str | None = None


class WebhookConfig(SettingsSection):
    enabled: bool = False
    url: str | None = None
    # Signs each message, so that the receiver can check the sender.
    signing_secret: str | None = None
    allow_private_network: bool = False
    allow_insecure_transport: bool = False


class NativeNotificationConfig(SettingsSection):
    enabled: bool = True  # In-app notifications page and bell icon
    retention_days: NotNegative = 30  # Delete read notifications older than this


class NotificationConfig(SettingsSection):
    subject_prefix: str = (
        ""  # Optional prefix prepended to every notification title, e.g. "[MiraMedia]".
    )
    native: NativeNotificationConfig = NativeNotificationConfig()
    smtp_config: EmailConfig = EmailConfig()
    email_notifications: EmailNotificationsConfig = EmailNotificationsConfig()
    gotify: GotifyConfig = GotifyConfig()
    ntfy: NtfyConfig = NtfyConfig()
    pushover: PushoverConfig = PushoverConfig()
    webhook: WebhookConfig = WebhookConfig()
