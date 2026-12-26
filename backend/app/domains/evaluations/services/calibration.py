"""The calibration set of an organization and a judge's agreement with it (R18-06, D19).

Examples hold text the labeller entered (question, answer, passages): untrusted input to the
judge, never logged. ``run_calibration`` judges every example with the current judge; cached
verdicts are reused, so a redelivered task pays and books usage once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.llm_call_context import collect_llm_calls
from app.core.logging import get_logger
from app.db.tenant_context import tenant_context_scope
from app.domains.admin.repositories.usage import UsageRepository
from app.domains.ai.profile.schemas import TaskType
from app.domains.ai.profile.service import resolve_task_profile
from app.domains.evaluations.fingerprint import hash_json
from app.domains.evaluations.judge import JUDGE_METRICS
from app.domains.evaluations.judge.agreement import agreement_of
from app.domains.evaluations.judge.config import JudgeConfig, resolve_judge_config
from app.domains.evaluations.judge.rubrics import JudgeInput
from app.domains.evaluations.judge.service import judge_item
from app.domains.evaluations.repositories.judge import JudgeRepository
from app.domains.evaluations.services.model_usage import record_model_usage
from app.models.evaluation_judge import EvaluationCalibrationExample

logger = get_logger("evaluation.calibration")
_repo = JudgeRepository()
_usage = UsageRepository()

MAX_TEXT_CHARS = 8000


class CalibrationError(ValueError):
    """A label that cannot be stored; the message is safe to show."""


def _text(value: str, name: str, *, required: bool = True) -> str:
    cleaned = value.strip()
    if required and not cleaned:
        raise CalibrationError(f"{name} must not be empty")
    if len(cleaned) > MAX_TEXT_CHARS:
        raise CalibrationError(f"{name} is longer than {MAX_TEXT_CHARS} characters")
    return cleaned


def _scores(raw: Mapping[str, Any]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for metric, value in raw.items():
        if metric not in JUDGE_METRICS:
            raise CalibrationError("human_scores has an unknown metric")
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1:
            raise CalibrationError("human scores must be numbers between 0 and 1")
        scores[metric] = float(value)
    if not scores:
        raise CalibrationError("human_scores must not be empty")
    return scores


async def add_example(
    session: AsyncSession,
    *,
    organization_id: UUID,
    created_by_id: UUID | None,
    question: str,
    answer: str,
    human_scores: Mapping[str, Any],
    expected_answer: str | None = None,
    context: Sequence[str] = (),
) -> EvaluationCalibrationExample:
    """Add one label; the caller commits."""
    if len(context) > settings.evaluation_judge_max_chunks:
        raise CalibrationError("too many context passages")
    count = await _repo.count_examples(session, organization_id=organization_id)
    if count >= settings.evaluation_calibration_max_examples:
        raise CalibrationError("the calibration set is full")
    row = EvaluationCalibrationExample(
        organization_id=organization_id,
        created_by_id=created_by_id,
        question=_text(question, "question"),
        answer=_text(answer, "answer"),
        expected_answer=_text(expected_answer, "expected_answer", required=False) or None
        if expected_answer is not None
        else None,
        context=[_text(passage, "context") for passage in context],
        human_scores=_scores(human_scores),
    )
    session.add(row)
    await session.flush()
    return row


async def list_examples(
    session: AsyncSession, *, organization_id: UUID, limit: int = 50, after_id: UUID | None = None
) -> list[EvaluationCalibrationExample]:
    return await _repo.list_examples(
        session,
        organization_id=organization_id,
        limit=max(1, min(limit, 100)),
        after_id=after_id,
    )


async def delete_example(session: AsyncSession, *, organization_id: UUID, example_id: UUID) -> bool:
    row = await _repo.get_example(session, organization_id=organization_id, example_id=example_id)
    if row is None:
        return False
    await session.delete(row)
    await session.flush()
    return True


async def labels_digest(session: AsyncSession, organization_id: UUID) -> str:
    return hash_json(
        await _repo.label_versions(
            session,
            organization_id=organization_id,
            limit=settings.evaluation_calibration_max_examples,
        )
    )


async def calibration_status(
    session: AsyncSession, *, organization_id: UUID, config_digest: str | None
) -> dict[str, Any]:
    """What a run says about its judge: verified only with a calibration of this exact
    judge; ``stale`` when the labels changed since."""
    row = (
        await _repo.get_calibration(
            session, organization_id=organization_id, config_digest=config_digest
        )
        if config_digest
        else None
    )
    if row is None or not (row.agreement or {}).get("metrics"):
        return {"verified": False, "example_count": 0, "metrics": {}, "stale": False}
    agreement = dict(row.agreement or {})
    metrics = {
        name: {**block, "verified": _enough(block)}
        for name, block in (agreement.get("metrics") or {}).items()
    }
    errors = agreement.get("judge_errors", 0)
    measured = sum(block.get("n", 0) for block in metrics.values())
    too_many_errors = errors > settings.evaluation_gate_max_error_rate * (measured + errors)
    return {
        "verified": not too_many_errors and all(block["verified"] for block in metrics.values()),
        "example_count": row.example_count,
        "metrics": metrics,
        "judge_errors": errors,
        "too_many_judge_errors": too_many_errors,
        "computed_at": row.computed_at.isoformat(),
        "stale": agreement.get("labels_digest") != await labels_digest(session, organization_id),
    }


def _enough(block: Mapping[str, Any]) -> bool:
    return int(block.get("n", 0)) >= settings.evaluation_judge_min_calibration_examples


def meets_agreement(status: Mapping[str, Any], minimum: float, needed: Sequence[str] = ()) -> bool:
    """On current labels, with few judge errors, every metric in ``needed`` (all measured
    ones when the gate names none) has enough labels and reaches ``minimum``."""
    if status.get("stale") or status.get("too_many_judge_errors"):
        return False
    metrics = status.get("metrics") or {}
    names = list(needed) or list(metrics)
    for name in names:
        block = metrics.get(name)
        if block is None or not _enough(block):
            return False
        rate = block.get("agreement_rate")
        if rate is None or rate < minimum:
            return False
    return bool(names)


async def current_judge(session: AsyncSession, organization_id: UUID) -> JudgeConfig:
    evaluation_profile = await resolve_task_profile(
        session, organization_id=organization_id, task_type=TaskType.evaluations
    )
    return await resolve_judge_config(
        session,
        organization_id=organization_id,
        evaluation_profile=evaluation_profile,
        answer_model=(evaluation_profile.provider_type, evaluation_profile.base_model),
    )


async def run_calibration(
    organization_id: UUID,
    *,
    session_factory: Callable[[], Any],
    provider_factory: Any,
    user_id: UUID | None = None,
    calibration_id: str | None = None,
) -> dict[str, Any]:
    """Judge the organization's examples and store the agreement of this configuration."""
    with tenant_context_scope(organization_id):
        async with session_factory() as session:
            config = await current_judge(session, organization_id)
            examples = await _repo.list_examples(
                session,
                organization_id=organization_id,
                limit=settings.evaluation_calibration_max_examples,
            )
            digest = await labels_digest(session, organization_id)
            data = [
                (
                    JudgeInput(
                        question=row.question,
                        answer=row.answer,
                        expected_answer=row.expected_answer,
                        contexts=tuple(row.context or ()),
                    ),
                    dict(row.human_scores or {}),
                )
                for row in examples
            ]
        pairs: dict[str, list[tuple[float, float]]] = {}
        errors = 0
        semaphore = asyncio.Semaphore(settings.evaluation_judge_max_concurrency)

        async def lookup(digests: Sequence[str]) -> dict[str, dict[str, Any]]:
            async with session_factory() as session:
                return await _repo.cached(session, organization_id=organization_id, digests=digests)

        async def one(item: JudgeInput, human: dict[str, Any]) -> tuple[Any, Any]:
            with collect_llm_calls() as collected:
                judgement = await judge_item(
                    config,
                    item,
                    [metric for metric in JUDGE_METRICS if metric in human],
                    organization_id=organization_id,
                    provider_factory=provider_factory,
                    semaphore=semaphore,
                    cache_lookup=lookup,
                )
            return judgement, collected.calls

        step = settings.evaluation_judge_max_concurrency
        for start in range(0, len(data), step):
            batch = data[start : start + step]
            results = await asyncio.gather(*(one(item, human) for item, human in batch))
            async with session_factory() as session:
                for (_, human), (judgement, calls) in zip(batch, results, strict=True):
                    await _repo.put_cached(
                        session, organization_id=organization_id, writes=judgement.cache_writes
                    )
                    await record_model_usage(
                        session,
                        _usage,
                        organization_id=organization_id,
                        user_id=user_id,
                        calls=calls,
                        metadata={"calibration_id": calibration_id or config.digest},
                    )
                    for metric, verdict in judgement.verdicts.items():
                        if verdict.score is None:
                            errors += 1
                            continue
                        pairs.setdefault(metric, []).append((float(human[metric]), verdict.score))
                await session.commit()
        agreement = {
            "metrics": {metric: agreement_of(values) for metric, values in pairs.items()},
            "judge_errors": errors,
            "labels_digest": digest,
        }
        async with session_factory() as session:
            await _repo.save_calibration(
                session,
                organization_id=organization_id,
                config_digest=config.digest,
                judge_provider=config.provider,
                judge_model=config.model,
                prompt_version=config.prompt_version,
                example_count=len(data),
                agreement=agreement,
            )
            await session.commit()
    logger.info(
        "evaluation.calibration.completed",
        organization_id=str(organization_id),
        examples=len(data),
        judge_errors=errors,
    )
    return {"example_count": len(data), "judge_errors": errors}
