"""pyproject.toml is the single version source; every other copy must match it.

Fix a failure with ``make bump VERSION=<pyproject version>``.
"""

import json
import tomllib
from pathlib import Path

from miramedia.version import APP_VERSION

ROOT = Path(__file__).resolve().parent.parent


def _pyproject_version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def test_app_version_reads_pyproject() -> None:
    assert APP_VERSION == _pyproject_version()


def test_version_copies_match_pyproject() -> None:
    expected = _pyproject_version()
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    lock_version = next(
        p["version"] for p in lock["package"] if p["name"] == "miramedia"
    )
    copies = {
        "uv.lock": lock_version,
        "web/package.json": json.loads((ROOT / "web/package.json").read_text())[
            "version"
        ],
        "web/public/openapi.json": json.loads(
            (ROOT / "web/public/openapi.json").read_text()
        )["info"]["version"],
    }
    assert copies == dict.fromkeys(copies, expected)
