"""Migration 20261228_0009: connector_account_links."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models.connector_account_link import ConnectorAccountLink

NAME = "20261228_0009_connector_account_links"
PATH = Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{NAME}.py"


def _load() -> ModuleType:
    spec = util.spec_from_file_location(NAME, PATH)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _foreign_keys(keys: list[Any]) -> set[tuple[Any, ...]]:
    return {
        (tuple(k["constrained_columns"]), k["referred_table"], k["options"].get("ondelete"))
        for k in keys
    }


def test_up_and_down_match_the_model() -> None:
    migration = _load()
    model = ConnectorAccountLink.__table__
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = sa.inspect(connection)
            columns = {c["name"]: c["nullable"] for c in inspector.get_columns(model.name)}
            assert columns == {c.name: c.nullable for c in model.columns}
            assert {i["name"] for i in inspector.get_indexes(model.name)} == {
                i.name for i in model.indexes
            }
            assert {
                tuple(u["column_names"]) for u in inspector.get_unique_constraints(model.name)
            } == {
                ("connection_id", "user_id"),
                ("connection_id", "provider_user_id"),
            }
            assert _foreign_keys(inspector.get_foreign_keys(model.name)) == {
                (("organization_id",), "organizations", "CASCADE"),
                (("connection_id",), "connector_connections", "CASCADE"),
                (("user_id",), "users", "CASCADE"),
                (("organization_id", "user_id"), "organization_members", "CASCADE"),
            }
            migration.downgrade()
            assert model.name not in sa.inspect(connection).get_table_names()


def test_postgresql_gets_a_lock_timeout_and_the_tenant_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements: list[str] = []

    class FakeOp:
        def get_bind(self) -> SimpleNamespace:
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        def execute(self, statement: str) -> None:
            statements.append(statement)

        def __getattr__(self, _name: str) -> Any:
            return lambda *args, **kwargs: None

    migration = _load()
    monkeypatch.setattr(migration, "op", FakeOp())
    migration.upgrade()
    assert "lock_timeout" in statements[0]
    assert any("ENABLE ROW LEVEL SECURITY" in s for s in statements)
    assert any("CREATE POLICY" in s and "connector_account_links" in s for s in statements)
    statements.clear()
    migration.downgrade()
    assert "lock_timeout" in statements[0]
