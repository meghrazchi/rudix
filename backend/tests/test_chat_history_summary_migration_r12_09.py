"""Migration 20261203_0004 (1.2.0, R12-09): the chat session history summary columns."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.models.chat import ChatSession

PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20261203_0004_chat_session_history_summary.py"
)


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261203_0004", PATH)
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


def test_revision_chain_and_model_columns() -> None:
    migration = _load()
    assert migration.revision == "20261203_0004"
    assert migration.down_revision == "20261203_0003"
    columns = ChatSession.__table__.columns
    assert columns["history_summary"].nullable
    assert columns["history_summary_message_count"].nullable


def test_postgresql_upgrade_and_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load()
    fake = _FakeOp("postgresql")
    monkeypatch.setattr(migration, "op", fake)

    migration.upgrade()
    assert fake.calls == [
        ("execute", "SET LOCAL lock_timeout = '5s'"),
        ("add", ("chat_sessions", "history_summary", True)),
        ("add", ("chat_sessions", "history_summary_message_count", True)),
    ]

    fake.calls.clear()
    migration.downgrade()
    assert fake.calls == [
        ("execute", "SET LOCAL lock_timeout = '5s'"),
        ("drop", ("chat_sessions", "history_summary_message_count")),
        ("drop", ("chat_sessions", "history_summary")),
    ]


def test_sqlite_adds_and_drops_without_lock_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load()
    fake = _FakeOp("sqlite")
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    migration.downgrade()
    assert [name for name, _ in fake.calls] == ["add", "add", "drop", "drop"]
