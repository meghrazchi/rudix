"""R18-04 review fixes: the launcher check and the pin of runs planned without a version."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.models.evaluation import EvaluationRun, EvaluationRunItem
from app.workers.evaluation.engine.entry import drive
from tests.evaluation_engine_support import add_launcher, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_repo = EvaluationRepository()


async def _run(session: AsyncSession, run_id: str) -> EvaluationRun:
    run = (
        await session.execute(select(EvaluationRun).where(EvaluationRun.id == UUID(run_id)))
    ).scalar_one()
    await session.refresh(run)
    return run


async def _go(run_id: str, user_id: str | None) -> dict[str, Any]:
    return await drive(run_id, request_id=None, organization_id=None, user_id=user_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "active"), [("member", True), ("admin", False)], ids=["demoted", "deactivated"]
)
async def test_a_launcher_who_lost_the_role_fails_the_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, role: str, active: bool
) -> None:
    run_id, org_id, doc_id, chunk_id = await seed(db_session, ["q1"], config={"run_engine": "v2"})
    env = make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    user = await add_launcher(db_session, org_id, role=role, active=active)
    result = await _go(run_id, user)
    assert result["status"] == "failed"
    run = await _run(db_session, run_id)
    assert run.error_code == "launcher_not_allowed"
    assert sum(env.retrieval.calls.values()) == 0


@pytest.mark.asyncio
async def test_an_admin_launcher_runs(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id, org_id, doc_id, chunk_id = await seed(db_session, ["q1"], config={"run_engine": "v2"})
    make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    user = await add_launcher(db_session, org_id)
    assert (await _go(run_id, user))["status"] == "completed"


@pytest.mark.asyncio
async def test_a_live_run_ignores_a_version_published_between_slices(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id, org_id, doc_id, chunk_id = await seed(
        db_session, ["q1", "q2"], config={"run_engine": "v2"}
    )
    make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 0)
    await _go(run_id, None)  # plans against the live draft questions
    run = await _run(db_session, run_id)
    assert run.dataset_version_id is None
    await _repo.publish_evaluation_set(
        db_session,
        evaluation_set_id=run.evaluation_set_id,
        organization_id=org_id,
        published_by_id=None,
    )
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 600)
    result = await _go(run_id, None)
    assert result["status"] == "completed"
    run = await _run(db_session, run_id)
    assert run.dataset_version_id is None
    pinned = run.summary["run"]["pinned"]
    assert pinned["source"] == "live" and pinned["draft"] is True
    items = (
        await db_session.execute(
            select(EvaluationRunItem).where(EvaluationRunItem.evaluation_run_id == run.id)
        )
    ).scalars()
    assert {i.status for i in items} == {"scored"}
