"""The app version. ``pyproject.toml`` ``[project] version`` is the single source.

The project has no build backend, so it is never pip-installed and package
metadata is not available. The source checkout and the Docker image both keep
``pyproject.toml`` one level above this package, so read it from there.

There is no fallback value on purpose: a missing ``pyproject.toml`` is a
packaging fault. A fake version would make the update check report a false
"update available". The Dockerfile imports this module at build time, so a
bad image fails to build.
"""

import tomllib
from pathlib import Path

_PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"

APP_VERSION: str = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))["project"][
    "version"
]
