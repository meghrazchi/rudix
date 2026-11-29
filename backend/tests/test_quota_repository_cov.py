"""Coverage round 2: quota usage upsert and the PostgreSQL increment statement."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.quota.repositories.quota_repository import QuotaRepository
from app.domains.quota.schemas.quota_schemas import QuotaType
from app.models.organization import Organization

QT = QuotaType.questions.value


@pytest.mark.asyncio
async def test_upsert_usage_creates_then_updates_in_place(db_session: AsyncSession) -> None:
    org = Organization(name="Upsert", slug=f"upsert-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    repo = QuotaRepository()
    reset_at = datetime.now(UTC) + timedelta(days=1)

    created = await repo.upsert_usage(
        db_session, organization_id=org.id, quota_type=QT, current_value=3, next_reset_at=reset_at
    )
    assert created.current_value == 3 and created.next_reset_at is not None

    updated = await repo.upsert_usage(
        db_session, organization_id=org.id, quota_type=QT, current_value=9
    )
    assert updated.id == created.id and updated.current_value == 9
    # Without a new reset time the stored one is kept.
    assert updated.next_reset_at == created.next_reset_at

    later = reset_at + timedelta(days=1)
    moved = await repo.upsert_usage(
        db_session, organization_id=org.id, quota_type=QT, current_value=1, next_reset_at=later
    )
    assert moved.id == created.id and moved.next_reset_at == later
    assert len(await repo.list_usage(db_session, organization_id=org.id)) == 1


@pytest.mark.asyncio
async def test_increment_usage_builds_a_greatest_upsert_on_postgresql() -> None:
    org_id = uuid4()
    executed: list[Any] = []
    usage = SimpleNamespace(current_value=5)

    async def execute(statement: Any) -> Any:
        executed.append(statement)
        result = MagicMock()
        result.scalar_one = MagicMock(return_value=usage)
        return result

    session = MagicMock()
    session.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    session.execute = AsyncMock(side_effect=execute)
    session.refresh = AsyncMock()

    returned = await QuotaRepository().increment_usage(
        session, organization_id=org_id, quota_type=QT, amount=-2
    )
    assert returned is usage
    sql = str(executed[0].compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (organization_id, quota_type) DO UPDATE" in sql
    assert "greatest(" in sql.lower()
    # The inserted starting value is floored at zero for negative amounts.
    assert executed[0].compile(dialect=postgresql.dialect()).params["current_value"] == 0


@pytest.mark.asyncio
async def test_increment_usage_rejects_unknown_dialects() -> None:
    session = MagicMock()
    session.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="mysql"))
    with pytest.raises(RuntimeError, match="does not support dialect 'mysql'"):
        await QuotaRepository().increment_usage(session, organization_id=uuid4(), quota_type=QT)
