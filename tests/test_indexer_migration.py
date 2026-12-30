"""Exercise both SQL directions with Alembic's offline PostgreSQL compiler."""

import runpy
from io import StringIO
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations

from miramedia.indexers.catalog_models import ReleaseCatalogBudget, ReleaseObservation
from miramedia.indexers.models import IndexerOriginLimit, IndexerSiteHealth
from miramedia.torrents.recovery_models import AcquisitionAttempt


def _render(direction):
    folder = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    migration = runpy.run_path(str(next(folder.glob("*-bd9c2b8d691a_*.py"))))
    buffer = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": buffer}
    )
    with Operations.context(context):
        migration[direction]()
    return buffer.getvalue()


def test_upgrade_links_source_and_creates_all_persistent_fields():
    sql = _render("upgrade")
    assert (
        "ALTER TABLE indexer_query_result ADD COLUMN source_config_revision INTEGER"
        in sql
    )
    assert "ON DELETE SET NULL" in sql
    assert "REFERENCES indexer_site (id) ON DELETE CASCADE" in sql
    assert "INSERT INTO release_catalog_budget (id) VALUES (1)" in sql
    for model in (
        IndexerSiteHealth,
        IndexerOriginLimit,
        ReleaseCatalogBudget,
        ReleaseObservation,
        AcquisitionAttempt,
    ):
        table = model.__table__
        create = sql.split(f"CREATE TABLE {table.name} (")[1].split(");")[0]
        for column in table.columns:
            assert f" {column.name} " in create
        for index in table.indexes:
            assert f"INDEX {index.name} ON {table.name}" in sql


def test_downgrade_checks_uncertain_delivery_before_dropping_any_data():
    sql = _render("downgrade")
    assert "DROP COLUMN source_config_revision" in sql
    assert (
        sql.index("LOCK TABLE acquisition_attempt IN ACCESS EXCLUSIVE MODE")
        < sql.index("outcome_unknown")
        < sql.index("DROP TABLE")
    )
    assert sql.index("DROP CONSTRAINT") < sql.index("DROP COLUMN source_site_id")
    assert sql.index("DROP TABLE indexer_site_health") < sql.index(
        "DROP COLUMN config_revision"
    )


def test_dispatch_retains_the_persisted_result_through_an_uncertain_delivery():
    from uuid import uuid4

    from sqlalchemy.dialects import postgresql

    from miramedia.torrents.recovery import transition_statement

    def compile_step(item, state):
        return transition_statement(item, state).compile(dialect=postgresql.dialect())

    sql = _render("upgrade")
    assert (
        "FOREIGN KEY(pending_result_id) REFERENCES indexer_query_result (id) ON DELETE RESTRICT"
        in sql
    )
    item = AcquisitionAttempt(
        id=uuid4(),
        action="add",
        state="prepared",
        revision=1,
        result_id=uuid4(),
        operation_key="test",
    )
    # A concurrent purge either wins before this update and prevents dispatch,
    # or the FK prevents deletion until a terminal result is committed.
    dispatch = compile_step(item, "dispatched")
    assert "pending_result_id=acquisition_attempt.result_id" in str(dispatch)
    assert "acquisition_attempt.result_id IS NOT NULL" in str(dispatch)
    item.state = "dispatched"
    assert "pending_result_id" not in str(compile_step(item, "outcome_unknown"))
    for terminal in ("confirmed", "rejected"):
        assert compile_step(item, terminal).params["pending_result_id"] is None
    item.action = "check_client"
    item.state = "prepared"
    assert "pending_result_id" not in str(compile_step(item, "dispatched"))
