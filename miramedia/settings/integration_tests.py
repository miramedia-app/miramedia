"""Connection/auth test handlers for the settings page integrations.

Each handler receives a typed config pulled from the live form state and returns an
``IntegrationTestResult``. Tests must be best-effort and fail closed — the goal is to give
operators a quick "yes/no" without persisting anything. Avoid long timeouts so a single
broken integration can't block the UI.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
import time
from typing import Annotated, Any

import httpx2
import qbittorrentapi
import requests
import transmission_rpc
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

from miramedia.auth.oauth_identity import (
    OpenIdIssuerResolutionError,
    provider_identity_from_openid_configuration,
)
from miramedia.auth.oidc_client import OIDCConfigurationError, OpenID
from miramedia.core.schemas import ResponseModel
from miramedia.notifications.destination_policy import validate_webhook_url
from miramedia.notifications.utils import open_smtp
from miramedia.notifications.webhook_client import WebhookDestination, deliver_webhook
from miramedia.torrents.backends.sabnzbd_http import SabnzbdApiError, SabnzbdHttpClient
from miramedia.viewing_sync.config import JellyfinViewingSyncConfig
from miramedia.viewing_sync.jellyfin.client import JellyfinClient, JellyfinError
from miramedia.viewing_sync.redact import redact_secret_text

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 8.0

HostStr = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]+$")]
PathStr = Annotated[str, Field(pattern=r"^$|^/[^\s]*$")]


class IntegrationTestResult(ResponseModel):
    ok: bool
    message: str
    latency_ms: int | None = None


def _ok(message: str, started: float) -> IntegrationTestResult:
    return IntegrationTestResult(
        ok=True,
        message=message,
        latency_ms=int((time.monotonic() - started) * 1000),
    )


def _err(message: str, started: float | None = None) -> IntegrationTestResult:
    return IntegrationTestResult(
        ok=False,
        message=message,
        latency_ms=int((time.monotonic() - started) * 1000)
        if started is not None
        else None,
    )


def integration_target(config: BaseModel) -> str:
    """The address that a test connects to, or "" for a fixed public service."""
    for name in ("url", "configuration_endpoint", "host", "smtp_host"):
        if value := getattr(config, name, None):
            return str(value)
    return ""


def _format_config_errors(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()))
        msg = err.get("msg", "invalid value")
        if loc:
            parts.append(f"{loc}: {msg}")
        else:
            parts.append(str(msg))
    return "; ".join(parts)


class SmtpTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str = ""
    use_tls: bool = False
    allow_self_signed: bool = False


class QbittorrentTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    host: str = "localhost"
    port: int = Field(default=8080, ge=1, le=65535)
    username: str = ""
    password: str = ""


class TransmissionTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    host: HostStr = "localhost"
    port: int = Field(default=9091, ge=1, le=65535)
    https_enabled: bool = False
    username: str = ""
    password: str = ""
    path: PathStr = "/transmission/rpc"


class SabnzbdTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    host: str = "http://localhost"
    port: int = Field(default=8080, ge=1, le=65535)
    api_key: str = ""
    base_path: str = "/api"
    verify_tls: bool = True


class ApiKeyTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    api_key: str = ""


class UrlTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: AnyHttpUrl = Field(default=AnyHttpUrl("http://localhost/"))

    @field_validator("url", mode="before")
    @classmethod
    def _default_empty_url(cls, value: object) -> object:
        if value in ("", None):
            return "http://localhost/"
        return value


class BazarrTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: AnyHttpUrl = Field(default=AnyHttpUrl("http://localhost/"))
    api_key: str = ""

    @field_validator("url", mode="before")
    @classmethod
    def _default_empty_url(cls, value: object) -> object:
        if value in ("", None):
            return "http://localhost/"
        return value


class PushoverTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    api_key: str = ""
    user: str = ""


class WebhookTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: str = ""
    signing_secret: str = ""
    allow_private_network: bool = False
    allow_insecure_transport: bool = False


class SeerrTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: AnyHttpUrl = Field(default=AnyHttpUrl("http://localhost/"))
    api_key: str = ""

    @field_validator("url", mode="before")
    @classmethod
    def _default_empty_url(cls, value: object) -> object:
        if value in ("", None):
            return "http://localhost/"
        return value


class OidcTestConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    configuration_endpoint: AnyHttpUrl = Field(default=AnyHttpUrl("http://localhost/"))

    @field_validator("configuration_endpoint", mode="before")
    @classmethod
    def _default_empty_endpoint(cls, value: object) -> object:
        if value in ("", None):
            return "http://localhost/"
        return value


def _request_tls_error(started: float) -> IntegrationTestResult:
    return _err(
        "TLS certificate verification failed — enable 'Allow self-signed certificate' "
        "if this server uses one",
        started,
    )


def _untrusted_certificate_error(service: str, started: float) -> IntegrationTestResult:
    return _err(
        f"TLS certificate verification failed — {service} needs a trusted certificate",
        started,
    )


def _redirect_error(
    service: str, response: requests.Response, started: float
) -> IntegrationTestResult | None:
    """Fail on a redirect, because the real clients do not follow one."""
    if not 300 <= response.status_code < 400:
        return None
    return _err(
        f"{service} answered with a redirect (HTTP {response.status_code}). "
        "Set the configured address to the final address.",
        started,
    )


def _scrub_secret(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "***")
    return text


def _request_failure_message(service: str, exc: BaseException) -> str:
    if isinstance(exc, requests.exceptions.Timeout):
        return f"{service}: connection failed (timeout or unreachable host)"
    if isinstance(exc, requests.exceptions.ConnectionError):
        return f"{service}: connection failed (timeout or unreachable host)"
    if isinstance(exc, requests.exceptions.RequestException):
        return f"{service}: connection failed"
    return f"{service}: connection failed"


def _log_request_exception(
    service: str,
    exc: BaseException,
    *,
    secret: str = "",
) -> None:
    log.debug(
        "%s request failed: %s",
        service,
        _scrub_secret(str(exc), secret),
        exc_info=(type(exc), exc, exc.__traceback__),
    )


# --- SMTP -----------------------------------------------------------------------------
def test_smtp(cfg: SmtpTestConfig) -> IntegrationTestResult:
    if not cfg.smtp_host:
        return _err("smtp_host is required")
    started = time.monotonic()
    try:
        client = open_smtp(
            cfg.smtp_host,
            cfg.smtp_port,
            use_tls=cfg.use_tls,
            allow_self_signed=cfg.allow_self_signed,
            timeout=DEFAULT_TIMEOUT,
        )
        try:
            if cfg.smtp_user and cfg.smtp_password:
                client.login(cfg.smtp_user, cfg.smtp_password)
                return _ok(f"Authenticated as {cfg.smtp_user}", started)
            client.noop()
            return _ok("Connected (no auth provided)", started)
        finally:
            try:
                client.quit()
            except Exception:  # noqa: BLE001, S110
                pass
    except TimeoutError:
        log.debug("SMTP connection failed", exc_info=True)
        return _err("SMTP: connection failed (timeout)", started)
    except ssl.SSLCertVerificationError:
        return _request_tls_error(started)
    except (smtplib.SMTPException, OSError):
        log.debug("SMTP connection failed", exc_info=True)
        return _err("SMTP: connection failed", started)


# --- Torrent clients ------------------------------------------------------------------
def test_qbittorrent(cfg: QbittorrentTestConfig) -> IntegrationTestResult:
    # A module-level import would be circular through miramedia.indexers.schemas.
    from miramedia.torrents.backends.qbittorrent import _refuse_redirect

    started = time.monotonic()
    try:
        # The library makes several attempts, so keep each one short.
        with qbittorrentapi.Client(
            host=cfg.host,
            port=cfg.port,
            username=cfg.username,
            password=cfg.password,
            REQUESTS_ARGS={
                "hooks": {"response": _refuse_redirect},
                "timeout": (3, DEFAULT_TIMEOUT),
            },
            HTTPADAPTER_ARGS={"max_retries": 0},
            FORCE_SCHEME_FROM_HOST=True,
        ) as client:
            return _ok(f"qBittorrent {client.app_version()}", started)
    except qbittorrentapi.LoginFailed:
        return _err("Login failed. Check the username and password.", started)
    except qbittorrentapi.APIConnectionError as exc:
        if exc.response is not None:
            return _redirect_error("qBittorrent", exc.response, started) or _err(
                f"qBittorrent returned HTTP {exc.response.status_code}", started
            )
        cause = exc.__context__ or exc
        if isinstance(cause, requests.exceptions.SSLError):
            return _untrusted_certificate_error("qBittorrent", started)
        _log_request_exception("qBittorrent", exc, secret=cfg.password)
        return _err(_request_failure_message("qBittorrent", cause), started)


def test_transmission(cfg: TransmissionTestConfig) -> IntegrationTestResult:
    started = time.monotonic()
    try:
        # The constructor reads the session, so it connects and logs in.
        client = transmission_rpc.Client(
            host=cfg.host,
            port=cfg.port,
            username=cfg.username,
            password=cfg.password,
            protocol="https" if cfg.https_enabled else "http",
            path=cfg.path,
            timeout=DEFAULT_TIMEOUT,
        )
        return _ok(f"Transmission {client.get_session().version}", started)
    except transmission_rpc.TransmissionAuthError:
        return _err("Authentication failed. Check the username and password.", started)
    except transmission_rpc.TransmissionError as exc:
        if exc.original is not None:
            return _err(
                f"Unexpected response (HTTP {exc.original.status_code})", started
            )
        if isinstance(exc.__cause__, requests.exceptions.SSLError):
            return _untrusted_certificate_error("Transmission", started)
        _log_request_exception("Transmission", exc, secret=cfg.password)
        return _err(
            _request_failure_message("Transmission", exc.__cause__ or exc), started
        )


def test_sabnzbd(cfg: SabnzbdTestConfig) -> IntegrationTestResult:
    started = time.monotonic()
    try:
        with httpx2.Client(verify=cfg.verify_tls, timeout=DEFAULT_TIMEOUT) as http:
            data = SabnzbdHttpClient(
                host=cfg.host,
                port=cfg.port,
                api_key=cfg.api_key,
                base_path=cfg.base_path,
                http_client=http,
            ).version()
    except (ValueError, SabnzbdApiError) as exc:
        return _err(_scrub_secret(str(exc), cfg.api_key), started)
    except (httpx2.HTTPError, httpx2.InvalidURL) as exc:
        if "CERTIFICATE_VERIFY_FAILED" in str(exc):
            return _err(
                "TLS certificate verification failed — set 'verify_tls = false' in "
                "[torrents.sabnzbd] if this server uses a self-signed certificate",
                started,
            )
        _log_request_exception("SABnzbd", exc, secret=cfg.api_key)
        return _err(
            "SABnzbd: connection failed (timeout, unreachable host, or invalid address)",
            started,
        )
    if isinstance(data, dict) and "version" in data:
        return _ok(f"SABnzbd {data['version']}", started)
    return _err("Unexpected SABnzbd response", started)


# --- Metadata providers ---------------------------------------------------------------
def test_tmdb(cfg: ApiKeyTestConfig) -> IntegrationTestResult:
    if not cfg.api_key:
        return _err("api_key is required")
    started = time.monotonic()
    try:
        r = requests.get(
            "https://api.themoviedb.org/3/configuration",
            params={"api_key": cfg.api_key},
            timeout=DEFAULT_TIMEOUT,
        )
        if r.status_code == 200:
            return _ok("TMDB API key valid", started)
        if r.status_code == 401:
            return _err("Invalid TMDB API key (401)", started)
        return _err(f"TMDB returned HTTP {r.status_code}", started)
    except requests.RequestException as exc:
        _log_request_exception("TMDB", exc, secret=cfg.api_key)
        return _err(_request_failure_message("TMDB", exc), started)


def test_tvdb(cfg: ApiKeyTestConfig) -> IntegrationTestResult:
    if not cfg.api_key:
        return _err("api_key is required")
    started = time.monotonic()
    try:
        r = requests.post(
            "https://api4.thetvdb.com/v4/login",
            json={"apikey": cfg.api_key},
            timeout=DEFAULT_TIMEOUT,
        )
        if r.status_code == 200 and r.json().get("status") == "success":
            return _ok("TVDB API key valid", started)
        return _err(f"TVDB returned HTTP {r.status_code}: {r.text[:120]}", started)
    except requests.RequestException as exc:
        _log_request_exception("TVDB", exc, secret=cfg.api_key)
        return _err(_request_failure_message("TVDB", exc), started)


# --- Notification providers -----------------------------------------------------------
def test_gotify(cfg: UrlTestConfig) -> IntegrationTestResult:
    url = str(cfg.url).rstrip("/")
    if not url or url == "http://localhost":
        return _err("url is required")
    started = time.monotonic()
    try:
        r = requests.get(
            f"{url}/version", timeout=DEFAULT_TIMEOUT, allow_redirects=False
        )
        if redirect := _redirect_error("Gotify", r, started):
            return redirect
        if r.status_code == 200:
            try:
                version = r.json().get("version", "?")
            except ValueError:
                version = "?"
            return _ok(f"Gotify {version}", started)
        return _err(f"Gotify returned HTTP {r.status_code}", started)
    except requests.RequestException as exc:
        _log_request_exception("Gotify", exc)
        return _err(_request_failure_message("Gotify", exc), started)


def test_ntfy(cfg: UrlTestConfig) -> IntegrationTestResult:
    # Delivery posts to the exact URL, so a trailing slash must stay.
    url = str(cfg.url)
    if url == "http://localhost/":
        return _err("url is required")
    started = time.monotonic()
    try:
        r = requests.head(url, timeout=DEFAULT_TIMEOUT, allow_redirects=False)
        if redirect := _redirect_error("ntfy", r, started):
            return redirect
        if r.status_code in (200, 405):
            return _ok("Reachable", started)
        return _err(f"ntfy returned HTTP {r.status_code}", started)
    except requests.RequestException as exc:
        _log_request_exception("ntfy", exc)
        return _err(_request_failure_message("ntfy", exc), started)


def test_pushover(cfg: PushoverTestConfig) -> IntegrationTestResult:
    if not cfg.api_key or not cfg.user:
        return _err("api_key and user are required")
    started = time.monotonic()
    try:
        r = requests.post(
            "https://api.pushover.net/1/users/validate.json",
            data={"token": cfg.api_key, "user": cfg.user},
            timeout=DEFAULT_TIMEOUT,
        )
        data = (
            r.json()
            if r.headers.get("content-type", "").startswith("application/json")
            else {}
        )
        if r.status_code == 200 and data.get("status") == 1:
            return _ok("Pushover credentials valid", started)
        errors = data.get("errors") or [f"HTTP {r.status_code}"]
        return _err(f"Pushover: {'; '.join(errors)}", started)
    except requests.RequestException as exc:
        _log_request_exception("Pushover", exc, secret=cfg.api_key)
        return _err(_request_failure_message("Pushover", exc), started)


def test_webhook(cfg: WebhookTestConfig) -> IntegrationTestResult:
    destination = WebhookDestination(
        url=cfg.url,
        signing_secret=cfg.signing_secret,
        allow_private_network=cfg.allow_private_network,
        allow_insecure_transport=cfg.allow_insecure_transport,
    )
    started = time.monotonic()
    decision = validate_webhook_url(
        cfg.url,
        allow_private_network=cfg.allow_private_network,
        allow_insecure_transport=cfg.allow_insecure_transport,
    )
    if not decision.allowed:
        return _err(f"The URL is not permitted: {decision.reason}", started)
    if deliver_webhook("Test", "This is a test message.", destination=destination):
        return _ok("The webhook accepted the test message", started)
    return _err("The webhook did not accept the test message", started)


# --- Subtitles / Requests / OIDC ------------------------------------------------------
def test_bazarr(cfg: BazarrTestConfig) -> IntegrationTestResult:
    url = str(cfg.url).rstrip("/")
    if not url or url == "http://localhost":
        return _err("url is required")
    started = time.monotonic()
    try:
        r = requests.get(
            f"{url}/api/system/status",
            headers={"X-API-KEY": cfg.api_key} if cfg.api_key else {},
            timeout=DEFAULT_TIMEOUT,
            allow_redirects=False,
        )
        if redirect := _redirect_error("Bazarr", r, started):
            return redirect
        if r.status_code == 200:
            return _ok("Bazarr reachable", started)
        if r.status_code == 401:
            return _err("Invalid Bazarr API key (401)", started)
        return _err(f"Bazarr returned HTTP {r.status_code}", started)
    except requests.RequestException as exc:
        _log_request_exception("Bazarr", exc, secret=cfg.api_key)
        return _err(_request_failure_message("Bazarr", exc), started)


def test_seerr(cfg: SeerrTestConfig) -> IntegrationTestResult:
    url = str(cfg.url).rstrip("/")
    if not url or url == "http://localhost":
        return _err("url is required")
    started = time.monotonic()
    try:
        r = requests.get(
            f"{url}/api/v1/status",
            headers={"X-Api-Key": cfg.api_key} if cfg.api_key else {},
            timeout=DEFAULT_TIMEOUT,
            allow_redirects=False,
        )
        if redirect := _redirect_error("Seerr", r, started):
            return redirect
        if r.status_code == 200:
            try:
                version = r.json().get("version", "?")
            except ValueError:
                version = "?"
            return _ok(f"Overseerr/Jellyseerr {version}", started)
        if r.status_code in (401, 403):
            return _err("Invalid API key", started)
        return _err(f"Returned HTTP {r.status_code}", started)
    except requests.RequestException as exc:
        _log_request_exception("Seerr", exc, secret=cfg.api_key)
        return _err(_request_failure_message("Seerr", exc), started)


def test_jellyfin(cfg: JellyfinViewingSyncConfig) -> IntegrationTestResult:
    started = time.monotonic()
    name = "Emby" if cfg.server == "emby" else "Jellyfin"
    try:
        with JellyfinClient(
            url=cfg.url,
            api_key=cfg.api_key,
            timeout_seconds=DEFAULT_TIMEOUT,
            allow_private_network=cfg.allow_private_network,
            allow_insecure_transport=cfg.allow_insecure_transport,
            server=cfg.server,
        ) as client:
            users = client.list_users()
    except JellyfinError as exc:
        return _err(redact_secret_text(str(exc), api_key=cfg.api_key), started)
    except ValueError:
        return _err(f"The server did not answer as a server of {name}.", started)
    return _ok(f"{name} reachable, {len(users)} users", started)


def test_oidc(cfg: OidcTestConfig) -> IntegrationTestResult:
    endpoint = str(cfg.configuration_endpoint)
    if not endpoint or endpoint == "http://localhost/":
        return _err("configuration_endpoint is required")
    started = time.monotonic()
    try:
        # The save builds the same client and derives the same identity.
        client = OpenID(
            client_id="", client_secret="", openid_configuration_endpoint=endpoint
        )
        issuer, _key = provider_identity_from_openid_configuration(
            client.openid_configuration
        )
    except (OIDCConfigurationError, OpenIdIssuerResolutionError) as exc:
        log.debug("OIDC discovery failed", exc_info=True)
        if isinstance(exc.__cause__, httpx2.HTTPStatusError):
            status = exc.__cause__.response.status_code
            return _err(f"Discovery returned HTTP {status}", started)
        return _err(str(exc), started)
    return _ok(f"OIDC issuer: {issuer}", started)


INTEGRATION_EFFECTIVE_PATHS: dict[str, tuple[str, ...]] = {
    "smtp": ("notifications", "smtp_config"),
    "qbittorrent": ("torrents", "qbittorrent"),
    "transmission": ("torrents", "transmission"),
    "sabnzbd": ("torrents", "sabnzbd"),
    "tmdb": ("metadata", "tmdb"),
    "tvdb": ("metadata", "tvdb"),
    "bazarr": ("subtitles", "bazarr"),
    "gotify": ("notifications", "gotify"),
    "ntfy": ("notifications", "ntfy"),
    "pushover": ("notifications", "pushover"),
    "webhook": ("notifications", "webhook"),
    "seerr": ("requests", "seerr"),
    "jellyfin": ("viewing_sync", "jellyfin"),
    "oidc": ("auth", "openid_connect"),
}

HANDLERS: dict[str, tuple[type[BaseModel], Any]] = {
    "smtp": (SmtpTestConfig, test_smtp),
    "qbittorrent": (QbittorrentTestConfig, test_qbittorrent),
    "transmission": (TransmissionTestConfig, test_transmission),
    "sabnzbd": (SabnzbdTestConfig, test_sabnzbd),
    "tmdb": (ApiKeyTestConfig, test_tmdb),
    "tvdb": (ApiKeyTestConfig, test_tvdb),
    "bazarr": (BazarrTestConfig, test_bazarr),
    "gotify": (UrlTestConfig, test_gotify),
    "ntfy": (UrlTestConfig, test_ntfy),
    "pushover": (PushoverTestConfig, test_pushover),
    "webhook": (WebhookTestConfig, test_webhook),
    "seerr": (SeerrTestConfig, test_seerr),
    "jellyfin": (JellyfinViewingSyncConfig, test_jellyfin),
    "oidc": (OidcTestConfig, test_oidc),
}

for _handler in (entry[1] for entry in HANDLERS.values()):
    _handler.__test__ = False  # not pytest tests; API handlers only
