import logging
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from miramedia.config import MiraMediaConfig
from miramedia.notifications.destination_policy import check_integration_target

log = logging.getLogger(__name__)

IMPLICIT_TLS_PORT = 465


def sanitize_notification_title(title: str) -> str:
    """Strip CR/LF and other control chars so titles are header-safe."""
    return "".join(ch for ch in title if ch >= " " and ch != "\x7f")


def open_smtp(
    host: str,
    port: int,
    *,
    use_tls: bool,
    allow_self_signed: bool,
    timeout: float,
) -> smtplib.SMTP:
    """Connect to the mail server: implicit TLS on port 465, STARTTLS elsewhere.

    Without ``use_tls`` the connection is plain text.
    """
    check_integration_target(host)
    if not use_tls:
        return smtplib.SMTP(host, port, timeout=timeout)

    # smtplib checks no certificate unless it gets a context.
    context = ssl.create_default_context()
    if allow_self_signed:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE

    if port == IMPLICIT_TLS_PORT:
        return smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
    client = smtplib.SMTP(host, port, timeout=timeout)
    try:
        client.starttls(context=context)
    except BaseException:
        client.close()
        raise
    return client


def send_email(subject: str, html: str, addressee: str) -> None:
    email_conf = MiraMediaConfig().notifications.smtp_config
    message = MIMEMultipart()
    message["From"] = email_conf.from_email
    message["To"] = addressee
    message["Subject"] = str(subject)
    message.attach(MIMEText(html, "html"))

    with open_smtp(
        email_conf.smtp_host,
        email_conf.smtp_port,
        use_tls=email_conf.use_tls,
        allow_self_signed=email_conf.allow_self_signed,
        timeout=60,
    ) as server:
        server.login(email_conf.smtp_user, email_conf.smtp_password)
        server.sendmail(email_conf.from_email, addressee, message.as_string())

    # The recipient address shows who has an account, so keep it out of the log.
    log.info("Successfully sent email to 1 recipient with subject: %s", subject)
