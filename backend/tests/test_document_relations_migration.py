"""Migration 20261228_0002: document_relations, document_link_keys, reference intent."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.rls import TENANT_RLS_POLICY_NAME
from app.models.document_relation import DocumentLinkKey, StoredDocumentRelation

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
TABLES = ("document_relations", "document_link_keys")


def _load() -> ModuleType:
    path = VERSIONS / "20261228_0002_document_relations.py"
    spec = util.spec_from_file_location("migration_20261228_0002", path)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_and_downgrade_match_the_models() -> None:
    migration = _load()
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        metadata = sa.MetaData()
        for name in ("organizations", "documents", "document_references"):
            sa.Table(name, metadata, sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True))
        metadata.create_all(connection)
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = sa.inspect(connection)
            for model in (StoredDocumentRelation.__table__, DocumentLinkKey.__table__):
                created = {c["name"]: c["nullable"] for c in inspector.get_columns(model.name)}
                assert created == {c.name: c.nullable for c in model.columns}
                indexes = {i["name"] for i in inspector.get_indexes(model.name)}
                assert indexes == {i.name for i in model.indexes}
            columns = {c["name"] for c in inspector.get_columns("document_references")}
            assert "intent" in columns
            migration.downgrade()
            inspector = sa.inspect(connection)
            assert not set(TABLES) & set(inspector.get_table_names())
            columns = {c["name"] for c in inspector.get_columns("document_references")}
            assert columns == {"id"}


class _FakeOp:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def execute(self, statement: str) -> None:
        self.statements.append(statement)

    def __getattr__(self, _name: str) -> Any:
        return lambda *args, **kwargs: None


def test_postgresql_gets_a_lock_timeout_and_tenant_policies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration, fake = _load(), _FakeOp()
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    assert "lock_timeout" in fake.statements[0]
    for table in TABLES:
        assert any("CREATE POLICY" in s and table in s for s in fake.statements)
        assert any("ENABLE ROW LEVEL SECURITY" in s and table in s for s in fake.statements)
    fake.statements.clear()
    migration.downgrade()
    assert fake.statements[1:] == [
        f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}" for table in TABLES
    ]
