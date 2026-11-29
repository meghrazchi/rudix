"""Safety eval repository filters and run status stamps; database health probe."""

from __future__ import annotations

from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db import session as db_session_module
from app.domains.safety_evals.repositories.safety_evals import SafetyEvalRepository
from app.models import Organization

repo = SafetyEvalRepository()


@pytest_asyncio.fixture
async def org_id(db_session: AsyncSession) -> UUID:
    organization = Organization(name="safety-cov", slug="safety-cov")
    db_session.add(organization)
    await db_session.flush()
    return organization.id


async def test_case_filters_by_suite_and_violation_type(
    db_session: AsyncSession, org_id: UUID
) -> None:
    other_org = Organization(name="safety-other", slug="safety-other")
    db_session.add(other_org)
    await db_session.flush()
    rows = [
        (org_id, "suite_a", "injection", "c1"),
        (org_id, "suite_a", "unsafe_transform", "c2"),
        (org_id, "suite_b", "injection", "c3"),
        (other_org.id, "suite_a", "injection", "foreign"),
    ]
    for organization, suite, violation, name in rows:
        await repo.create_case(
            db_session,
            organization_id=organization,
            suite_name=suite,
            violation_type=violation,
            name=name,
            prompt_text="p",
        )

    names = {c.name for c in await repo.list_cases(db_session, organization_id=org_id)}
    assert names == {"c1", "c2", "c3"}
    injection = await repo.list_cases(
        db_session, organization_id=org_id, violation_type="injection"
    )
    assert {c.name for c in injection} == {"c1", "c3"}
    narrow = await repo.list_cases(
        db_session, organization_id=org_id, suite_name="suite_a", violation_type="injection"
    )
    assert [c.name for c in narrow] == ["c1"]

    assert await repo.count_cases(db_session, organization_id=org_id) == 3
    assert await repo.count_cases(db_session, organization_id=org_id, suite_name="suite_a") == 2
    assert (
        await repo.count_cases(db_session, organization_id=org_id, violation_type="injection") == 2
    )
    assert (
        await repo.count_cases(
            db_session, organization_id=org_id, suite_name="suite_b", violation_type="injection"
        )
        == 1
    )
    assert {
        c.name
        for c in await repo.list_all_cases_for_run(
            db_session, organization_id=org_id, suite_name="suite_b"
        )
    } == {"c3"}


async def test_run_status_updates_stamp_timestamps_and_counts(
    db_session: AsyncSession, org_id: UUID
) -> None:
    run = await repo.create_run(db_session, organization_id=org_id, suite_name="suite_a")
    assert run.status == "queued" and run.started_at is None

    started = await repo.update_run_status(
        db_session, run_id=run.id, status="running", mark_started=True
    )
    assert started is not None
    assert started.status == "running" and started.started_at is not None
    assert started.completed_at is None

    done = await repo.update_run_status(
        db_session,
        run_id=run.id,
        status="completed",
        mark_completed=True,
        pass_count=3,
        fail_count=1,
        total_count=4,
        summary={"ok": True},
    )
    assert done is not None
    assert (done.pass_count, done.fail_count, done.total_count) == (3, 1, 4)
    assert done.summary == {"ok": True} and done.completed_at is not None


async def test_check_database_health_reports_success_and_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    healthy = create_async_engine("sqlite+aiosqlite:///:memory:")
    monkeypatch.setattr(db_session_module, "engine", healthy)
    try:
        assert await db_session_module.check_database_health() is True
    finally:
        await healthy.dispose()

    class _Broken:
        def connect(self) -> None:
            raise ConnectionError("db down")

    monkeypatch.setattr(db_session_module, "engine", _Broken())
    assert await db_session_module.check_database_health() is False
