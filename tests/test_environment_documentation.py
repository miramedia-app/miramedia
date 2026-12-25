"""Keep .env.example aligned with documented runtime defaults."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_EXAMPLE = REPO_ROOT / ".env.example"
STARTUP_SOURCE = REPO_ROOT / "miramedia" / "startup.py"
CACHE_SOURCE = REPO_ROOT / "miramedia" / "metadata" / "cache.py"
NOTIFY_SOURCE = REPO_ROOT / "miramedia" / "notifications" / "manager.py"


def _env_example_value(name: str) -> int:
    prefix = f"{name}="
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            return int(line.split("=", 1)[1].strip())
    msg = f"{name} missing from .env.example"
    raise AssertionError(msg)


def _getenv_int_default(source: Path, env_name: str) -> int:
    patterns = (
        rf'getenv\("{re.escape(env_name)}", "(\d+)"\)',
        rf'environ\.get\("{re.escape(env_name)}", "(\d+)"\)',
    )
    text = source.read_text(encoding="utf-8")
    for pattern in patterns:
        match = re.search(pattern, text)
        if match is not None:
            return int(match.group(1))
    msg = f"could not find getenv default for {env_name} in {source}"
    raise AssertionError(msg)


def _lane_defaults(monkeypatch: pytest.MonkeyPatch) -> tuple[int, int]:
    from miramedia.task_runtime import lane_limits

    for name in (
        "MIRAMEDIA_INTERACTIVE_TASK_LIMIT",
        "MIRAMEDIA_BACKGROUND_TASK_LIMIT",
        "MIRAMEDIA_RECEIVER_MAX_TASKS",
    ):
        monkeypatch.delenv(name, raising=False)
    limits = lane_limits()
    return limits["interactive"], limits["background"]


@pytest.mark.parametrize(
    ("env_name", "expected"),
    [
        ("MIRAMEDIA_INTERACTIVE_TASK_LIMIT", None),
        ("MIRAMEDIA_BACKGROUND_TASK_LIMIT", None),
        (
            "MIRAMEDIA_METADATA_CACHE_MAXSIZE",
            _getenv_int_default(CACHE_SOURCE, "MIRAMEDIA_METADATA_CACHE_MAXSIZE"),
        ),
        (
            "MIRAMEDIA_NOTIFY_SUPPRESS_SECONDS",
            _getenv_int_default(NOTIFY_SOURCE, "MIRAMEDIA_NOTIFY_SUPPRESS_SECONDS"),
        ),
    ],
)
def test_env_example_matches_runtime_defaults(
    env_name: str,
    expected: int | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if env_name == "MIRAMEDIA_INTERACTIVE_TASK_LIMIT":
        expected, _ = _lane_defaults(monkeypatch)
    elif env_name == "MIRAMEDIA_BACKGROUND_TASK_LIMIT":
        _, expected = _lane_defaults(monkeypatch)
    assert expected is not None
    assert _env_example_value(env_name) == expected


# Variables of tools and tests, and variables that the container sets itself.
_NOT_FOR_OPERATORS = {
    "DISPLAY",
    "GITHUB_TOKEN",
    "MIRAMEDIA_SMOKE_DATABASE_URL",
}
_READS_ENVIRONMENT = re.compile(
    r"(?:getenv\(|environ(?:\.get\(|\[))\s*\"([A-Z][A-Z0-9_]+)\""
    r"|\"(MIRAMEDIA_[A-Z0-9_]+)\""
)


def _variables_of_the_app() -> set[str]:
    return {
        bare or prefixed
        for source in (REPO_ROOT / "miramedia").rglob("*.py")
        if "smoke" not in source.parts
        for bare, prefixed in _READS_ENVIRONMENT.findall(
            source.read_text(encoding="utf-8")
        )
    } - _NOT_FOR_OPERATORS


@pytest.mark.parametrize(
    "document",
    [".env.example", "web/content/docs/advanced-features/environment-variables.mdx"],
)
def test_each_environment_variable_is_documented(document: str) -> None:
    text = (REPO_ROOT / document).read_text(encoding="utf-8")
    # The guide joins related names: `MIRAMEDIA_AUTH_CACHE_TTL_SECONDS` / `_MAXSIZE`.
    endings = tuple(re.findall(r"/ `(_[A-Z_]+)`", text))
    missing = sorted(
        name
        for name in _variables_of_the_app()
        if name not in text and not name.endswith(endings or ("\0",))
    )
    assert missing == []


def test_the_example_names_only_variables_that_the_app_reads() -> None:
    names = set(
        re.findall(
            r"^#? ?(MIRAMEDIA_[A-Z0-9_]+)=", ENV_EXAMPLE.read_text(), re.MULTILINE
        )
    )
    # The compose files read these two.
    known = _variables_of_the_app() | {"MIRAMEDIA_CORS_URLS", "MIRAMEDIA_VERSION"}
    assert names - known == set()
