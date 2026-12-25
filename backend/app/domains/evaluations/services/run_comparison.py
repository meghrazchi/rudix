"""Compare runs, list changed questions, pin the reference run (R18-07).

The service calls behind the R18-09 routes. ``None`` and ``ComparisonNotFoundError`` mean
"not found for this organization" (``404``). Changed questions carry both answers, so the
caller must be allowed to read run results.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.admin.repositories.usage import UsageRepository
from app.domains.evaluations.comparison.report import (
    CompareOptions,
    RunData,
    build_comparison,
    changed_questions,
)
from app.domains.evaluations.comparison.targets import matching_target
from app.domains.evaluations.repositories.comparison import ComparisonRepository
from app.domains.evaluations.services.run_statistics import stats_config
from app.domains.quality_gates.services.dataset_rules import unmeasured_items
from app.models.enums import EvaluationRunStatus
from app.models.evaluation_reference import EvaluationReferenceRun

logger = get_logger("evaluation.comparison")
_repo = ComparisonRepository()
_usage = UsageRepository()
MAX_PAGE = 100


class ComparisonNotFoundError(LookupError):
    """A run or dataset that does not exist for this organization."""


class ComparisonInvalidError(ValueError):
    """The two runs cannot be compared; the message is safe to show."""


def compare_options(tolerance: float | None = None) -> CompareOptions:
    return CompareOptions(
        stats=stats_config(settings),
        tolerance=settings.evaluation_regression_tolerance if tolerance is None else tolerance,
        permutations=settings.evaluation_comparison_permutations,
        min_pairs=settings.evaluation_regression_min_pairs,
    )


async def _load_pair(
    session: AsyncSession,
    *,
    organization_id: UUID,
    run_id: UUID,
    reference_run_id: UUID | None,
    target_index: int,
) -> tuple[RunData, RunData]:
    candidate = await _repo.load(
        session, organization_id=organization_id, run_id=run_id, target_index=target_index
    )
    if candidate is None:
        raise ComparisonNotFoundError("evaluation run not found")
    if reference_run_id is None:
        pinned = await _repo.get_reference(
            session,
            organization_id=organization_id,
            evaluation_set_id=candidate.evaluation_set_id,
        )
        if pinned is None:
            raise ComparisonInvalidError("no reference run is pinned for this dataset")
        reference_run_id = pinned.run_id
    reference_run = await _repo.get_run(
        session, organization_id=organization_id, run_id=reference_run_id
    )
    candidate_run = await _repo.get_run(session, organization_id=organization_id, run_id=run_id)
    if reference_run is None or candidate_run is None:
        raise ComparisonNotFoundError("reference run not found")
    if reference_run.evaluation_set_id != candidate.evaluation_set_id:
        raise ComparisonInvalidError("the runs measured different datasets")
    reference_index = matching_target(
        candidate_run.config or {}, reference_run.config or {}, target_index
    )
    if reference_index is None:
        raise ComparisonInvalidError("the reference run has no target matching this one")
    reference = await _repo.load(
        session,
        organization_id=organization_id,
        run_id=reference_run_id,
        target_index=reference_index,
    )
    if reference is None:
        raise ComparisonNotFoundError("reference run not found")
    if not any(q.records for q in candidate.questions.values()) or not any(
        q.records for q in reference.questions.values()
    ):
        raise ComparisonInvalidError("a run has no per-item metric records to compare")
    return reference, candidate


async def compare_runs(
    session: AsyncSession,
    *,
    organization_id: UUID,
    run_id: UUID,
    reference_run_id: UUID | None = None,
    target_index: int = 0,
    tolerance: float | None = None,
) -> dict[str, Any]:
    """Against ``reference_run_id``, else the dataset's pinned reference run."""
    reference, candidate = await _load_pair(
        session,
        organization_id=organization_id,
        run_id=run_id,
        reference_run_id=reference_run_id,
        target_index=target_index,
    )
    return await asyncio.to_thread(
        build_comparison, reference, candidate, options=compare_options(tolerance)
    )


async def changed_question_ids(
    session: AsyncSession,
    *,
    organization_id: UUID,
    run_id: UUID,
    reference_run_id: UUID | None = None,
    target_index: int = 0,
    change: str | None = None,
) -> list[UUID]:
    """Questions that changed between pass and fail (``change``: ``regressed`` or ``fixed``)."""
    reference, candidate = await _load_pair(
        session,
        organization_id=organization_id,
        run_id=run_id,
        reference_run_id=reference_run_id,
        target_index=target_index,
    )
    return [
        question_id
        for question_id, kind in changed_questions(reference, candidate)
        if change is None or kind == change
    ]


async def changed_items(
    session: AsyncSession,
    *,
    organization_id: UUID,
    run_id: UUID,
    reference_run_id: UUID | None = None,
    target_index: int = 0,
    after_question_id: UUID | None = None,
    change: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Keyset page (by question id) of the questions that changed between pass and fail."""
    reference, candidate = await _load_pair(
        session,
        organization_id=organization_id,
        run_id=run_id,
        reference_run_id=reference_run_id,
        target_index=target_index,
    )
    limit = max(1, min(limit, MAX_PAGE))
    changes = [
        (question_id, kind)
        for question_id, kind in changed_questions(reference, candidate)
        if (change is None or kind == change)
        and (after_question_id is None or str(question_id) > str(after_question_id))
    ]
    page = changes[:limit]
    answers = await _repo.answers(
        session,
        organization_id=organization_id,
        item_ids=[
            item_id
            for question_id, _ in page
            for data in (reference, candidate)
            if (item_id := data.questions[question_id].item_id) is not None
        ],
    )
    texts = await _repo.question_texts(
        session,
        evaluation_set_id=candidate.evaluation_set_id,
        question_ids=[question_id for question_id, _ in page],
    )
    return {
        "items": [
            {
                "question_id": str(question_id),
                "question": texts.get(question_id),
                "change": kind,
                "reference_item_id": str(reference.questions[question_id].item_id),
                "candidate_item_id": str(candidate.questions[question_id].item_id),
                "reference_answer": answers.get(
                    reference.questions[question_id].item_id or question_id
                ),
                "candidate_answer": answers.get(
                    candidate.questions[question_id].item_id or question_id
                ),
            }
            for question_id, kind in page
        ],
        "next_after_question_id": str(page[-1][0]) if len(changes) > limit else None,
    }


async def _write_reference(
    session: AsyncSession,
    current: EvaluationReferenceRun | None,
    *,
    organization_id: UUID,
    evaluation_set_id: UUID,
    values: dict[str, Any],
) -> EvaluationReferenceRun:
    """Insert or update the dataset's one pin, also when two first pins race."""
    if current is None:
        try:
            async with session.begin_nested():
                row = EvaluationReferenceRun(
                    organization_id=organization_id,
                    evaluation_set_id=evaluation_set_id,
                    **values,
                )
                session.add(row)
                await session.flush()
            return row
        except IntegrityError:
            current = await _repo.get_reference(
                session, organization_id=organization_id, evaluation_set_id=evaluation_set_id
            )
            if current is None:
                raise
    for name, value in values.items():
        setattr(current, name, value)
    await session.flush()
    return current


async def pin_reference_run(
    session: AsyncSession,
    *,
    organization_id: UUID,
    evaluation_set_id: UUID,
    run_id: UUID | None,
    user_id: UUID | None,
) -> EvaluationReferenceRun | None:
    """Pin (or with ``run_id=None`` unpin) the dataset's reference run; the caller commits."""
    current = await _repo.get_reference(
        session, organization_id=organization_id, evaluation_set_id=evaluation_set_id
    )
    if run_id is None:
        if current is not None:
            await session.delete(current)
            await session.flush()
        row = None
    else:
        run = await _repo.get_run(session, organization_id=organization_id, run_id=run_id)
        if run is None or run.evaluation_set_id != evaluation_set_id:
            raise ComparisonNotFoundError("evaluation run not found")
        if run.status != EvaluationRunStatus.completed.value:
            raise ComparisonInvalidError("only a completed run can be the reference")
        if (run.config or {}).get("dataset_draft") is True:
            raise ComparisonInvalidError("a run on a draft dataset cannot be the reference")
        summary = (run.config or {}).get("metrics_summary")
        stored = summary.get("run") if isinstance(summary, dict) else None
        if unmeasured_items(stored if isinstance(stored, dict) else {}):
            raise ComparisonInvalidError("a run that skipped items cannot be the reference")
        row = await _write_reference(
            session,
            current,
            organization_id=organization_id,
            evaluation_set_id=evaluation_set_id,
            values={"run_id": run_id, "pinned_by_id": user_id},
        )
    await _usage.create_audit_log(
        session,
        organization_id=organization_id,
        user_id=user_id,
        action="evaluation.reference_run.pinned" if run_id else "evaluation.reference_run.unpinned",
        resource_type="evaluation_set",
        resource_id=evaluation_set_id,
        metadata={"evaluation_run_id": str(run_id) if run_id else None},
    )
    return row


async def reference_comparison(
    session: AsyncSession, *, organization_id: UUID, run_id: UUID
) -> dict[str, Any] | None:
    """What a finished run stores about the pinned reference (``None`` when there is none or
    the two cannot be compared)."""
    try:
        comparison = await compare_runs(session, organization_id=organization_id, run_id=run_id)
    except ComparisonInvalidError:
        return None
    if comparison["reference_run_id"] == comparison["candidate_run_id"]:
        return None
    if comparison["regressions"]:
        logger.warning(
            "evaluation.reference.regression",
            organization_id=str(organization_id),
            run_id=str(run_id),
            metrics=comparison["regressions"],
        )
    return comparison
