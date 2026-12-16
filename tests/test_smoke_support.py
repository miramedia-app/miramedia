"""DB-free tests for smoke harness helpers."""

from __future__ import annotations

import pytest
from sqlalchemy.engine.url import make_url

from miramedia.smoke.database import (
    admin_database_url,
    alembic_sync_url,
    assert_safe_smoke_parent_database,
    database_url_with_name,
    smoke_database_name,
)
from miramedia.smoke.health import SmokeStackReadyTimeoutError


def test_smoke_database_name_is_uniqueish() -> None:
    first = smoke_database_name("abc")
    second = smoke_database_name("def")
    assert first.startswith("miramedia_smoke_")
    assert first != second


def test_admin_database_url_targets_postgres_catalog() -> None:
    url = admin_database_url(
        "postgresql://test:secret@localhost:5432/miramedia_integration_test"
    )
    assert url.endswith("/postgres")
    assert "test:secret@localhost:5432" in url


def _parse_admin_url(parent_database_url: str):
    return make_url(admin_database_url(parent_database_url))


def _assert_admin_url_matches_parent(
    parent_database_url: str,
    *,
    host: str | None,
    port: int | None,
    username: str | None,
    password: str | None,
    query: dict[str, str] | None = None,
) -> None:
    parent = make_url(parent_database_url)
    admin = _parse_admin_url(parent_database_url)
    assert admin.drivername == "postgresql"
    assert admin.database == "postgres"
    assert admin.host == host
    assert admin.port == port
    assert admin.username == username
    assert admin.password == password
    expected_query = query if query is not None else dict(parent.query)
    assert dict(admin.query) == expected_query


@pytest.mark.parametrize(
    "driver_prefix",
    ["postgresql", "postgresql+asyncpg"],
)
def test_admin_database_url_preserves_omitted_port(driver_prefix: str) -> None:
    parent = f"{driver_prefix}://test:secret@localhost/miramedia_integration_test"
    _assert_admin_url_matches_parent(
        parent,
        host="localhost",
        port=None,
        username="test",
        password="secret",
    )


@pytest.mark.parametrize(
    "driver_prefix",
    ["postgresql", "postgresql+asyncpg"],
)
def test_admin_database_url_preserves_ipv6_host_and_port(
    driver_prefix: str,
) -> None:
    parent = (
        f"{driver_prefix}://test:secret@[2001:db8::1]:5432/miramedia_integration_test"
    )
    _assert_admin_url_matches_parent(
        parent,
        host="2001:db8::1",
        port=5432,
        username="test",
        password="secret",
    )
    rendered = admin_database_url(parent)
    assert "[2001:db8::1]" in rendered


@pytest.mark.parametrize(
    "driver_prefix",
    ["postgresql", "postgresql+asyncpg"],
)
def test_admin_database_url_preserves_absent_credentials(
    driver_prefix: str,
) -> None:
    parent = f"{driver_prefix}://localhost/miramedia_integration_test"
    _assert_admin_url_matches_parent(
        parent,
        host="localhost",
        port=None,
        username=None,
        password=None,
    )
    assert ":@" not in admin_database_url(parent)


@pytest.mark.parametrize(
    "driver_prefix",
    ["postgresql", "postgresql+asyncpg"],
)
def test_admin_database_url_round_trips_escaped_credentials(
    driver_prefix: str,
) -> None:
    parent = (
        f"{driver_prefix}://user%40domain:p%40ss%21ord@localhost:5432/"
        "miramedia_integration_test"
    )
    _assert_admin_url_matches_parent(
        parent,
        host="localhost",
        port=5432,
        username="user@domain",
        password="p@ss!ord",
    )


@pytest.mark.parametrize(
    "driver_prefix",
    ["postgresql", "postgresql+asyncpg"],
)
def test_admin_database_url_preserves_sslmode_verify_full(
    driver_prefix: str,
) -> None:
    parent = (
        f"{driver_prefix}://test:secret@localhost:5432/"
        "miramedia_integration_test?sslmode=verify-full"
    )
    _assert_admin_url_matches_parent(
        parent,
        host="localhost",
        port=5432,
        username="test",
        password="secret",
        query={"sslmode": "verify-full"},
    )


def test_admin_database_url_preserves_asyncpg_query_key_without_rename() -> None:
    parent = (
        "postgresql+asyncpg://test:secret@localhost:5432/"
        "miramedia_integration_test?prepared_statement_cache_size=100"
    )
    admin = _parse_admin_url(parent)
    assert admin.drivername == "postgresql"
    assert dict(admin.query) == {"prepared_statement_cache_size": "100"}


def test_database_url_with_name_replaces_dbname() -> None:
    parent = "postgresql://test:secret@localhost:5432/miramedia_integration_test"
    child = database_url_with_name(parent, "miramedia_smoke_deadbeef")
    assert child.endswith("/miramedia_smoke_deadbeef")


def test_alembic_sync_url_uses_psycopg_driver() -> None:
    async_url = "postgresql+asyncpg://test:secret@localhost:5432/miramedia_smoke_x"
    assert alembic_sync_url(async_url).startswith("postgresql+psycopg://")


def test_assert_safe_smoke_parent_database_rejects_production_names() -> None:
    with pytest.raises(ValueError, match="Refusing smoke database creation"):
        assert_safe_smoke_parent_database(
            "postgresql://user:pass@localhost:5432/miramedia"
        )


def test_assert_safe_smoke_parent_database_allows_test_names() -> None:
    assert_safe_smoke_parent_database(
        "postgresql://test:secret@localhost:5432/miramedia_integration_test"
    )


def test_smoke_stack_ready_timeout_includes_base_url() -> None:
    err = SmokeStackReadyTimeoutError(
        "http://localhost:43219", RuntimeError("connection refused")
    )
    message = str(err)
    assert "http://localhost:43219" in message
    assert "connection refused" in message
