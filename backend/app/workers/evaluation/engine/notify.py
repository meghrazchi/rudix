"""Audit event and notification of a finalized v2 run (R18-02)."""

from __future__ import annotations

from typing import Any

from app.core.logging import log_evaluation_event
from app.models.enums import EvaluationRunStatus
from app.workers.evaluation import facade
from app.workers.notification_helper import emit_notification


def announce_final(
    result: dict[str, Any],
    *,
    evaluation_run_id: str,
    organization_id: str | None,
    user_id: str | None,
    request_id: str | None,
) -> None:
    status = str(result["status"])
    outcome = str(result["outcome"])
    counts = {
        "question_total_count": result["question_total_count"],
        "question_success_count": result["question_success_count"],
        "question_failure_count": result["question_failure_count"],
    }
    log_evaluation_event(
        event="evaluation.run.completed",
        job_id=evaluation_run_id,
        request_id=request_id,
        organization_id=organization_id,
        user_id=user_id,
        status_code=status,
        outcome=outcome,
        **counts,
    )
    facade()._record_worker_audit(
        action="evaluation.run.completed",
        resource_type="evaluation_run",
        resource_id=evaluation_run_id,
        organization_id=organization_id,
        user_id=user_id,
        request_id=request_id,
        metadata={"status": status, "outcome": outcome, **counts},
    )
    completed = status == EvaluationRunStatus.completed.value
    cancelled = status == EvaluationRunStatus.cancelled.value
    if completed:
        message = (
            f"{counts['question_success_count']}/{counts['question_total_count']} "
            "question(s) passed."
        )
    elif cancelled:
        message = "The evaluation run was cancelled."
    else:
        message = "The evaluation run stopped before it could finish."
    emit_notification(
        organization_id=organization_id,
        user_id=user_id,
        event_type="evaluation_complete" if completed else "evaluation_failed",
        severity="info" if completed or cancelled else "error",
        title=(
            "Evaluation run completed"
            if completed
            else "Evaluation run cancelled"
            if cancelled
            else "Evaluation run failed"
        ),
        message=message,
        href=f"/evaluations/runs/{evaluation_run_id}",
        source_id=evaluation_run_id,
    )
