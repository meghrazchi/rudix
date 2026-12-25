"""Rows a comparison reads, and the pinned reference run of a dataset (R18-07).

Every method takes the organization and filters by it. A run of one organization is never
returned to another: the caller turns ``None`` into ``404``.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.comparison.report import (
    QuestionData,
    RunData,
    is_scored,
)
from app.domains.evaluations.metrics.item import RECORD_KEY
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.evaluation import (
    EvaluationQuestion,
    EvaluationResult,
    EvaluationRun,
    EvaluationRunItem,
    EvaluationSet,
)
from app.models.evaluation_reference import EvaluationReferenceRun


class ComparisonRepository:
    async def get_run(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> EvaluationRun | None:
        statement = (
            select(EvaluationRun)
            .join(EvaluationSet, EvaluationSet.id == EvaluationRun.evaluation_set_id)
            .where(EvaluationRun.id == run_id, EvaluationSet.organization_id == organization_id)
        )
        return (await session.execute(statement)).scalar_one_or_none()

    async def load(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        target_index: int = 0,
    ) -> RunData | None:
        """The items of one target of a run (bounded by the run's item limit)."""
        run = await self.get_run(session, organization_id=organization_id, run_id=run_id)
        if run is None:
            return None
        data = RunData(
            run_id=run.id,
            evaluation_set_id=run.evaluation_set_id,
            dataset_version_id=run.dataset_version_id,
            fingerprint=run.fingerprint,
        )
        rows = await session.execute(
            select(
                EvaluationRunItem.id,
                EvaluationRunItem.evaluation_question_id,
                EvaluationRunItem.question_hash,
                EvaluationRunItem.status,
                EvaluationQuestion.weight,
                # The metric record only: full details and answers are megabytes per run.
                EvaluationResult.details[RECORD_KEY],
            )
            .outerjoin(EvaluationResult, EvaluationResult.run_item_id == EvaluationRunItem.id)
            .outerjoin(
                EvaluationQuestion,
                EvaluationQuestion.id == EvaluationRunItem.evaluation_question_id,
            )
            .where(
                EvaluationRunItem.evaluation_run_id == run_id,
                EvaluationRunItem.organization_id == organization_id,
                EvaluationRunItem.target_index == target_index,
            )
            .order_by(EvaluationRunItem.trial, EvaluationRunItem.id)
        )
        for item_id, question_id, question_hash, status, weight, record in rows.all():
            question = data.questions.get(question_id)
            if question is None:
                question = data.questions[question_id] = QuestionData(
                    question_hash=question_hash,
                    weight=float(weight if weight is not None else 1.0),
                    item_id=item_id,
                )
            if status == ItemStatus.errored.value:
                question.errored += 1
            elif is_scored(status) and isinstance(record, dict):
                question.records.append(record)
        return data

    async def answers(
        self, session: AsyncSession, *, organization_id: UUID, item_ids: list[UUID]
    ) -> dict[UUID, str]:
        """The answers of one page of items."""
        if not item_ids:
            return {}
        rows = await session.execute(
            select(EvaluationResult.run_item_id, EvaluationResult.generated_answer).where(
                EvaluationResult.organization_id == organization_id,
                EvaluationResult.run_item_id.in_(item_ids),
            )
        )
        return {row[0]: row[1] for row in rows.all()}

    async def question_texts(
        self, session: AsyncSession, *, evaluation_set_id: UUID, question_ids: list[UUID]
    ) -> dict[UUID, str]:
        if not question_ids:
            return {}
        rows = await session.execute(
            select(EvaluationQuestion.id, EvaluationQuestion.question).where(
                EvaluationQuestion.evaluation_set_id == evaluation_set_id,
                EvaluationQuestion.id.in_(question_ids),
            )
        )
        return {row[0]: row[1] for row in rows.all()}

    async def get_reference(
        self, session: AsyncSession, *, organization_id: UUID, evaluation_set_id: UUID
    ) -> EvaluationReferenceRun | None:
        statement = select(EvaluationReferenceRun).where(
            EvaluationReferenceRun.organization_id == organization_id,
            EvaluationReferenceRun.evaluation_set_id == evaluation_set_id,
        )
        return (await session.execute(statement)).scalar_one_or_none()
