"""Only ``MIRAMEDIA_`` names may set a configuration value."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from miramedia.config import LibraryItem, MiraMediaConfig

REPO_ROOT = Path(__file__).resolve().parents[1]

# The tables omit most keys on purpose: an omitted key is where a stray
# environment variable could take effect.
_CONFIG_TOML = """
[misc]
[[misc.show_libraries]]
name = "Anime"
path = "/data/anime"

[auth]
token_secret = "0123456789abcdef0123456789abcdef"

[database]
host = "db"

[notifications.smtp_config]
smtp_host = "mail.example.com"

[torrents.sabnzbd]
enabled = true

[indexers]
[[indexers.title_scoring_rules]]
name = "Example"
keywords = ["example"]

[[indexers.indexer_flag_scoring_rules]]
name = "Freeleech"
flags = ["freeleech"]
"""


def _load_config(tmp_path: Path, environment: dict[str, str]) -> dict[str, Any]:
    """Load the configuration in a new process, because defaults are built on import."""
    config_file = tmp_path / "config.toml"
    config_file.write_text(_CONFIG_TOML, encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from miramedia.config import MiraMediaConfig as C; print(C().model_dump_json())",
        ],
        cwd=REPO_ROOT,
        env={
            "MIRAMEDIA_CONFIG_FILE": str(config_file),
            "MIRAMEDIA_LOG_FILE": "/dev/null",
            **environment,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout)


def test_unprefixed_variables_of_the_host_do_not_change_settings(
    tmp_path: Path,
) -> None:
    config = _load_config(
        tmp_path,
        {
            "ALLOW_SELF_SIGNED": "true",
            # Documented operational variables that share a name with a setting.
            "BASE_PATH": "/media",
            "PORT": "9000",
            "HOST": "other.example.com",
            "USER": "root",
            "PASSWORD": "from-host",
            "PATH": "/usr/bin",
        },
    )

    assert config["notifications"]["smtp_config"]["allow_self_signed"] is False
    assert config["database"] == {
        "host": "db",
        "port": 5432,
        "user": "miramedia",
        "password": "miramedia",
        "dbname": "miramedia",
    }
    assert config["torrents"]["sabnzbd"]["base_path"] == "/api"
    assert config["torrents"]["qbittorrent"]["host"] == "localhost"
    assert config["torrents"]["qbittorrent"]["port"] == 8080
    assert config["torrents"]["qbittorrent"]["password"] == "admin"
    assert config["torrents"]["transmission"]["path"] == "/transmission/rpc"
    assert config["notifications"]["pushover"]["user"] is None


def test_no_setting_reads_its_unprefixed_name(tmp_path: Path) -> None:
    sections = MiraMediaConfig.model_json_schema()["$defs"].values()
    names = {
        name.upper() for section in sections for name in section.get("properties", {})
    }
    assert {"ALLOW_SELF_SIGNED", "BASE_PATH", "TOKEN_SECRET"} <= names

    assert _load_config(tmp_path, dict.fromkeys(names, "stray")) == _load_config(
        tmp_path, {}
    )


def test_prefixed_variables_override_defaults_and_the_file(tmp_path: Path) -> None:
    config = _load_config(
        tmp_path,
        {
            "MIRAMEDIA_DATABASE__HOST": "db.example.com",
            "MIRAMEDIA_MISC__DEVELOPMENT": "TRUE",
            "MIRAMEDIA_MISC__CORS_URLS": '["http://localhost:5555"]',
            "MIRAMEDIA_AUTH__OPENID_CONNECT__CLIENT_SECRET": "from-provider",
            "MIRAMEDIA_TORRENTS__NATIVE__LISTEN_PORT_START": "6891",
            "MIRAMEDIA_NOTIFICATIONS__SMTP_CONFIG__ALLOW_SELF_SIGNED": "true",
            "MIRAMEDIA_CLOUDFLARE__REMOTE__ENDPOINT": "http://chrome:9222",
        },
    )

    assert config["database"]["host"] == "db.example.com"
    assert config["misc"]["development"] is True
    assert config["misc"]["cors_urls"] == ["http://localhost:5555"]
    assert config["auth"]["openid_connect"]["client_secret"] == "from-provider"
    assert config["torrents"]["native"]["listen_port_start"] == 6891
    smtp = config["notifications"]["smtp_config"]
    assert smtp["allow_self_signed"] is True
    assert smtp["smtp_host"] == "mail.example.com"
    assert config["cloudflare"]["remote"]["endpoint"] == "http://chrome:9222"


def test_library_without_a_path_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")

    with pytest.raises(ValidationError, match="path"):
        LibraryItem.model_validate({"name": "Anime"})
