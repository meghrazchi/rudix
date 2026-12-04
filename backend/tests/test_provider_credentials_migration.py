"""Migration 20261201_0001 (1.1.0, R11-02): upgrade and downgrade on SQLite."""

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
    / "20261201_0001_org_provider_credentials.py"
)


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261201_0001", PATH)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_and_downgrade_round_trip() -> None:
    migration = _load()
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE organizations (id CHAR(32) PRIMARY KEY)"))
        connection.execute(sa.text("CREATE TABLE users (id CHAR(32) PRIMARY KEY)"))
        connection.execute(
            sa.text("CREATE TABLE org_model_provider_settings (id CHAR(32) PRIMARY KEY)")
        )
        connection.execute(sa.text("INSERT INTO org_model_provider_settings VALUES ('a')"))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = sa.inspect(connection)
            assert {"org_provider_credentials", "org_provider_credential_events"} <= set(
                inspector.get_table_names()
            )
            columns = {c["name"] for c in inspector.get_columns("org_model_provider_settings")}
            assert "own_keys_only" in columns
            indexes = {i["name"] for i in inspector.get_indexes("org_provider_credentials")}
            assert "uq_org_provider_credentials_org_provider_live" in indexes
            # Existing settings rows read false.
            value = connection.execute(
                sa.text("SELECT own_keys_only FROM org_model_provider_settings")
            ).scalar_one()
            assert not value

            migration.downgrade()
            inspector = sa.inspect(connection)
            names = set(inspector.get_table_names())
            assert "org_provider_credentials" not in names
            assert "org_provider_credential_events" not in names
            columns = {c["name"] for c in inspector.get_columns("org_model_provider_settings")}
            assert "own_keys_only" not in columns
