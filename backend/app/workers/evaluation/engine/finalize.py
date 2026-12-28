"""Finalize step: aggregate, set status and outcome, notify (R18-02).

Runs when no item is pending or running. The summary is computed from the stored items and
results (so any delivery can do it) and written before the status moves; the status move is
one conditional update from ``running`` or ``cancelling``, and only the delivery that wins it
emits the audit event and the notification, so finalize has effect once.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.application.evaluations.progress import publish_run
from app.core.config import settings
from app.core.logging import log_evaluation_event
from app.core.metrics_evaluation import record_run_final
from app.domains.evaluations.metrics.report import strip_report
from app.domains.evaluations.repositories.run_control import (
    RunControlRepository,
    engine_state_of,
)
from app.domains.evaluations.repositories.run_items import RunItemRepository
from app.domains.evaluations.services.evaluation_metrics_service import (
    EvaluationQuestionMetrics,
)
from app.domains.evaluations.services.run_comparison import reference_comparison
from app.models.document import Document
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.enums import EvaluationRunOutcome as Outcome
from app.models.enums import EvaluationRunStatus as RunStatus
from app.workers.evaluation import facade
from app.workers.evaluation.comparison import _build_target_summary, _derive_target_score
from app.workers.evaluation.config import ChunkingComparisonTarget
from app.workers.evaluation.corpus import ChunkingCorpusStats
from app.workers.evaluation.engine.agent_summary import Row, agent_summary_parts
from app.workers.evaluation.engine.errors import (
    ERROR_ITEM_FAILED,
    ERROR_ITEMS_SKIPPED,
    ERROR_RATE,
    ERROR_REFERENCES_MISSING,
)
from app.workers.evaluation.engine.finalize_metrics import metrics_of
from app.workers.evaluation.engine.indexes import cleanup_run_indexes
from app.workers.evaluation.engine.judge_summary import judge_summary
from app.workers.evaluation.engine.metric_report import target_report_async
from app.workers.evaluation.engine.stops import StopReason
from app.workers.evaluation.engine.targets import is_agent_run
from app.workers.evaluation.engine.trials import trials_summary
from app.workers.evaluation.summary import assemble_metrics_summary
from app.workers.evaluation.target import RunContext

_control = RunControlRepository()
_items = RunItemRepository()
_EMPTY_STATS = ChunkingCorpusStats(0, None, None, None, None, {}, {}, {})
_OPEN_ITEMS = (ItemStatus.pending.value, ItemStatus.running.value)


def decide_final(
    *, stop: str | None, scored: int, errored: int, reference_missing: int = 0, unmeasured: int = 0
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
        # Every question lost its expected reference: nothing was measured.
        code = ERROR_REFERENCES_MISSING if reference_missing and not errored else ERROR_ITEM_FAILED
        return RunStatus.failed, Outcome.failed, code
    if unmeasured:
        # Skipped by an earlier stop and never run since: the run covers part of the dataset.
        return RunStatus.failed, Outcome.failed, ERROR_ITEMS_SKIPPED
    outcome = Outcome.passed if errored == 0 else Outcome.completed_with_errors
    return RunStatus.completed, outcome, None


def _question_scores(rows: list[Row]) -> dict[str, float | None]:
    """The score of each question: the mean over its trials."""
    grouped: dict[str, list[float | None]] = {}
    for _target, question_id, _status, details in rows:
        if (m := metrics_of(details)) is not None:
            grouped.setdefault(str(question_id), []).append(_derive_target_score(m.as_dict()))
    out: dict[str, float | None] = {}
    for question, values in grouped.items():
        present = [value for value in values if value is not None]
        out[question] = round(sum(present) / len(present), 4) if present else None
    return out


def _agent_target_summary(
    ctx: RunContext,
    rows: list[Row],
    metrics: list[EvaluationQuestionMetrics],
    errored: int,
    *,
    label: str,
) -> tuple[dict[str, Any], dict[str, float | None]]:
    """The agent-task run summary: the standard metrics plus the ``agent_*`` keys, as the
    single task engine stores it (no corpus fields)."""
    summary = facade()._evaluation_metrics_service.summarize_run(
        metrics=metrics,
        total_questions=len(ctx.questions) * ctx.run_config.trials,
        success_count=len(metrics),
        failure_count=errored,
    )
    summary["label"] = label
    agent_keys, question_scores = agent_summary_parts(rows, errored=errored)
    summary.update(agent_keys)
    return summary, question_scores


async def build_summary(
    ctx: RunContext,
    documents_by_id: dict[UUID, Document],
    targets: list[ChunkingComparisonTarget],
    state: dict[str, Any],
    rows: list[Row],
) -> tuple[dict[str, Any], int, int]:
    """The stored summary plus the primary target's success and failure counts."""
    target_summaries: list[dict[str, Any]] = []
    scores: dict[str, dict[str, float | None]] = {}
    primary = (0, 0)
    stored = state.get("targets") or {}
    total = len(ctx.questions) * ctx.run_config.trials
    for index in range(max(1, len(targets))):
        target = targets[index]
        mine = [row for row in rows if row[0] == index]
        metrics = [
            m
            for _t, _q, status, details in mine
            if status == ItemStatus.scored.value and (m := metrics_of(details)) is not None
        ]
        errored = sum(1 for row in mine if row[2] == ItemStatus.errored.value)
        saved = stored.get(str(index)) or {}
        stats = (
            ChunkingCorpusStats(**saved["corpus_stats"])
            if saved.get("corpus_stats")
            else _EMPTY_STATS
        )
        if is_agent_run(ctx):
            summary, question_scores = _agent_target_summary(
                ctx, mine, metrics, errored, label=target.label
            )
        else:
            summary = _build_target_summary(
                target=target,
                index_version=str(saved.get("index_version", "")),
                corpus_stats=stats,
                metrics=metrics,
                total_questions=total,
                success_count=len(metrics),
                failure_count=errored,
            )
            question_scores = _question_scores(mine)
            report = await target_report_async(
                ctx.questions,
                ctx.reference_missing_ids,
                documents_by_id,
                mine,
                trials=ctx.run_config.trials,
            )
            if report is not None:
                summary["metric_report"] = report
        target_summaries.append(summary)
        scores[target.label] = question_scores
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
    reference_missing = sum(
        1
        for _target, question_id, item_status, _details in rows
        if item_status == ItemStatus.skipped.value and question_id in ctx.reference_missing_ids
    )
    status, outcome, error_code = decide_final(
        stop=stop,
        scored=scored,
        errored=errored,
        reference_missing=reference_missing,
        unmeasured=counts.get(ItemStatus.skipped.value, 0) - reference_missing,
    )
    summary, success, failure = await build_summary(ctx, documents_by_id, targets, state, rows)
    summary["run"] = {
        "engine": "v2",
        "outcome": outcome.value,
        "stop_reason": stop,
        "items": {
            "scored": scored,
            "errored": errored,
            "skipped": counts.get("skipped", 0),
            "reference_missing": reference_missing,
        },
        "pinned": state.get("pinned"),
        "estimate": state.get("estimate"),
        "trials": trials_summary(ctx.run_config.trials, rows),
    }
    if (judge := await judge_summary(ctx, rows)) is not None:
        summary["judge"] = judge
    compared = None
    # A cancelled, over budget or failed run is partial: it stores and logs no regression.
    if status == RunStatus.completed:
        async with f.SessionLocal() as session:
            # R18-07: against the dataset's pinned reference run, when there is one.
            compared = await reference_comparison(session, organization_id=org, run_id=run_id)
    if compared is not None:
        summary["reference_comparison"] = compared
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
        "metrics_summary": strip_report(summary),
    }
    if won:
        record_run_final(outcome.value)
        await publish_run(
            org,
            run_id,
            status=status.value,
            items_done=scored + errored,
            items_total=sum(counts.values()),
        )
        log_evaluation_event(
            event="evaluation.run.metrics_computed",
            organization_id=ctx.log_organization_id,
            user_id=ctx.user_id,
            job_id=ctx.evaluation_run_id,
            request_id=ctx.request_id,
            metrics_summary=strip_report(summary),
        )
    return result
