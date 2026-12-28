"""Migration 20261228_0006: progress, waiting state and held deletions of connector syncs."""

from __future__ import annotations

from importlib import util
from io import StringIO
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models.connector_sync import ConnectorSyncJob, ConnectorSyncRun

NAME = "20261228_0006_sync_reliability"
PATH = Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{NAME}.py"
RUN_COLUMNS = {
    "last_progress_at",
    "waiting_reason",
    "resume_at",
    "paging_state",
    "retry_count",
    "deferral_count",
    "resume_count",
    "items_skipped",
    "deletions_held",
}


def _load() -> ModuleType:
    spec = util.spec_from_file_location(NAME, PATH)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _columns(connection: sa.Connection, table: str) -> dict[str, bool]:
    return {c["name"]: bool(c["nullable"]) for c in sa.inspect(connection).get_columns(table)}


def test_up_and_down_keep_rows_and_match_the_models() -> None:
    migration = _load()
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        for table in ("connector_sync_runs", "connector_sync_jobs"):
            connection.execute(sa.text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))
        connection.execute(sa.text("INSERT INTO connector_sync_runs (id) VALUES (1)"))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            runs = _columns(connection, "connector_sync_runs")
            assert set(runs) == {"id"} | RUN_COLUMNS
            model = ConnectorSyncRun.__table__.columns
            assert {name: model[name].nullable for name in RUN_COLUMNS} == {
                name: runs[name] for name in RUN_COLUMNS
            }
            assert connection.scalar(sa.text("SELECT retry_count FROM connector_sync_runs")) == 0
            assert "deletions_held_run_id" in _columns(connection, "connector_sync_jobs")
            assert "deletions_held_run_id" in ConnectorSyncJob.__table__.columns
            migration.downgrade()
        assert set(_columns(connection, "connector_sync_runs")) == {"id"}
        assert set(_columns(connection, "connector_sync_jobs")) == {"id"}
        assert connection.scalar(sa.text("SELECT count(*) FROM connector_sync_runs")) == 1


def test_postgres_waits_only_shortly_for_the_lock() -> None:
    out = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": out}
    )
    with Operations.context(context):
        _load().upgrade()
    sql = out.getvalue()
    assert sql.index("lock_timeout = '5s'") < sql.index("ADD COLUMN")
    assert "ADD COLUMN retry_count INTEGER DEFAULT '0' NOT NULL" in sql
