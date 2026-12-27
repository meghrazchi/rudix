"""Migration 20261204_0002 (1.4.0, R14-05): document_references and reference_links."""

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
from app.models.document import Document
from app.models.document_reference import DocumentReference

PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20261204_0002_document_references.py"
)


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261204_0002", PATH)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prerequisites(connection: sa.Connection) -> None:
    metadata = sa.MetaData()
    for name in ("organizations", "users", "documents"):
        sa.Table(name, metadata, sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True))
    metadata.create_all(connection)


def test_upgrade_and_downgrade_on_sqlite_match_the_model() -> None:
    migration = _load()
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        _prerequisites(connection)
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = sa.inspect(connection)
            assert "reference_links" in {c["name"] for c in inspector.get_columns("documents")}
            created = {c["name"]: c for c in inspector.get_columns("document_references")}
            model = DocumentReference.__table__
            # ``intent`` came with 20261228_0002.
            assert set(created) == {c.name for c in model.columns} - {"intent"}
            assert {n for n, c in created.items() if not c["nullable"]} == {
                c.name for c in model.columns if not c.nullable
            }
            assert {i["name"] for i in inspector.get_indexes("document_references")} == {
                i.name for i in model.indexes
            }
            migration.downgrade()
            inspector = sa.inspect(connection)
            assert "document_references" not in inspector.get_table_names()
            assert "reference_links" not in {c["name"] for c in inspector.get_columns("documents")}


class _FakeOp:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def execute(self, statement: str) -> None:
        self.statements.append(statement)

    def __getattr__(self, name: str) -> Any:
        return lambda *args, **kwargs: None

    def batch_alter_table(self, _name: str) -> Any:
        from contextlib import nullcontext

        return nullcontext(SimpleNamespace(drop_column=lambda _c: None))


def test_postgresql_applies_lock_timeout_and_the_strict_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load()
    fake = _FakeOp()
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    assert fake.statements[0] == "SET LOCAL lock_timeout = '5s'"
    assert any(
        "ENABLE ROW LEVEL SECURITY" in s and "document_references" in s for s in fake.statements
    )
    assert any(s.startswith(f"CREATE POLICY {TENANT_RLS_POLICY_NAME}") for s in fake.statements)
    fake.statements.clear()
    migration.downgrade()
    assert fake.statements == [
        "SET LOCAL lock_timeout = '5s'",
        f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON document_references",
    ]


def test_revision_chain_and_nullable_links_column() -> None:
    migration = _load()
    assert (migration.revision, migration.down_revision) == ("20261204_0002", "20261204_0001")
    column = Document.__table__.columns["reference_links"]
    assert column.nullable and column.default is None
