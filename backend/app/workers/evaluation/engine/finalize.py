"""Finalize step: aggregate, set status and outcome, notify (R18-02).

Runs when no item is pending or running. The summary is computed from the stored items and
results (so any delivery can do it) and written before the status moves; the status move is
one conditional update from ``running`` or ``cancelling``, and only the delivery that wins it
emits the audit event and the notification, so finalize has effect once.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.logging import log_evaluation_event
from app.domains.evaluations.repositories.run_control import (
    RunControlRepository,
    engine_state_of,
)
from app.domains.evaluations.repositories.run_items import RunItemRepository
from app.domains.evaluations.services.evaluation_metrics_service import (
    EvaluationQuestionMetrics,
)
from app.models.document import Document
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.enums import EvaluationRunOutcome as Outcome
from app.models.enums import EvaluationRunStatus as RunStatus
from app.workers.evaluation import facade
from app.workers.evaluation.comparison import _build_target_summary, _derive_target_score
from app.workers.evaluation.config import ChunkingComparisonTarget
from app.workers.evaluation.corpus import ChunkingCorpusStats
from app.workers.evaluation.engine.errors import ERROR_ITEM_FAILED, ERROR_RATE
from app.workers.evaluation.engine.indexes import cleanup_run_indexes
from app.workers.evaluation.engine.stops import StopReason
from app.workers.evaluation.summary import assemble_metrics_summary
from app.workers.evaluation.target import RunContext

_control = RunControlRepository()
_items = RunItemRepository()
_METRIC_FIELDS = {field.name for field in fields(EvaluationQuestionMetrics)}
_EMPTY_STATS = ChunkingCorpusStats(0, None, None, None, None, {}, {}, {})
_OPEN_ITEMS = (ItemStatus.pending.value, ItemStatus.running.value)


def _metrics_of(details: dict[str, Any] | None) -> EvaluationQuestionMetrics | None:
    raw = details.get("metrics") if isinstance(details, dict) else None
    if not isinstance(raw, dict):
        return None
    try:
        return EvaluationQuestionMetrics(**{k: v for k, v in raw.items() if k in _METRIC_FIELDS})
    except TypeError:
        return None


def decide_final(
    *, stop: str | None, scored: int, errored: int
) -> tuple[RunStatus, Outcome, str | None]:
    """Terminal status, outcome and error code of a run whose items are all settled."""
    if stop == StopReason.cancel.value:
        return RunStatus.cancelled, Outcome.cancelled, None
    if stop == StopReason.budget.value:
        return RunStatus.failed, Outcome.budget_exceeded, StopReason.budget.value
    finished = scored + errored
    if stop == StopReason.error_rate.value or (
        finished > 0 and errored / finished > settings.evaluation_max_error_rate
    ):
        return RunStatus.failed, Outcome.failed, ERROR_RATE
    if scored == 0:
        return RunStatus.failed, Outcome.failed, ERROR_ITEM_FAILED
    outcome = Outcome.passed if errored == 0 else Outcome.completed_with_errors
    return RunStatus.completed, outcome, None


async def build_summary(
    ctx: RunContext,
    documents_by_id: dict[UUID, Document],
    targets: list[ChunkingComparisonTarget],
    state: dict[str, Any],
    rows: list[tuple[int, UUID, str, dict[str, Any] | None]],
) -> tuple[dict[str, Any], int, int]:
    """The stored summary plus the primary target's success and failure counts."""
    target_summaries: list[dict[str, Any]] = []
    scores: dict[str, dict[str, float | None]] = {}
    primary = (0, 0)
    stored = state.get("targets") or {}
    for index in range(max(1, len(targets))):
        target = targets[index]
        mine = [row for row in rows if row[0] == index]
        metrics = [
            m
            for _t, _q, status, details in mine
            if status == ItemStatus.scored.value and (m := _metrics_of(details)) is not None
        ]
        errored = sum(1 for row in mine if row[2] == ItemStatus.errored.value)
        saved = stored.get(str(index)) or {}
        stats = (
            ChunkingCorpusStats(**saved["corpus_stats"])
            if saved.get("corpus_stats")
            else _EMPTY_STATS
        )
        summary = _build_target_summary(
            target=target,
            index_version=str(saved.get("index_version", "")),
            corpus_stats=stats,
            metrics=metrics,
            total_questions=len(ctx.questions),
            success_count=len(metrics),
            failure_count=errored,
        )
        target_summaries.append(summary)
        scores[target.label] = {
            str(question_id): _derive_target_score(m.as_dict())
            for _t, question_id, _s, details in mine
            if (m := _metrics_of(details)) is not None
        }
        if index == 0:
            primary = (len(metrics), errored)
    return (
        assemble_metrics_summary(
            ctx,
            documents_by_id=documents_by_id,
            target_summaries=target_summaries,
            per_target_question_scores=scores,
            cleanup_results=list(state.get("cleanups") or []),
        ),
        primary[0],
        primary[1],
    )


async def finalize_run(
    ctx: RunContext,
    documents_by_id: dict[UUID, Document],
    targets: list[ChunkingComparisonTarget],
) -> dict[str, Any] | None:
    """None while items are open; else the result of the delivery that finalized the run
    (``finalized`` False when another delivery got there first)."""
    f = facade()
    org, run_id = ctx.owner_organization_id, ctx.parsed_run_id
    async with f.SessionLocal() as session:
        counts = await _items.status_counts(session, organization_id=org, run_id=run_id)
        if any(counts.get(status, 0) for status in _OPEN_ITEMS):
            return None
    # The evaluation index lived for the whole run; it goes now (cancel and failure included).
    await cleanup_run_indexes(org, run_id, user_id=ctx.user_id, request_id=ctx.request_id)
    async with f.SessionLocal() as session:
        run = await _control.get(session, organization_id=org, run_id=run_id)
        rows = await _items.list_for_summary(session, organization_id=org, run_id=run_id)
    if run is None:
        return None
    state = engine_state_of(run)
    stop = state.get("stop_reason")
    if stop is None and run.status == RunStatus.cancelling.value:
        stop = StopReason.cancel.value
    scored = counts.get(ItemStatus.scored.value, 0)
    errored = counts.get(ItemStatus.errored.value, 0)
    status, outcome, error_code = decide_final(stop=stop, scored=scored, errored=errored)
    summary, success, failure = await build_summary(ctx, documents_by_id, targets, state, rows)
    summary["run"] = {
        "engine": "v2",
        "outcome": outcome.value,
        "stop_reason": stop,
        "items": {"scored": scored, "errored": errored, "skipped": counts.get("skipped", 0)},
        "pinned": state.get("pinned"),
        "estimate": state.get("estimate"),
    }
    async with f.SessionLocal() as session:
        await _control.merge_config(
            session,
            organization_id=org,
            run_id=run_id,
            patch={
                "metrics_summary": summary,
                "metric_options_effective": ctx.run_config.metric_options.as_dict(),
            },
        )
        await session.commit()
    async with f.SessionLocal() as session:
        won = await _control.transition(
            session,
            organization_id=org,
            run_id=run_id,
            from_statuses=[RunStatus.running.value, RunStatus.cancelling.value],
            to_status=status,
            outcome=outcome.value,
            error_code=error_code,
            mark_completed=True,
        )
        await session.commit()
    result: dict[str, Any] = {
        "evaluation_run_id": ctx.evaluation_run_id,
        "status": status.value,
        "outcome": outcome.value,
        "finalized": won,
        "question_total_count": len(ctx.questions),
        "question_success_count": success,
        "question_failure_count": failure,
        "metrics_summary": summary,
    }
    if won:
        log_evaluation_event(
            event="evaluation.run.metrics_computed",
            organization_id=ctx.log_organization_id,
            user_id=ctx.user_id,
            job_id=ctx.evaluation_run_id,
            request_id=ctx.request_id,
            metrics_summary=summary,
        )
    return result
