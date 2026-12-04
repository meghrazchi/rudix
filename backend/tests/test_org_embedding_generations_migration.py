"""Migration 20261202_0001 (1.1.0, R11-08): upgrade and downgrade on SQLite."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20261202_0001_org_embedding_generations.py"
)


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261202_0001", PATH)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_and_downgrade_round_trip() -> None:
    migration = _load()
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        for table in ("organizations", "users", "documents"):
            connection.execute(sa.text(f"CREATE TABLE {table} (id CHAR(32) PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = sa.inspect(connection)
            assert set(migration.STRICT_TABLES) <= set(inspector.get_table_names())
            indexes = {i["name"] for i in inspector.get_indexes("org_embedding_generations")}
            assert {
                "uq_org_embedding_generations_one_building",
                "uq_org_embedding_generations_one_active",
            } <= indexes

            migration.downgrade()
            names = set(sa.inspect(connection).get_table_names())
            assert not set(migration.STRICT_TABLES) & names
