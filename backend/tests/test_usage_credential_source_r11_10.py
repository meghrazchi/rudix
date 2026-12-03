"""Usage rows say which key paid (1.1.0, R11-10): columns, ledger defaults, migration."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from types import ModuleType
from uuid import UUID

import pytest
import pytest_asyncio
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm_call_context import llm_usage_ledger
from app.domains.admin.repositories.usage import UsageRepository
from app.models import Organization

pytestmark = pytest.mark.asyncio

repo = UsageRepository()
MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "20261203_0002_llm_call_observability.py"
)


@pytest_asyncio.fixture
async def org_id(db_session: AsyncSession) -> UUID:
    organization = Organization(name="usage-source", slug="usage-source")
    db_session.add(organization)
    await db_session.flush()
    return organization.id


async def test_model_rows_take_source_and_cached_tokens_from_the_ledger(
    db_session: AsyncSession, org_id: UUID
) -> None:
    with llm_usage_ledger() as ledger:
        ledger.record("organization", 30)
        ledger.record("organization", 12)
        row = await repo.create_usage_event(
            db_session,
            organization_id=org_id,
            user_id=None,
            event_type="chat_query",
            model_name="gpt-x",
            input_tokens=100,
        )
        other = await repo.create_usage_event(
            db_session, organization_id=org_id, user_id=None, event_type="trust_metrics"
        )
        explicit = await repo.create_usage_event(
            db_session,
            organization_id=org_id,
            user_id=None,
            event_type="chat_query",
            input_tokens=1,
            credential_source="platform",
            cached_input_tokens=0,
        )
        ledger.record("platform")
        mixed = await repo.create_usage_event(
            db_session, organization_id=org_id, user_id=None, event_type="x", model_name="m"
        )
    assert (row.credential_source, row.cached_input_tokens) == ("organization", 42)
    assert (other.credential_source, other.cached_input_tokens) == (None, None)
    assert (explicit.credential_source, explicit.cached_input_tokens) == ("platform", 0)
    assert mixed.credential_source == "mixed"


async def test_rows_without_ledger_or_calls_stay_unknown(
    db_session: AsyncSession, org_id: UUID
) -> None:
    plain = await repo.create_usage_event(
        db_session, organization_id=org_id, user_id=None, event_type="chat_query", model_name="m"
    )
    with llm_usage_ledger():
        empty = await repo.create_usage_event(
            db_session,
            organization_id=org_id,
            user_id=None,
            event_type="chat_query",
            model_name="m",
        )
    assert plain.credential_source is None and empty.credential_source is None


def _load() -> ModuleType:
    spec = util.spec_from_file_location("migration_20261203_0002", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_upgrade_and_downgrade_round_trip() -> None:
    migration = _load()
    assert (migration.revision, migration.down_revision) == ("20261203_0002", "20261203_0001")
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        for table in ("organizations", "users"):
            connection.execute(sa.text(f"CREATE TABLE {table} (id CHAR(32) PRIMARY KEY)"))
        connection.execute(
            sa.text("CREATE TABLE usage_events (id CHAR(32) PRIMARY KEY, event_type TEXT)")
        )
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = sa.inspect(connection)
            assert "org_observability_settings" in inspector.get_table_names()
            columns = {c["name"] for c in inspector.get_columns("usage_events")}
            assert {"credential_source", "cached_input_tokens"} <= columns
            migration.downgrade()
            inspector = sa.inspect(connection)
            assert "org_observability_settings" not in inspector.get_table_names()
            columns = {c["name"] for c in inspector.get_columns("usage_events")}
            assert not {"credential_source", "cached_input_tokens"} & columns
