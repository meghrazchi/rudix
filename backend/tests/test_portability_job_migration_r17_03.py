"""Migration 20261215_0001 (1.7.0, R17-03): job kind columns and organization lifecycle."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models.organization import Organization
from app.models.portability import WorkspacePortabilityJob

PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20261215_0001_portability_job_kind_org_lifecycle.py"
)


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261215_0001", PATH)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain_and_models() -> None:
    migration = _load()
    assert (migration.revision, migration.down_revision) == ("20261215_0001", "20261204_0002")
    jobs = WorkspacePortabilityJob.__table__.columns
    for name in migration.JOB_COLUMNS:
        assert jobs[name].nullable
    assert not jobs["kind"].nullable and jobs["kind"].server_default is not None
    state = Organization.__table__.columns["lifecycle_state"]
    assert not state.nullable and "active" in str(state.server_default.arg)


def test_sqlite_upgrade_keeps_existing_rows_and_downgrade_drops_new_columns() -> None:
    migration = _load()
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE organizations (id CHAR(32) PRIMARY KEY)"))
        connection.execute(
            sa.text(
                "CREATE TABLE workspace_portability_jobs "
                "(id CHAR(32) PRIMARY KEY, organization_id CHAR(32))"
            )
        )
        connection.execute(sa.text("INSERT INTO organizations VALUES ('a')"))
        connection.execute(sa.text("INSERT INTO workspace_portability_jobs VALUES ('j', 'a')"))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            assert (
                connection.execute(
                    sa.text("SELECT lifecycle_state FROM organizations")
                ).scalar_one()
                == "active"
            )
            assert (
                connection.execute(
                    sa.text("SELECT kind FROM workspace_portability_jobs")
                ).scalar_one()
                == "metadata_v1"
            )
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(sa.text("UPDATE organizations SET lifecycle_state = 'bogus'"))
            migration.downgrade()
            inspector = sa.inspect(connection)
            assert [c["name"] for c in inspector.get_columns("workspace_portability_jobs")] == [
                "id",
                "organization_id",
            ]
            assert [c["name"] for c in inspector.get_columns("organizations")] == ["id"]


class _FakeOp:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def f(self, name: str) -> str:
        return name

    def execute(self, statement: str) -> None:
        self.calls.append(("execute", statement))

    def add_column(self, table: str, column: Any) -> None:
        self.calls.append(("add", (table, column.name)))

    def create_foreign_key(self, *args: Any, **kwargs: Any) -> None:
        self.calls.append(("fk", args[0]))

    def create_index(self, name: str, table: str, columns: list[str]) -> None:
        self.calls.append(("index", name))

    def drop_constraint(self, name: str, table: str, type_: str) -> None:
        self.calls.append(("drop_constraint", (name, type_)))

    def drop_index(self, name: str, table_name: str) -> None:
        self.calls.append(("drop_index", name))

    def drop_column(self, table: str, column: str) -> None:
        self.calls.append(("drop_column", (table, column)))


def test_postgresql_adds_checks_not_valid_and_downgrade_reverses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load()
    fake = _FakeOp()
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    statements = [c[1] for c in fake.calls if c[0] == "execute"]
    assert statements[0] == "SET LOCAL lock_timeout = '5s'"
    assert sum("NOT VALID" in s for s in statements) == 2
    assert sum("VALIDATE CONSTRAINT" in s for s in statements) == 2
    added = [c[1] for c in fake.calls if c[0] == "add"]
    assert ("workspace_portability_jobs", "kind") in added
    assert ("organizations", "lifecycle_state") in added

    fake.calls.clear()
    migration.downgrade()
    dropped = [c[1] for c in fake.calls if c[0] == "drop_column"]
    assert ("organizations", "lifecycle_state") in dropped
    assert ("workspace_portability_jobs", "kind") in dropped
    assert len(dropped) == 1 + len(migration.JOB_COLUMNS) + 1
