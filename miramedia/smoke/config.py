"""Minimal config.toml writer for the disposable smoke stack."""

from __future__ import annotations

import json
from pathlib import Path

_SURROGATE_ERROR = "TOML strings must not contain UTF-16 surrogate code points"


def _toml_string(value: str) -> str:
    for char in value:
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            raise ValueError(_SURROGATE_ERROR)
    encoded = json.dumps(value, ensure_ascii=False)
    return encoded.replace("\x7f", "\\u007f")


def write_smoke_config(
    *,
    config_dir: Path,
    frontend_url: str,
    database_host: str,
    database_port: int,
    database_user: str,
    database_password: str,
    database_name: str,
    data_root: Path,
    token_secret: str,
) -> Path:
    """Write a throwaway config that never enables bootstrap admin emails."""
    config_dir.mkdir(parents=True, exist_ok=True)
    for subdir in ("images", "shows", "movies", "torrents"):
        (data_root / subdir).mkdir(parents=True, exist_ok=True)

    encoded_frontend = _toml_string(frontend_url)
    encoded_host = _toml_string(database_host)
    encoded_user = _toml_string(database_user)
    encoded_password = _toml_string(database_password)
    encoded_dbname = _toml_string(database_name)
    encoded_token_secret = _toml_string(token_secret)
    encoded_image_dir = _toml_string(str(data_root / "images"))
    encoded_show_dir = _toml_string(str(data_root / "shows"))
    encoded_movie_dir = _toml_string(str(data_root / "movies"))
    encoded_torrent_dir = _toml_string(str(data_root / "torrents"))

    content = f"""\
[misc]
frontend_url = {encoded_frontend}
cors_urls = [{encoded_frontend}]
development = true
image_directory = {encoded_image_dir}
show_directory = {encoded_show_dir}
movie_directory = {encoded_movie_dir}
torrent_directory = {encoded_torrent_dir}
completed_torrent_path = ""
incomplete_torrent_path = ""

[database]
host = {encoded_host}
port = {database_port}
user = {encoded_user}
password = {encoded_password}
dbname = {encoded_dbname}

[auth]
token_secret = {encoded_token_secret}
email_password_resets = false

[torrents.native]
enabled = false

[indexers.native]
enabled = false

[metadata.native]
enabled = false

[cloudflare]
enabled = false

[notifications.native]
enabled = false
"""
    config_path = config_dir / "config.toml"
    config_path.write_text(content, encoding="utf-8")
    return config_path
