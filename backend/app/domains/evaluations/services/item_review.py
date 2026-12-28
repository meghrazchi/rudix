"""Human review of an item (R18-06): an override beside the judge score, never over it.

The run row is locked only to store the override and, later, to write the aggregates; the
aggregates are computed without the lock and off the event loop.

``summary.reviewed_metrics`` holds, per target, each judged metric with the overrides
applied (``method: judge_with_review``); ``summary.metric_report`` keeps the judge's own
numbers. Quality gates read the unreviewed keys.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.admin.repositories.usage import UsageRepository
from app.domains.evaluations.judge import JUDGE_METRICS, METHOD_JUDGE_WITH_REVIEW
from app.domains.evaluations.metrics.bootstrap import (
    MIN_UNITS,
    Sums,
    bootstrap_many,
)
from app.domains.evaluations.repositories.judge import JudgeRepository
from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.enums import EvaluationRunStatus as RunStatus
from app.models.evaluation import EvaluationQuestion, EvaluationResult, EvaluationRunItem
from app.models.evaluation_judge import EvaluationItemReview

logger = get_logger("evaluation.review")
_repo = JudgeRepository()
_control = RunControlRepository()
_usage = UsageRepository()
_OPEN = (RunStatus.queued.value, RunStatus.running.value, RunStatus.cancelling.value)
MAX_REASON_CHARS = 500


class ReviewNotFoundError(LookupError):
    """The run or item does not exist for this organization."""


class ReviewConflictError(ValueError):
    """The run or item cannot be reviewed now; the message is safe to show."""


class ReviewInvalidError(ValueError):
    """The override is malformed; the message is safe to show."""


def _judge_score(details: Any, metric: str) -> float | None:
    block = details.get("judge") if isinstance(details, Mapping) else None
    metrics = block.get("metrics") if isinstance(block, Mapping) else None
    entry = metrics.get(metric) if isinstance(metrics, Mapping) else None
    value = entry.get("score") if isinstance(entry, Mapping) else None
    return float(value) if isinstance(value, int | float) else None


async def record_review(
    session: AsyncSession,
    *,
    organization_id: UUID,
    run_id: UUID,
    item_id: UUID,
    metric: str,
    score: float,
    reason: str,
    reviewer_id: UUID | None,
) -> EvaluationItemReview:
    """Store (or replace) a reviewer's override and refresh the reviewed aggregates. Commits
    both."""
    reason = reason.strip()
    if metric not in JUDGE_METRICS:
        raise ReviewInvalidError("unknown metric")
    if isinstance(score, bool) or not 0 <= score <= 1:
        raise ReviewInvalidError("score must be between 0 and 1")
    if not reason or len(reason) > MAX_REASON_CHARS:
        raise ReviewInvalidError(f"reason must have 1 to {MAX_REASON_CHARS} characters")
    # The row lock serialises reviews of one run, so no refresh loses another's override.
    run = await _control.get(
        session, organization_id=organization_id, run_id=run_id, for_update=True
    )
    if run is None:
        raise ReviewNotFoundError("evaluation run not found")
    if run.status in _OPEN:
        raise ReviewConflictError("the run is not finished")
    row = (
        await session.execute(
            select(EvaluationRunItem.status, EvaluationResult.details)
            .outerjoin(EvaluationResult, EvaluationResult.run_item_id == EvaluationRunItem.id)
            .where(
                EvaluationRunItem.id == item_id,
                EvaluationRunItem.evaluation_run_id == run_id,
                EvaluationRunItem.organization_id == organization_id,
            )
        )
    ).one_or_none()
    if row is None:
        raise ReviewNotFoundError("evaluation run item not found")
    if row[0] != ItemStatus.scored.value:
        raise ReviewConflictError("only a scored item can be reviewed")
    review = await _repo.upsert_review(
        session,
        organization_id=organization_id,
        run_id=run_id,
        item_id=item_id,
        metric=metric,
        judge_score=_judge_score(row[1], metric),
        override_score=float(score),
        reason=reason,
        reviewer_id=reviewer_id,
    )
    await _usage.create_audit_log(
        session,
        organization_id=organization_id,
        user_id=reviewer_id,
        action="evaluation.item.reviewed",
        resource_type="evaluation_run",
        resource_id=run_id,
        metadata={"run_item_id": str(item_id), "metric": metric},
    )
    await session.commit()
    await refresh_reviewed_metrics(session, organization_id=organization_id, run_id=run_id)
    logger.info(
        "evaluation.item.reviewed",
        organization_id=str(organization_id),
        run_id=str(run_id),
        run_item_id=str(item_id),
        metric=metric,
    )
    return review


REFRESH_ATTEMPTS = 3


async def _overrides(
    session: AsyncSession, *, organization_id: UUID, run_id: UUID
) -> dict[tuple[UUID, str], float]:
    return {
        (review.run_item_id, review.metric): review.override_score
        for review in await _repo.list_reviews(
            session, organization_id=organization_id, run_id=run_id
        )
    }


async def refresh_reviewed_metrics(
    session: AsyncSession, *, organization_id: UUID, run_id: UUID
) -> None:
    """Recompute the reviewed aggregates and commit them. If another review arrived while
    computing, compute again; the last attempt holds the run lock so that it must settle."""
    attempt = 0
    while True:
        attempt += 1
        if attempt >= REFRESH_ATTEMPTS:
            await _control.get(
                session, organization_id=organization_id, run_id=run_id, for_update=True
            )
        seen = await _overrides(session, organization_id=organization_id, run_id=run_id)
        reviewed = await reviewed_metrics(session, organization_id=organization_id, run_id=run_id)
        run = await _control.get(
            session, organization_id=organization_id, run_id=run_id, for_update=True
        )
        if run is None:
            break
        # The last attempt took the run lock first: no review can have arrived since.
        if attempt < REFRESH_ATTEMPTS and seen != await _overrides(
            session, organization_id=organization_id, run_id=run_id
        ):
            await session.rollback()
            continue
        summary = (run.config or {}).get("metrics_summary")
        if isinstance(summary, dict):
            await _control.merge_config(
                session,
                organization_id=organization_id,
                run_id=run_id,
                patch={"metrics_summary": {**summary, "reviewed_metrics": reviewed}},
            )
        break
    await session.commit()


async def reviewed_metrics(
    session: AsyncSession, *, organization_id: UUID, run_id: UUID
) -> list[dict[str, Any]]:
    """Per target, each judged metric with the overrides applied: question means (trials
    first), weighted by the question weight, with a bootstrap interval."""
    reviews = await _overrides(session, organization_id=organization_id, run_id=run_id)
    rows = (
        await session.execute(
            select(
                EvaluationRunItem.id,
                EvaluationRunItem.target_index,
                EvaluationRunItem.evaluation_question_id,
                EvaluationQuestion.weight,
                EvaluationResult.details[("judge", "metrics")],
            )
            .join(EvaluationResult, EvaluationResult.run_item_id == EvaluationRunItem.id)
            .join(
                EvaluationQuestion,
                EvaluationQuestion.id == EvaluationRunItem.evaluation_question_id,
            )
            .where(
                EvaluationRunItem.evaluation_run_id == run_id,
                EvaluationRunItem.organization_id == organization_id,
                EvaluationRunItem.status == ItemStatus.scored.value,
            )
        )
    ).all()
    return await asyncio.to_thread(_aggregate, list(rows), reviews)


def _aggregate(rows: list[Any], reviews: Mapping[tuple[UUID, str], float]) -> list[dict[str, Any]]:
    # target -> metric -> question -> (weight, values)
    values: dict[int, dict[str, dict[UUID, tuple[float, list[float]]]]] = {}
    overrides: dict[tuple[int, str], int] = {}
    for item_id, target, question_id, weight, judged in rows:
        for metric in JUDGE_METRICS:
            override = reviews.get((item_id, metric))
            value = (
                override
                if override is not None
                else _judge_score({"judge": {"metrics": judged}}, metric)
            )
            if value is None:
                continue
            if override is not None:
                overrides[(target, metric)] = overrides.get((target, metric), 0) + 1
            questions = values.setdefault(target, {}).setdefault(metric, {})
            questions.setdefault(question_id, (float(weight or 1.0), []))[1].append(value)
    return [
        {
            "target_index": target,
            "method": METHOD_JUDGE_WITH_REVIEW,
            "metrics": {
                metric: _block(questions, metric, overrides.get((target, metric), 0))
                for metric, questions in sorted(metrics.items())
            },
        }
        for target, metrics in sorted(values.items())
    ]


def _block(
    questions: Mapping[UUID, tuple[float, list[float]]], metric: str, overrides: int
) -> dict[str, Any]:
    ordered = [questions[key] for key in sorted(questions, key=str)]
    numerator = [weight * sum(values) / len(values) for weight, values in ordered]
    denominator = [weight for weight, _ in ordered]

    def mean(sums: Sums) -> float | None:
        total = sums("den")
        return sums("num") / total if total > 0 else None

    total = sum(denominator)
    block: dict[str, Any] = {
        "value": round(sum(numerator) / total, 4) if total > 0 else None,
        "n": len(ordered),
        "overrides": overrides,
        "ci": None,
    }
    if len(ordered) >= MIN_UNITS:
        from app.domains.evaluations.services.run_statistics import stats_config

        result = bootstrap_many(
            len(ordered),
            {"num": numerator, "den": denominator},
            {metric: mean},
            config=stats_config(settings),
            key="reviewed",
        )
        interval = result.intervals.get(metric)
        block["ci"] = interval.as_dict() if interval is not None else None
    return block
