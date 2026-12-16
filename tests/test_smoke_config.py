"""DB-free roundtrip tests for miramedia.smoke.config.write_smoke_config."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from miramedia.smoke.config import _toml_string, write_smoke_config

_SURROGATE_ERROR = "TOML strings must not contain UTF-16 surrogate code points"


class RecordingPath:
    """Minimal Path stand-in for path strings that must not touch the filesystem."""

    def __init__(self, text: str) -> None:
        self._text = text

    def __truediv__(self, name: str) -> RecordingPath:
        return RecordingPath(f"{self._text}/{name}")

    def __str__(self) -> str:
        return self._text

    def mkdir(self, *_args: object, **_kwargs: object) -> None:
        return None


def _default_write_kwargs(
    tmp_path: Path,
    *,
    frontend_url: str = "http://127.0.0.1:3000",
    database_host: str = "127.0.0.1",
    database_user: str = "smoke_user",
    db_credential: str = "smoke-test-credential",
    database_name: str = "miramedia_smoke_test",
    token_secret: str = "a" * 64,
    data_root: Path | RecordingPath | None = None,
) -> dict[str, object]:
    root = data_root if data_root is not None else tmp_path / "data"
    return {
        "config_dir": tmp_path / "config",
        "frontend_url": frontend_url,
        "database_host": database_host,
        "database_port": 5432,
        "database_user": database_user,
        "database_password": db_credential,
        "database_name": database_name,
        "data_root": root,
        "token_secret": token_secret,
    }


def _parse_written_config(config_path: Path) -> dict[str, object]:
    return tomllib.loads(config_path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "scalar",
    [
        pytest.param("", id="empty"),
        pytest.param('"', id="double-quote"),
        pytest.param("'", id="single-quote"),
        pytest.param("\\", id="backslash"),
        pytest.param("\\n", id="backslash-n-literal"),
        pytest.param("\n", id="newline"),
        pytest.param("\r", id="carriage-return"),
        pytest.param("\t", id="tab"),
        pytest.param("\x01", id="c0-control"),
        pytest.param("\x7f", id="delete"),
        pytest.param("café", id="accented"),
        pytest.param("e\u0301", id="combining"),
        pytest.param("\U0001f600", id="non-bmp"),
    ],
)
def test_dynamic_scalars_roundtrip_through_writer(tmp_path: Path, scalar: str) -> None:
    kwargs = _default_write_kwargs(
        tmp_path,
        frontend_url=scalar,
        database_host=scalar,
        database_user=scalar,
        db_credential=scalar,
        database_name=scalar,
        token_secret=scalar,
    )
    config_path = write_smoke_config(**kwargs)  # type: ignore[arg-type]
    parsed = _parse_written_config(config_path)
    assert parsed["misc"]["frontend_url"] == scalar
    assert parsed["misc"]["cors_urls"] == [scalar]
    assert parsed["database"]["host"] == scalar
    assert parsed["database"]["user"] == scalar
    assert parsed["database"]["password"] == scalar
    assert parsed["database"]["dbname"] == scalar
    assert parsed["auth"]["token_secret"] == scalar


@pytest.mark.parametrize(
    "dirname",
    [
        pytest.param("dir with spaces", id="spaces"),
        pytest.param("café-media", id="unicode-name"),
    ],
)
def test_data_path_fields_roundtrip_on_real_tmp_path(
    tmp_path: Path, dirname: str
) -> None:
    data_root = tmp_path / dirname
    kwargs = _default_write_kwargs(tmp_path, data_root=data_root)
    config_path = write_smoke_config(**kwargs)  # type: ignore[arg-type]
    parsed = _parse_written_config(config_path)
    assert parsed["misc"]["image_directory"] == str(data_root / "images")
    assert parsed["misc"]["show_directory"] == str(data_root / "shows")
    assert parsed["misc"]["movie_directory"] == str(data_root / "movies")
    assert parsed["misc"]["torrent_directory"] == str(data_root / "torrents")


@pytest.mark.parametrize(
    "root_text",
    [
        pytest.param('recording/root"quote', id="quote-in-path"),
        pytest.param("recording/back\\slash", id="backslash-in-path"),
    ],
)
def test_data_path_fields_roundtrip_with_recording_path(
    tmp_path: Path, root_text: str
) -> None:
    data_root = RecordingPath(root_text)
    kwargs = _default_write_kwargs(tmp_path, data_root=data_root)
    config_path = write_smoke_config(**kwargs)  # type: ignore[arg-type]
    parsed = _parse_written_config(config_path)
    assert parsed["misc"]["image_directory"] == str(data_root / "images")
    assert parsed["misc"]["show_directory"] == str(data_root / "shows")
    assert parsed["misc"]["movie_directory"] == str(data_root / "movies")
    assert parsed["misc"]["torrent_directory"] == str(data_root / "torrents")


def test_toml_string_encodes_controls_and_delete() -> None:
    chars = "".join(chr(code) for code in range(0x20)) + "\x7f"
    encoded = _toml_string(chars)
    parsed = tomllib.loads(f"value = {encoded}")
    assert parsed["value"] == chars


def test_toml_string_preserves_non_bmp_without_ascii_escapes() -> None:
    text = "\U0001f600"
    encoded = _toml_string(text)
    assert "\\u" not in encoded
    parsed = tomllib.loads(f"value = {encoded}")
    assert parsed["value"] == text


@pytest.mark.parametrize("code", [0xD800, 0xDBFF, 0xDC00, 0xDFFF])
def test_toml_string_rejects_surrogates(code: int) -> None:
    invalid = chr(code)
    with pytest.raises(ValueError, match=_SURROGATE_ERROR) as exc_info:
        _toml_string(invalid)
    assert invalid not in str(exc_info.value)


def test_writer_rejects_surrogates_without_writing_config(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_path = config_dir / "config.toml"
    sentinel = "unchanged sentinel content\n"
    config_path.write_text(sentinel, encoding="utf-8")
    invalid = "\ud800"
    kwargs = _default_write_kwargs(tmp_path, db_credential=invalid)
    with pytest.raises(ValueError, match=_SURROGATE_ERROR) as exc_info:
        write_smoke_config(**kwargs)  # type: ignore[arg-type]
    assert invalid not in str(exc_info.value)
    assert config_path.read_text(encoding="utf-8") == sentinel


def test_smoke_config_defaults_and_layout(tmp_path: Path) -> None:
    kwargs = _default_write_kwargs(tmp_path)
    data_root = kwargs["data_root"]
    assert isinstance(data_root, Path)
    config_path = write_smoke_config(**kwargs)  # type: ignore[arg-type]
    assert config_path == tmp_path / "config" / "config.toml"
    for subdir in ("images", "shows", "movies", "torrents"):
        assert (data_root / subdir).is_dir()

    parsed = _parse_written_config(config_path)
    misc = parsed["misc"]
    assert misc["development"] is True
    assert misc["cors_urls"] == [kwargs["frontend_url"]]
    assert misc["completed_torrent_path"] == ""
    assert misc["incomplete_torrent_path"] == ""
    assert parsed["database"]["port"] == 5432
    assert parsed["auth"]["email_password_resets"] is False
    assert parsed["torrents"]["native"]["enabled"] is False
    assert parsed["indexers"]["native"]["enabled"] is False
    assert parsed["metadata"]["native"]["enabled"] is False
    assert parsed["cloudflare"]["enabled"] is False
    assert parsed["notifications"]["native"]["enabled"] is False
