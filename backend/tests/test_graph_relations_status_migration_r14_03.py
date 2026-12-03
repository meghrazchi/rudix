"""Migration 20261204_0001 (1.4.0, R14-03): documents.graph_relations_status."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.models.document import Document
from app.models.enums import GraphRelationsStatus

PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20261204_0001_document_graph_relations_status.py"
)


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261204_0001", PATH)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeOp:
    def __init__(self, dialect: str) -> None:
        self.dialect = dialect
        self.calls: list[tuple[str, Any]] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self.dialect))

    def execute(self, statement: str) -> None:
        self.calls.append(("execute", statement))

    def add_column(self, table: str, column: Any) -> None:
        self.calls.append(("add", (table, column.name, column.nullable, column.type.length)))

    def drop_column(self, table: str, column: str) -> None:
        self.calls.append(("drop", (table, column)))


def test_revision_chain_and_model_column() -> None:
    migration = _load()
    assert (migration.revision, migration.down_revision) == ("20261204_0001", "20261203_0005")
    column = Document.__table__.columns["graph_relations_status"]
    assert column.nullable and column.default is None and column.server_default is None
    assert {s.value for s in GraphRelationsStatus} == {"completed", "partial", "failed", "skipped"}


def test_postgresql_upgrade_and_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load()
    fake = _FakeOp("postgresql")
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    assert fake.calls == [
        ("execute", "SET LOCAL lock_timeout = '5s'"),
        ("add", ("documents", "graph_relations_status", True, 16)),
    ]
    fake.calls.clear()
    migration.downgrade()
    assert fake.calls == [
        ("execute", "SET LOCAL lock_timeout = '5s'"),
        ("drop", ("documents", "graph_relations_status")),
    ]


def test_sqlite_has_no_lock_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load()
    fake = _FakeOp("sqlite")
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    migration.downgrade()
    assert [name for name, _ in fake.calls] == ["add", "drop"]
