"""pyproject.toml is the single version source; every other copy must match it.

Fix a failure with ``make bump VERSION=<pyproject version>``.
"""

import json
import re
import tomllib
from pathlib import Path

from miramedia.version import APP_VERSION

ROOT = Path(__file__).resolve().parent.parent


def _pyproject_version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def test_app_version_reads_pyproject() -> None:
    assert _pyproject_version() == APP_VERSION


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
    for name in ("docker-compose.yaml", "docker-compose.synology.yaml", ".env.example"):
        found = re.findall(
            r"MIRAMEDIA_VERSION(?::-|=)([^}\s]+)", (ROOT / name).read_text()
        )
        assert found, name
        copies |= {f"{name} {i}": version for i, version in enumerate(found)}
    assert copies == dict.fromkeys(copies, expected)


def test_no_compose_file_follows_a_moving_tag() -> None:
    for path in ROOT.glob("docker-compose*.yaml"):
        images = re.findall(r"^[ #]*image:\s*(\S+)", path.read_text(), re.MULTILINE)
        assert images, path.name
        moving = [i for i in images if ":" not in i or i.endswith(":latest")]
        assert moving == [], path.name
