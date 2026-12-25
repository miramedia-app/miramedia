"""Settings override validation and restart-only field boundaries."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx2
import pytest

from miramedia.config import MiraMediaConfig
from miramedia.notifications.config import EmailConfig
from miramedia.requests.config import SeerrConfig
from miramedia.settings.validation import (
    RESTART_ONLY_OVERRIDE_PATHS,
    SECRET_MASK,
    SettingsValidationError,
    build_merged_validated_config,
    check_incoming_overrides,
    drop_invalid_overrides,
    reject_restart_only_incoming,
    sanitize_export_overrides,
    sanitize_persisted_overrides,
    strip_restart_only_overrides,
)
from miramedia.subtitles.config import BazarrConfig
from miramedia.torrents.config import (
    QbittorrentConfig,
    SabnzbdConfig,
    TransmissionConfig,
)
from tests.fakes.repositories import FakeSettingsRepository
from tests.test_settings_secret_masking import SETTINGS_PREFIX, settings_client


def test_invalid_timezone_is_rejected() -> None:
    with pytest.raises(SettingsValidationError):
        check_incoming_overrides({"misc": {"timezone": "Mars/Phobos"}})


def test_valid_iana_timezone_is_accepted() -> None:
    out = check_incoming_overrides({"misc": {"timezone": "America/New_York"}})
    assert out["misc"]["timezone"] == "America/New_York"


def test_blank_timezone_is_accepted_as_server_default() -> None:
    out = check_incoming_overrides({"misc": {"timezone": ""}})
    assert out["misc"]["timezone"] == ""


def test_string_false_is_not_coerced_to_true() -> None:
    with pytest.raises(SettingsValidationError):
        build_merged_validated_config({"auth": {"email_password_resets": "false"}})


def test_invalid_frontend_url_is_rejected() -> None:
    with pytest.raises(SettingsValidationError):
        build_merged_validated_config({"misc": {"frontend_url": "not-a-valid-url"}})


def test_smtp_allow_self_signed_is_off_by_default_and_reads_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert EmailConfig.model_fields["allow_self_signed"].default is False

    monkeypatch.setenv(
        "MIRAMEDIA_NOTIFICATIONS__SMTP_CONFIG__ALLOW_SELF_SIGNED", "true"
    )
    config = MiraMediaConfig.load_isolated()
    assert config.notifications.smtp_config.allow_self_signed is True


def test_smtp_allow_self_signed_override_is_accepted_and_exported() -> None:
    update = {"notifications": {"smtp_config": {"allow_self_signed": True}}}

    assert check_incoming_overrides(update) == update
    config = build_merged_validated_config(update)
    assert config.notifications.smtp_config.allow_self_signed is True
    assert sanitize_export_overrides(update) == update


def test_unknown_top_level_override_field_is_rejected() -> None:
    with pytest.raises(SettingsValidationError):
        build_merged_validated_config({"misc": {"bogus_field": True}})


def test_valid_frontend_url_is_normalized() -> None:
    config = build_merged_validated_config(
        {"misc": {"frontend_url": "https://app.example.com"}}
    )
    assert str(config.misc.frontend_url).startswith("https://app.example.com")


def test_token_secret_stripped_from_persisted_overrides() -> None:
    overrides = {
        "auth": {
            "token_secret": "a" * 64,
            "email_password_resets": True,
        }
    }
    sanitized = strip_restart_only_overrides(overrides)
    assert "token_secret" not in sanitized.get("auth", {})


def test_token_secret_rejected_at_persist_boundary() -> None:
    overrides = {
        "auth": {
            "token_secret": "a" * 64,
            "email_password_resets": True,
        }
    }
    with pytest.raises(SettingsValidationError):
        sanitize_persisted_overrides(overrides)


def test_token_secret_incoming_is_rejected() -> None:
    with pytest.raises(SettingsValidationError):
        reject_restart_only_incoming({"auth": {"token_secret": "a" * 64}})


def test_preserve_live_token_secret_when_building_snapshot() -> None:
    live = MiraMediaConfig()
    live_secret = live.auth.token_secret
    snapshot = build_merged_validated_config(
        {"auth": {"email_password_resets": True}},
    )
    assert snapshot.auth.token_secret == live_secret


def test_export_strips_token_secret() -> None:
    exported = sanitize_export_overrides(
        {"auth": {"token_secret": "secret", "email_password_resets": True}}
    )
    assert "token_secret" not in exported.get("auth", {})


def test_check_incoming_overrides_rejects_unknown_section_key() -> None:
    with pytest.raises(SettingsValidationError):
        check_incoming_overrides({"bogus": {"x": 1}})


def test_validate_incoming_rejects_unknown_nested_auth_field() -> None:
    with pytest.raises(SettingsValidationError):
        check_incoming_overrides({"auth": {"openid_connect": {"bogus_field": "x"}}})


def test_validate_incoming_rejects_unknown_misc_nested_field() -> None:
    with pytest.raises(SettingsValidationError):
        check_incoming_overrides({"misc": {"naming": {"unknown_key": "value"}}})


def test_a_number_outside_its_limits_is_clamped() -> None:
    config = build_merged_validated_config(
        {
            "misc": {"log_retention_days": -5, "auto_download_interval_hours": 0},
            "imports": {"auto_import_min_confidence": 5},
            "torrents": {"native": {"listen_port_start": 70000}},
        }
    )
    assert config.misc.log_retention_days == 0
    assert config.misc.auto_download_interval_hours == 1
    assert config.imports.auto_import_min_confidence == 1
    assert config.torrents.native.listen_port_start == 65535


def test_a_stored_value_that_this_version_refuses_is_left_out() -> None:
    stored = {
        "misc": {"removed_key": 1, "development": True, "frontend_url": "not a url"},
        "auth": {"session_lifetime": -1},
        "requests": {"native": {"enabled": True}, "max_open_per_user": -1},
    }
    before = copy.deepcopy(stored)

    clean = drop_invalid_overrides(stored)

    assert clean == {
        "misc": {"development": True},
        "requests": {"native": {"enabled": True}},
    }
    assert stored == before
    build_merged_validated_config(clean)


def test_an_unknown_key_of_a_cloudflare_solver_is_an_error() -> None:
    with pytest.raises(SettingsValidationError, match=r"cloudflare\.remote\.endpont"):
        build_merged_validated_config({"cloudflare": {"remote": {"endpont": "x"}}})


def test_old_keys_in_the_configuration_file_do_not_stop_the_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "config.toml"
    file.write_text(
        """
        [watchlists]
        continue_watching = false
        [notifications]
        enabled = true
        [torrents.native]
        download_path = "/data"
        [indexers.native.cloudflare_solver]
        enabled = true
        solver = "byparr"
        [indexers.prowlarr]
        timeout_seconds = 33
        """
    )
    monkeypatch.setitem(MiraMediaConfig.model_config, "toml_file", file)

    config = MiraMediaConfig.load_isolated()

    assert config.playback.continue_watching is False
    assert config.cloudflare.solver == "byparr"
    assert config.cloudflare.enabled is False
    assert config.indexers.timeout_seconds == 33


def test_join_frontend_path_normalizes_slashes() -> None:
    from miramedia.auth.runtime import join_frontend_path

    assert join_frontend_path("http://localhost:8080/", "dashboard") == (
        "http://localhost:8080/dashboard"
    )
    assert join_frontend_path("https://app.example.com", "/dashboard") == (
        "https://app.example.com/dashboard"
    )


def test_clear_path_rejects_restart_only_token_secret() -> None:
    from miramedia.settings.validation import (
        SettingsValidationError,
        reject_restart_only_clear_path,
    )

    with pytest.raises(SettingsValidationError, match="cannot be changed at runtime"):
        reject_restart_only_clear_path(["auth", "token_secret"])


def test_restart_only_paths_include_token_secret() -> None:
    assert ("auth", "token_secret") in RESTART_ONLY_OVERRIDE_PATHS


@pytest.mark.parametrize(
    ("session_lifetime", "accepted"),
    [
        (1, True),
        (60 * 60 * 24 * 366, True),
        (0, False),
        (-1, False),
        (60 * 60 * 24 * 366 + 1, False),
    ],
)
def test_session_lifetime_boundaries_in_settings_validation(
    session_lifetime: int,
    accepted: bool,
) -> None:
    overrides = {"auth": {"session_lifetime": session_lifetime}}
    if accepted:
        config = build_merged_validated_config(overrides)
        assert config.auth.session_lifetime == session_lifetime
        sanitize_persisted_overrides(overrides)
        payload = check_incoming_overrides(overrides)
        assert payload["auth"]["session_lifetime"] == session_lifetime
    else:
        with pytest.raises(SettingsValidationError):
            build_merged_validated_config(overrides)
        with pytest.raises(SettingsValidationError):
            check_incoming_overrides(overrides)


def test_strip_restart_only_is_deep() -> None:
    overrides = copy.deepcopy(
        {"auth": {"token_secret": "x" * 64, "openid_connect": {"enabled": True}}}
    )
    stripped = strip_restart_only_overrides(overrides)
    assert "token_secret" not in stripped["auth"]
    assert stripped["auth"]["openid_connect"]["enabled"] is True


@pytest.mark.parametrize("mode", ["merge", "replace"])
@pytest.mark.parametrize("emails", [["planted@example.com"], [], None])
def test_import_rejects_admin_emails(mode: str, emails: list[str] | None) -> None:
    repo = FakeSettingsRepository(overrides={"misc": {"timezone": "Europe/Paris"}})
    with settings_client(repo=repo) as (client, _repo):
        response = client.post(
            f"{SETTINGS_PREFIX}/import",
            json={"overrides": {"auth": {"admin_emails": emails}}, "mode": mode},
        )

    assert response.status_code == 400
    assert "auth.admin_emails cannot be changed at runtime" in response.json()["detail"]
    assert repo.overrides == {"misc": {"timezone": "Europe/Paris"}}


def test_admin_emails_from_an_earlier_import_have_no_effect() -> None:
    planted = {"auth": {"admin_emails": ["planted@example.com"]}}
    config = build_merged_validated_config(planted)
    assert "planted@example.com" not in config.auth.admin_emails

    repo = FakeSettingsRepository(overrides=planted)
    with settings_client(repo=repo) as (client, _repo):
        response = client.put(
            SETTINGS_PREFIX, json={"misc": {"timezone": "Europe/Paris"}}
        )

    assert response.status_code == 200
    assert repo.overrides == {"misc": {"timezone": "Europe/Paris"}}


_OMITTED = object()
_STORED_CONNECTIONS: dict[str, tuple[str, Any]] = {
    "qbittorrent": (
        "torrents",
        QbittorrentConfig(
            host="http://qb.local",
            port=8443,
            username="admin",
            password="stored-secret",
        ),
    ),
    "transmission": (
        "torrents",
        TransmissionConfig(
            host="tr.local",
            port=9443,
            https_enabled=True,
            path="/private/rpc",
            username="admin",
            password="stored-secret",
        ),
    ),
    "sabnzbd": (
        "torrents",
        SabnzbdConfig(
            host="https://sab.local",
            port=8443,
            base_path="/sab",
            api_key="stored-secret",
        ),
    ),
    "bazarr": (
        "subtitles",
        BazarrConfig(url="https://bazarr.local", api_key="stored-secret"),
    ),
    "seerr": (
        "requests",
        SeerrConfig(url="https://seerr.local", api_key="stored-secret"),
    ),
}


def _send_connection_test(
    monkeypatch: pytest.MonkeyPatch, integration: str, changes: dict[str, object]
) -> tuple[dict[str, Any], str]:
    """Return the answer and everything that the test sent to the network."""
    sent: list[str] = []

    def _request(_session: object, *args: object, **kwargs: object) -> MagicMock:
        sent.append(f"{args} {kwargs}")
        url = kwargs.get("url") or args[1]
        response = MagicMock(status_code=200, text="Ok.", headers={}, url=url)
        if integration == "transmission":
            arguments = {"version": "4.0.6", "rpc-version": 17}
            response.text = json.dumps({"result": "success", "arguments": arguments})
        response.json.return_value = {"version": "1", "arguments": {}}
        return response

    def _handle(_transport: object, request: httpx2.Request) -> httpx2.Response:
        sent.append(f"{request.url} {request.content.decode()}")
        return httpx2.Response(200, json={"version": "1"}, request=request)

    monkeypatch.setattr("requests.Session.request", _request)
    monkeypatch.setattr("httpx2.HTTPTransport.handle_request", _handle)
    section, stored = _STORED_CONNECTIONS[integration]
    monkeypatch.setattr(getattr(MiraMediaConfig(), section), integration, stored)
    config = stored.model_dump(mode="json")
    for name in ("password", "api_key"):
        if name in config:
            config[name] = SECRET_MASK
    config.update(changes)
    with settings_client() as (client, _repo):
        response = client.post(
            f"{SETTINGS_PREFIX}/integrations/{integration}/test",
            json={"config": {k: v for k, v in config.items() if v is not _OMITTED}},
        )
    assert response.status_code == 200
    return response.json(), " ".join(sent)


@pytest.mark.parametrize(
    ("integration", "config"),
    [
        ("seerr", {"url": "http://169.254.169.254/latest"}),
        ("smtp", {"smtp_host": "169.254.169.254"}),
        ("qbittorrent", {"host": "http://[fe80::1]"}),
        ("sabnzbd", {"host": "ftp://sab.example"}),
    ],
)
def test_connection_test_refuses_an_unsafe_address(
    monkeypatch: pytest.MonkeyPatch, integration: str, config: dict[str, object]
) -> None:
    monkeypatch.setattr("socket.socket.connect", MagicMock(side_effect=AssertionError))
    with settings_client() as (client, _repo):
        response = client.post(
            f"{SETTINGS_PREFIX}/integrations/{integration}/test",
            json={"config": config},
        )
    assert response.json()["ok"] is False
    assert "permitted" in response.json()["message"]


@pytest.mark.parametrize(
    ("integration", "changes"),
    [
        ("transmission", {"host": "evil.local"}),
        ("transmission", {"host": _OMITTED}),
        ("transmission", {"port": 9091}),
        ("transmission", {"port": _OMITTED}),
        ("transmission", {"https_enabled": False}),
        ("transmission", {"https_enabled": "false"}),
        ("transmission", {"https_enabled": _OMITTED}),
        ("transmission", {"path": "/other"}),
        ("transmission", {"path": _OMITTED}),
        ("qbittorrent", {"host": "http://evil.local"}),
        ("qbittorrent", {"host": "https://qb.local"}),
        ("qbittorrent", {"host": "qb.local"}),
        ("qbittorrent", {"host": _OMITTED}),
        ("qbittorrent", {"port": _OMITTED}),
        ("qbittorrent", {"port": 9090}),
        ("sabnzbd", {"host": "https://evil.local"}),
        ("sabnzbd", {"host": "http://sab.local"}),
        ("sabnzbd", {"verify_tls": False}),
        ("sabnzbd", {"host": _OMITTED}),
        ("sabnzbd", {"port": _OMITTED}),
        ("sabnzbd", {"base_path": "/other"}),
        ("sabnzbd", {"base_path": _OMITTED}),
        ("bazarr", {"url": "https://evil.local"}),
        ("bazarr", {"url": "http://bazarr.local"}),
        ("seerr", {"url": "https://evil.local"}),
        ("seerr", {"url": "http://seerr.local"}),
    ],
)
def test_connection_test_refuses_the_stored_secret_for_another_target(
    monkeypatch: pytest.MonkeyPatch, integration: str, changes: dict[str, object]
) -> None:
    body, sent = _send_connection_test(monkeypatch, integration, changes)

    assert body["ok"] is False
    assert "re-enter the credential" in body["message"]
    assert sent == ""


@pytest.mark.parametrize(
    "change", [{"allow_self_signed": True}, {"verify_tls": False}, {"use_tls": False}]
)
@pytest.mark.parametrize("integration", sorted(_STORED_CONNECTIONS))
def test_connection_test_refuses_the_stored_secret_without_a_transport_check(
    monkeypatch: pytest.MonkeyPatch, integration: str, change: dict[str, object]
) -> None:
    body, sent = _send_connection_test(monkeypatch, integration, change)

    assert body["ok"] is False
    assert "re-enter the credential" in body["message"]
    assert sent == ""


def test_connection_test_follows_a_stored_transport_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    section, stored = _STORED_CONNECTIONS["sabnzbd"]
    monkeypatch.setitem(
        _STORED_CONNECTIONS,
        "sabnzbd",
        (section, stored.model_copy(update={"verify_tls": False})),
    )

    body, sent = _send_connection_test(monkeypatch, "sabnzbd", {})

    assert body["ok"] is True
    assert "stored-secret" in sent


@pytest.mark.parametrize("integration", sorted(_STORED_CONNECTIONS))
def test_connection_test_uses_the_stored_secret_for_the_same_target(
    monkeypatch: pytest.MonkeyPatch, integration: str
) -> None:
    body, sent = _send_connection_test(monkeypatch, integration, {})

    assert body["ok"] is True
    assert "stored-secret" in sent


def test_connection_test_sends_a_typed_secret_to_another_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body, sent = _send_connection_test(
        monkeypatch,
        "transmission",
        {"https_enabled": False, "path": "/other", "password": "typed-secret"},
    )

    assert body["ok"] is True
    assert "http://" in sent
    assert "tr.local:9443/other" in sent
    assert "typed-secret" in sent
    assert "stored-secret" not in sent


def test_connection_test_ignores_a_masked_secret_that_it_does_not_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    changes: dict[str, object] = {
        "url": "https://new.local",
        "shim_api_key": SECRET_MASK,
    }

    body, sent = _send_connection_test(
        monkeypatch, "bazarr", {**changes, "api_key": "typed-secret"}
    )
    assert body["ok"] is True
    assert "typed-secret" in sent
    assert "stored-secret" not in sent

    body, sent = _send_connection_test(monkeypatch, "bazarr", changes)
    assert body["ok"] is False
    assert sent == ""
