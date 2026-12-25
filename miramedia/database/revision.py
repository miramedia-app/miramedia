"""The schema revision that this version of the app needs."""

from functools import cache


@cache
def expected_alembic_head() -> str | None:
    """The newest migration in ``alembic/versions``. The files do not change."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
