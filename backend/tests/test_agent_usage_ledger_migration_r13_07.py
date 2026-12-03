"""Migration 20261203_0005 (1.3.0, R13-07): the agent run usage ledger column."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.models.agent import AgentRun

PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20261203_0005_agent_run_usage_ledger.py"
)


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261203_0005", PATH)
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
        self.calls.append(("add", (table, column.name, column.nullable)))

    def drop_column(self, table: str, column: str) -> None:
        self.calls.append(("drop", (table, column)))


def test_revision_chain_and_model_column() -> None:
    migration = _load()
    assert migration.revision == "20261203_0005"
    assert migration.down_revision == "20261203_0004"
    assert "usage_ledger" in AgentRun.__table__.columns
    assert AgentRun.__table__.columns["usage_ledger"].nullable is True


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite"])
def test_upgrade_adds_and_downgrade_drops_the_column(
    monkeypatch: pytest.MonkeyPatch, dialect: str
) -> None:
    migration = _load()
    fake = _FakeOp(dialect)
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    migration.downgrade()
    locks = [call for call in fake.calls if call[0] == "execute"]
    assert len(locks) == (2 if dialect == "postgresql" else 0)
    assert ("add", ("agent_runs", "usage_ledger", True)) in fake.calls
    assert ("drop", ("agent_runs", "usage_ledger")) in fake.calls
