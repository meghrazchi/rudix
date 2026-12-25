"""Migrations 20261216_0004 (judge), 0005 (reference runs) and 0006 (schedules) on SQLite."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.base import Base
from app.models import (  # noqa: F401
    evaluation_judge,
    evaluation_reference,
    evaluation_schedule,
)

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
MIGRATIONS = (
    ("20261216_0004", "20261216_0003", "20261216_0004_evaluation_judge.py"),
    ("20261216_0005", "20261216_0004", "20261216_0005_evaluation_reference_runs.py"),
    ("20261216_0006", "20261216_0005", "20261216_0006_evaluation_schedules.py"),
)


def _load(name: str) -> ModuleType:
    spec = util.spec_from_file_location(name.removesuffix(".py"), VERSIONS / name)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(("revision", "parent", "name"), MIGRATIONS)
def test_upgrade_matches_the_models_and_downgrade_removes_the_tables(
    revision: str, parent: str, name: str
) -> None:
    migration = _load(name)
    assert (migration.revision, migration.down_revision) == (revision, parent)
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = sa.inspect(connection)
            assert set(inspector.get_table_names()) == set(migration.STRICT_TABLES)
            for table in migration.STRICT_TABLES:
                model = Base.metadata.tables[table]
                assert {c["name"] for c in inspector.get_columns(table)} == set(
                    model.columns.keys()
                )
                assert {i["name"] for i in inspector.get_indexes(table)} >= {
                    str(index.name) for index in model.indexes
                }
            migration.downgrade()
            assert sa.inspect(connection).get_table_names() == []
