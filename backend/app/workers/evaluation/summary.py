"""Assemble the stored run summary (``config.metrics_summary``) from per-target summaries.

Shared by the single task path (``run.py``) and the run engine v2 finalize step, so both
store the same shape.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.domains.evaluations.executors.types import PIPELINE_AGENT
from app.domains.evaluations.schemas.agent_task import DATASET_TYPE_AGENT_TASK
from app.models.document import Document
from app.workers.evaluation import facade
from app.workers.evaluation.comparison import (
    _build_best_target_by_dimension,
    apply_regression_flags,
    build_comparison_payload,
    model_profile_summary,
)
from app.workers.evaluation.target import RunContext


def assemble_metrics_summary(
    ctx: RunContext,
    *,
    documents_by_id: dict[UUID, Document],
    target_summaries: list[dict[str, Any]],
    per_target_question_scores: dict[str, dict[str, float | None]],
    cleanup_results: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    run_config = ctx.run_config
    primary_summary = (
        dict(target_summaries[0])
        if target_summaries
        else facade()._evaluation_metrics_service.summarize_run(
            metrics=[], total_questions=len(ctx.questions), success_count=0, failure_count=0
        )
    )
    comparison_payload = build_comparison_payload(target_summaries)
    regression_count, regression_failed = apply_regression_flags(
        target_summaries, run_config.regression_thresholds
    )
    best_by_document_type, best_by_use_case = _build_best_target_by_dimension(
        documents_by_id=documents_by_id,
        questions=ctx.questions,
        per_target_question_scores=per_target_question_scores,
    )

    metrics_summary = dict(primary_summary)
    metrics_summary["comparison_targets"] = target_summaries
    metrics_summary["best_by_document_type"] = best_by_document_type
    metrics_summary["best_by_use_case"] = best_by_use_case
    metrics_summary["regressions_count"] = regression_count
    metrics_summary["regression_failed"] = regression_failed
    metrics_summary["eval_index_cleanup"] = (
        ctx.cleanup_results if cleanup_results is None else cleanup_results
    )
    if ctx.prompt_template_metadata is not None:
        metrics_summary["prompt_template"] = dict(ctx.prompt_template_metadata)
    if comparison_payload is not None:
        metrics_summary["comparison"] = comparison_payload
    # R12-11: which pipeline answered, with which caches and setting overrides.
    metrics_summary["evaluation_pipeline"] = {
        "pipeline": (
            PIPELINE_AGENT if ctx.dataset_type == DATASET_TYPE_AGENT_TASK else run_config.pipeline
        ),
        "dataset_type": ctx.dataset_type,
        "cache_mode": run_config.cache_mode,
        "setting_overrides": dict(run_config.setting_overrides),
    }
    if ctx.resolved_profile is not None:
        metrics_summary["model_profile"] = model_profile_summary(ctx.resolved_profile)
    return metrics_summary
