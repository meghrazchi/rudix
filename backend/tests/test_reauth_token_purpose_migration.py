"""Migration 20261203_0001 (1.1.0, R11-09): the ``reauth`` token purpose."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from app.models.auth_one_time_token import ONE_TIME_TOKEN_PURPOSES

PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20261203_0001_reauth_token_purpose.py"
)


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261203_0001", PATH)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeOp:
    def __init__(self, dialect: str) -> None:
        self.dialect = dialect
        self.statements: list[str] = []

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(dialect=SimpleNamespace(name=self.dialect))

    def execute(self, statement: str) -> None:
        self.statements.append(statement)


def test_revision_chain_and_purpose_lists() -> None:
    migration = _load()
    assert migration.revision == "20261203_0001"
    assert migration.down_revision == "20261202_0001"
    assert migration.NEW_PURPOSES == ONE_TIME_TOKEN_PURPOSES
    assert "reauth" not in migration.OLD_PURPOSES


def test_postgresql_upgrade_and_downgrade_replace_the_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load()
    fake = _FakeOp("postgresql")
    monkeypatch.setattr(migration, "op", fake)

    migration.upgrade()
    assert fake.statements[0] == "SET LOCAL lock_timeout = '5s'"
    assert (
        "DROP CONSTRAINT IF EXISTS ck_auth_one_time_tokens_purpose_allowed" in (fake.statements[1])
    )
    assert "'reauth'" in fake.statements[2] and fake.statements[2].endswith("NOT VALID")

    fake.statements.clear()
    migration.downgrade()
    assert fake.statements[1] == "DELETE FROM auth_one_time_tokens WHERE purpose = 'reauth'"
    assert "'reauth'" not in fake.statements[3]


def test_sqlite_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load()
    fake = _FakeOp("sqlite")
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    migration.downgrade()
    assert fake.statements == []
