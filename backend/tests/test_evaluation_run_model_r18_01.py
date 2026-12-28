"""Run data model: statuses, run items, results by run item, tenant scope (1.8.0, R18-01)."""

from __future__ import annotations

from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tenant_context import tenant_scoped_session
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.models import Organization
from app.models.enums import (
    EvaluationRunItemStatus,
    EvaluationRunOutcome,
    EvaluationRunStatus,
    EvaluationRunTrigger,
)
from app.models.evaluation import (
    EvaluationQuestion,
    EvaluationResult,
    EvaluationRun,
    EvaluationRunItem,
    EvaluationSet,
)

repo = EvaluationRepository()


async def _dataset(db: AsyncSession, slug: str) -> tuple[Organization, EvaluationSet, UUID]:
    organization = Organization(name=slug, slug=slug)
    db.add(organization)
    await db.flush()
    dataset = await repo.create_evaluation_set(db, organization_id=organization.id, name=slug)
    question = EvaluationQuestion(evaluation_set_id=dataset.id, question="What is it?")
    db.add(question)
    await db.flush()
    return organization, dataset, question.id


@pytest_asyncio.fixture
async def world(db_session: AsyncSession) -> dict[str, tuple[Organization, EvaluationSet, UUID]]:
    return {
        "a": await _dataset(db_session, "run-model-a"),
        "b": await _dataset(db_session, "run-model-b"),
    }


def test_enum_values_are_the_documented_ones() -> None:
    assert {s.value for s in EvaluationRunStatus} == {
        "queued",
        "running",
        "completed",
        "failed",
        "cancelling",
        "cancelled",
    }
    assert {o.value for o in EvaluationRunOutcome} == {
        "passed",
        "completed_with_errors",
        "failed",
        "cancelled",
        "budget_exceeded",
    }
    assert {t.value for t in EvaluationRunTrigger} == {
        "user",
        "service_account",
        "schedule",
        "ci",
    }
    assert {i.value for i in EvaluationRunItemStatus} == {
        "pending",
        "running",
        "scored",
        "errored",
        "skipped",
    }


async def test_create_run_and_result_derive_the_organization(
    db_session: AsyncSession, world: dict[str, tuple[Organization, EvaluationSet, UUID]]
) -> None:
    organization, dataset, question_id = world["a"]
    run = await repo.create_evaluation_run(db_session, evaluation_set_id=dataset.id)
    assert run.organization_id == organization.id
    assert (run.triggered_by, run.items_total, run.items_done, run.items_errored) == (
        "user",
        0,
        0,
        0,
    )
    assert run.outcome is None and run.summary is None and run.fingerprint is None
    result = await repo.create_evaluation_result(
        db_session, evaluation_run_id=run.id, evaluation_question_id=question_id
    )
    assert result.organization_id == organization.id
    assert (result.target_index, result.trial, result.run_item_id) == (0, 0, None)


async def test_explicit_organization_is_kept(
    db_session: AsyncSession, world: dict[str, tuple[Organization, EvaluationSet, UUID]]
) -> None:
    organization, dataset, question_id = world["a"]
    run = await repo.create_evaluation_run(
        db_session, evaluation_set_id=dataset.id, organization_id=organization.id
    )
    result = await repo.create_evaluation_result(
        db_session,
        evaluation_run_id=run.id,
        evaluation_question_id=question_id,
        organization_id=organization.id,
    )
    assert run.organization_id == result.organization_id == organization.id


async def test_summary_is_mirrored_into_its_column_and_config(
    db_session: AsyncSession, world: dict[str, tuple[Organization, EvaluationSet, UUID]]
) -> None:
    _, dataset, _ = world["a"]
    run = await repo.create_evaluation_run(
        db_session, evaluation_set_id=dataset.id, config={"top_k": 5}
    )
    summary = {"total_questions": 3, "avg_retrieval_score": 0.5}
    updated = await repo.update_evaluation_run_config(
        db_session, evaluation_run_id=run.id, config_patch={"metrics_summary": summary}
    )
    assert updated is not None
    assert updated.summary == summary
    assert updated.config == {"top_k": 5, "metrics_summary": summary}
    # A patch without a summary leaves the column alone.
    again = await repo.update_evaluation_run_config(
        db_session, evaluation_run_id=run.id, config_patch={"note": "x"}
    )
    assert again is not None and again.summary == summary


async def test_new_statuses_are_accepted(
    db_session: AsyncSession, world: dict[str, tuple[Organization, EvaluationSet, UUID]]
) -> None:
    _, dataset, _ = world["a"]
    run = await repo.create_evaluation_run(db_session, evaluation_set_id=dataset.id)
    for status in (EvaluationRunStatus.cancelling, EvaluationRunStatus.cancelled):
        updated = await repo.update_evaluation_run_status(
            db_session, evaluation_run_id=run.id, status=status.value
        )
        assert updated is not None and updated.status == status.value


async def test_run_item_slot_is_unique_and_result_is_unique_per_item(
    db_session: AsyncSession, world: dict[str, tuple[Organization, EvaluationSet, UUID]]
) -> None:
    organization, dataset, question_id = world["a"]
    run = await repo.create_evaluation_run(db_session, evaluation_set_id=dataset.id)

    def item(trial: int = 0, target_index: int = 0) -> EvaluationRunItem:
        return EvaluationRunItem(
            organization_id=organization.id,
            evaluation_run_id=run.id,
            evaluation_question_id=question_id,
            question_hash="0" * 64,
            trial=trial,
            target_index=target_index,
        )

    first = item()
    db_session.add_all([first, item(trial=1), item(target_index=1)])
    await db_session.flush()
    assert (first.status, first.attempt) == ("pending", 0)

    nested = await db_session.begin_nested()
    db_session.add(item())
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await nested.rollback()

    db_session.add(
        EvaluationResult(
            organization_id=organization.id,
            evaluation_run_id=run.id,
            evaluation_question_id=question_id,
            run_item_id=first.id,
        )
    )
    await db_session.flush()
    nested = await db_session.begin_nested()
    db_session.add(
        EvaluationResult(
            organization_id=organization.id,
            evaluation_run_id=run.id,
            evaluation_question_id=question_id,
            run_item_id=first.id,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await nested.rollback()


async def test_idempotency_key_is_unique_per_organization_only(
    db_session: AsyncSession, world: dict[str, tuple[Organization, EvaluationSet, UUID]]
) -> None:
    _, dataset_a, _ = world["a"]
    _, dataset_b, _ = world["b"]
    first = await repo.create_evaluation_run(db_session, evaluation_set_id=dataset_a.id)
    other_org = await repo.create_evaluation_run(db_session, evaluation_set_id=dataset_b.id)
    first.idempotency_key = other_org.idempotency_key = "key-1"
    await db_session.flush()  # same key in two organizations is fine
    nested = await db_session.begin_nested()
    second = await repo.create_evaluation_run(db_session, evaluation_set_id=dataset_a.id)
    second.idempotency_key = "key-1"
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await nested.rollback()


async def test_deleting_a_run_removes_its_items(
    db_session: AsyncSession, world: dict[str, tuple[Organization, EvaluationSet, UUID]]
) -> None:
    organization, dataset, question_id = world["a"]
    run = await repo.create_evaluation_run(db_session, evaluation_set_id=dataset.id)
    db_session.add(
        EvaluationRunItem(
            organization_id=organization.id,
            evaluation_run_id=run.id,
            evaluation_question_id=question_id,
            question_hash="1" * 64,
        )
    )
    await db_session.flush()
    await db_session.delete(run)
    await db_session.flush()
    rows = (await db_session.execute(select(EvaluationRunItem))).scalars().all()
    assert rows == []


@pytest.mark.isolation
async def test_run_data_is_invisible_across_organizations(
    db_session: AsyncSession, world: dict[str, tuple[Organization, EvaluationSet, UUID]]
) -> None:
    org_a = world["a"][0]
    runs = {}
    for key, (org, dataset, question_id) in world.items():
        run = await repo.create_evaluation_run(db_session, evaluation_set_id=dataset.id)
        db_session.add(
            EvaluationRunItem(
                organization_id=org.id,
                evaluation_run_id=run.id,
                evaluation_question_id=question_id,
                question_hash="2" * 64,
            )
        )
        await repo.create_evaluation_result(
            db_session, evaluation_run_id=run.id, evaluation_question_id=question_id
        )
        runs[key] = run.id
    await db_session.flush()

    with tenant_scoped_session(db_session, org_a.id):
        seen_runs = (await db_session.execute(select(EvaluationRun.id))).scalars().all()
        seen_items = (await db_session.execute(select(EvaluationRunItem.evaluation_run_id))).all()
        seen_results = (
            (await db_session.execute(select(EvaluationResult.evaluation_run_id))).scalars().all()
        )
    assert seen_runs == [runs["a"]]
    assert [row[0] for row in seen_items] == [runs["a"]]
    assert seen_results == [runs["a"]]
    assert runs["b"] not in {*seen_runs, *seen_results}
