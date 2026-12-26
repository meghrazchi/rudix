"""Reads and the retry reset behind the run routes (R18-09)."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.repositories.run_items import retryable
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.evaluation import (
    EvaluationQuestion,
    EvaluationResult,
    EvaluationRunItem,
)
from app.models.evaluation_judge import EvaluationItemReview

# (target index, question id, trial): the unique slot of an item inside its run.
Slot = tuple[int, UUID, int]


async def question_ids_with_tag(
    session: AsyncSession, *, evaluation_set_id: UUID, tag: str
) -> set[UUID]:
    rows = await session.execute(
        select(EvaluationQuestion.id, EvaluationQuestion.metadata_json).where(
            EvaluationQuestion.evaluation_set_id == evaluation_set_id
        )
    )
    found = set()
    for question_id, metadata in rows.all():
        tags = (metadata or {}).get("tags")
        if isinstance(tags, list) and tag in {t.strip() for t in tags if isinstance(t, str)}:
            found.add(question_id)
    return found


async def list_items(
    session: AsyncSession,
    *,
    organization_id: UUID,
    run_id: UUID,
    limit: int,
    after: Slot | None = None,
    status: str | None = None,
    target_index: int | None = None,
    question_ids: Sequence[UUID] | None = None,
) -> list[tuple[EvaluationRunItem, str, EvaluationResult | None]]:
    """A keyset page of items in slot order; one row more than ``limit`` when there is more."""
    item = EvaluationRunItem
    query = (
        select(item, EvaluationQuestion.question, EvaluationResult)
        .join(EvaluationQuestion, EvaluationQuestion.id == item.evaluation_question_id)
        .outerjoin(
            EvaluationResult,
            and_(
                EvaluationResult.run_item_id == item.id,
                EvaluationResult.organization_id == organization_id,
            ),
        )
        .where(item.organization_id == organization_id, item.evaluation_run_id == run_id)
        .order_by(item.target_index, item.evaluation_question_id, item.trial)
        .limit(limit + 1)
    )
    if status is not None:
        query = query.where(item.status == status)
    if target_index is not None:
        query = query.where(item.target_index == target_index)
    if question_ids is not None:
        query = query.where(item.evaluation_question_id.in_(list(question_ids)))
    if after is not None:
        target, question_id, trial = after
        query = query.where(
            or_(
                item.target_index > target,
                and_(item.target_index == target, item.evaluation_question_id > question_id),
                and_(
                    item.target_index == target,
                    item.evaluation_question_id == question_id,
                    item.trial > trial,
                ),
            )
        )
    return [(row[0], row[1], row[2]) for row in (await session.execute(query)).all()]


async def reviews_of(
    session: AsyncSession, *, organization_id: UUID, item_ids: Sequence[UUID]
) -> dict[UUID, list[EvaluationItemReview]]:
    if not item_ids:
        return {}
    rows = await session.execute(
        select(EvaluationItemReview)
        .where(
            EvaluationItemReview.organization_id == organization_id,
            EvaluationItemReview.run_item_id.in_(list(item_ids)),
        )
        .order_by(EvaluationItemReview.metric)
    )
    out: dict[UUID, list[EvaluationItemReview]] = {}
    for review in rows.scalars():
        out.setdefault(review.run_item_id, []).append(review)
    return out


async def export_page(
    session: AsyncSession,
    *,
    organization_id: UUID,
    run_id: UUID,
    after_id: UUID | None,
    limit: int,
) -> list[tuple[EvaluationResult, str, EvaluationRunItem | None]]:
    """Results by id (runs of both engines), with the question text and the item if any."""
    query = (
        select(EvaluationResult, EvaluationQuestion.question, EvaluationRunItem)
        .join(
            EvaluationQuestion,
            EvaluationQuestion.id == EvaluationResult.evaluation_question_id,
        )
        .outerjoin(EvaluationRunItem, EvaluationRunItem.id == EvaluationResult.run_item_id)
        .where(
            EvaluationResult.evaluation_run_id == run_id,
            or_(
                EvaluationResult.organization_id == organization_id,
                EvaluationResult.organization_id.is_(None),
            ),
        )
        .order_by(EvaluationResult.id)
        .limit(limit)
    )
    if after_id is not None:
        query = query.where(EvaluationResult.id > after_id)
    return [(row[0], row[1], row[2]) for row in (await session.execute(query)).all()]


async def reset_errored_items(
    session: AsyncSession, *, organization_id: UUID, run_id: UUID
) -> None:
    """Errored items, and those a stop skipped, back to pending with fresh attempts. Only
    for a run no worker holds."""
    await session.execute(
        update(EvaluationRunItem)
        .where(
            EvaluationRunItem.evaluation_run_id == run_id,
            EvaluationRunItem.organization_id == organization_id,
            retryable(),
        )
        .values(
            status=ItemStatus.pending.value,
            attempt=0,
            error_code=None,
            started_at=None,
            completed_at=None,
            duration_ms=None,
        )
        .execution_options(synchronize_session=False)
    )
