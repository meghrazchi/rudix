"""Migration 20261203_0003 (R12-03): the ``rerank`` credential provider."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models.provider_credential import PROVIDER_CREDENTIAL_PROVIDERS

PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20261203_0003_rerank_credential_provider.py"
)


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261203_0003", PATH)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_model_lists_the_rerank_provider() -> None:
    assert PROVIDER_CREDENTIAL_PROVIDERS == ("openai", "anthropic", "gemini", "rerank")


def test_revision_chain() -> None:
    migration = _load()
    assert (migration.revision, migration.down_revision) == ("20261203_0003", "20261203_0002")


def test_sqlite_upgrade_and_downgrade_are_no_ops() -> None:
    migration = _load()
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.downgrade()


def test_postgresql_statements_replace_the_constraint(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load()
    statements: list[str] = []
    monkeypatch.setattr(migration, "_is_postgresql", lambda: True)
    monkeypatch.setattr(migration.op, "execute", statements.append)

    migration.upgrade()
    assert statements[0] == "SET LOCAL lock_timeout = '5s'"
    assert "DROP CONSTRAINT IF EXISTS ck_org_provider_credentials_provider_allowed" in statements[1]
    assert "'openai', 'anthropic', 'gemini', 'rerank'" in statements[2]

    statements.clear()
    migration.downgrade()
    assert statements[0] == "DELETE FROM org_provider_credentials WHERE provider = 'rerank'"
    assert statements[-1].endswith("CHECK (provider IN ('openai', 'anthropic', 'gemini'))")
