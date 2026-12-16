"""Every ``BasicConfig`` field must be documented in ``config.example.toml``."""

from __future__ import annotations

import re
from pathlib import Path

from miramedia.config import BasicConfig

_EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"

# Fields deliberately left out of the example. Keep empty unless there is a
# reason; write the reason next to the name.
_UNDOCUMENTED_ON_PURPOSE: frozenset[str] = frozenset()


def _misc_section_lines() -> list[str]:
    lines = _EXAMPLE.read_text(encoding="utf-8").splitlines()
    start = lines.index("[misc]")
    section: list[str] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if stripped.startswith("[") and not stripped.lstrip("[").startswith("misc"):
            break
        section.append(line)
    return section


def _is_documented(field: str, section: list[str]) -> bool:
    # Live key, commented key, or a [misc.<field>] / [[misc.<field>]] table.
    key = re.compile(rf"^\s*#?\s*{re.escape(field)}\s*=")
    table = re.compile(rf"^\s*#?\s*\[+misc\.{re.escape(field)}\]+")
    return any(key.match(line) or table.match(line) for line in section)


def test_every_basic_config_field_is_in_example_misc_section() -> None:
    section = _misc_section_lines()
    missing = sorted(
        name
        for name in BasicConfig.model_fields
        if name not in _UNDOCUMENTED_ON_PURPOSE and not _is_documented(name, section)
    )
    assert missing == [], (
        f"config.example.toml [misc] does not mention: {missing}. Add a live or "
        "commented `name = value` line with a one-line explanation."
    )


def test_allowlist_has_no_stale_names() -> None:
    assert _UNDOCUMENTED_ON_PURPOSE <= set(BasicConfig.model_fields)
