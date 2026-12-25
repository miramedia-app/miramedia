"""Every config key must be in ``config.example.toml``, live or commented."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel

from miramedia.config import MiraMediaConfig
from miramedia.settings.validation import nested_model_type

_EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"

# A provider table shows only the keys that the provider needs.
_PROVIDER_CREDENTIALS = {"username", "password", "api_key"}
# The guide "Authentication" explains this old key.
_OLD_KEYS = {"auth.admin_emails"}


def _example_keys() -> dict[str, set[str]]:
    """Keys of each table, live or commented."""
    tables: dict[str, set[str]] = {}
    keys: set[str] = set()
    for line in _EXAMPLE.read_text(encoding="utf-8").splitlines():
        text = line.strip().lstrip("#").strip()
        if table := re.match(r"\[+([\w.]+)\]+", text):
            keys = tables.setdefault(table[1], set())
        elif key := re.match(r"(\w+)\s*=", text):
            keys.add(key[1])
    return tables


def _config_keys(model: type[BaseModel], path: str = "") -> Iterator[tuple[str, str]]:
    """Each (table, key) of the config, without the tables themselves."""
    for name, field in model.model_fields.items():
        nested = nested_model_type(field.annotation)
        if nested is not None:
            yield from _config_keys(nested, f"{path}.{name}".lstrip("."))
        else:
            yield path, name


def test_every_config_key_is_in_the_example() -> None:
    example = _example_keys()
    missing = [
        f"{table}.{key}"
        for table, key in _config_keys(MiraMediaConfig)
        if key not in example.get(table, set())
        and f"{table}.{key}" not in example  # a [[list]] or a map with its own table
        and f"{table}.{key}" not in _OLD_KEYS
        and not (table.startswith("subtitles.native.") and key in _PROVIDER_CREDENTIALS)
    ]
    assert missing == []
