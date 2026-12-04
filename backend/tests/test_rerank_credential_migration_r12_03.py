"""Migration 20261203_0003 (R12-03): the ``rerank`` credential provider."""

from __future__ import annotations

import io
from importlib import util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.base import Base
from app.models.provider_credential import PROVIDER_CREDENTIAL_PROVIDERS

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
PATH = VERSIONS / "20261203_0003_rerank_credential_provider.py"
CREATE_PATH = VERSIONS / "20261201_0001_org_provider_credentials.py"


def _load(path: Path = PATH) -> ModuleType:
    spec = util.spec_from_file_location(f"migration_{path.stem}", path)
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
    # No IF EXISTS: a wrong name must fail the migration, not leave the old constraint.
    assert statements[1] == (
        "ALTER TABLE org_provider_credentials "
        "DROP CONSTRAINT ck_org_provider_credentials_provider_allowed"
    )
    assert "'openai', 'anthropic', 'gemini', 'rerank'" in statements[2]
    assert statements[2].endswith(" NOT VALID")
    assert statements[3] == (
        "ALTER TABLE org_provider_credentials "
        "VALIDATE CONSTRAINT ck_org_provider_credentials_provider_allowed"
    )

    statements.clear()
    migration.downgrade()
    assert statements[0] == "DELETE FROM org_provider_credentials WHERE provider = 'rerank'"
    assert statements[-2].endswith(
        "CHECK (provider IN ('openai', 'anthropic', 'gemini')) NOT VALID"
    )
    assert statements[-1].endswith(
        "VALIDATE CONSTRAINT ck_org_provider_credentials_provider_allowed"
    )


def test_dropped_name_is_the_one_the_creating_migration_gives_postgresql() -> None:
    """Render 20261201_0001's DDL as Alembic runs it (env.py passes ``Base.metadata``, whose
    naming convention names the constraint) and find the name 20261203_0003 drops."""
    create = _load(CREATE_PATH)
    migration = _load()
    buffer = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buffer, "target_metadata": Base.metadata},
    )
    with Operations.context(context):
        create._create_credentials()
    ddl = buffer.getvalue()
    assert f"CONSTRAINT {migration.CONSTRAINT} CHECK (provider IN ({create.PROVIDERS}))" in ddl
    assert migration.OLD_PROVIDERS == create.PROVIDERS
