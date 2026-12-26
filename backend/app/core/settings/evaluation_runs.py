"""Evaluation run engine v2 (1.8.0, R18-02).

The flag ``evaluation_run_engine_v2`` (F159 precedence, default off) selects the new
orchestration: plan, batched work with atomic claims, finalize, resume, cancel, stuck-run
recovery. A run keeps the engine it started on (``config.run_engine``), so flipping the flag
never changes a run in flight. Every limit below is read at call time.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class EvaluationRunSettings(BaseModel):
    feature_enable_evaluation_run_engine_v2: bool = False
    # Attempts per item (first try included) for transient provider errors.
    evaluation_item_max_attempts: int = Field(default=3, ge=1, le=10)
    evaluation_item_retry_base_seconds: float = Field(default=2.0, ge=0.0, le=300.0)
    evaluation_item_retry_max_seconds: float = Field(default=60.0, ge=0.0, le=900.0)
    # Items of one run evaluated at the same time (1 = one after the other).
    evaluation_run_max_concurrent_items: int = Field(default=1, ge=1, le=32)
    # Runs of one organization in ``running`` or ``cancelling`` at the same time; a further
    # run waits (it is re-enqueued) until one finishes.
    evaluation_max_concurrent_runs_per_org: int = Field(default=2, ge=1, le=100)
    evaluation_run_defer_seconds: int = Field(default=30, ge=1, le=3600)
    # A run with more items is failed before any item is created.
    evaluation_max_items_per_run: int = Field(default=5000, ge=1, le=1_000_000)
    # A dataset with more questions cannot be published: its version snapshot holds them all.
    evaluation_max_snapshot_questions: int = Field(default=5000, ge=1, le=100_000)
    # None means no budget. Reaching either stops the run with outcome ``budget_exceeded``.
    evaluation_max_run_cost_usd: float | None = Field(default=None, gt=0)
    evaluation_max_run_tokens: int | None = Field(default=None, gt=0)
    # The run fails when errored / finished items exceed this rate (checked at the end, and
    # during the work once EVALUATION_ERROR_RATE_MIN_ITEMS items finished).
    evaluation_max_error_rate: float = Field(default=0.5, ge=0.0, le=1.0)
    evaluation_error_rate_min_items: int = Field(default=20, ge=1, le=100_000)
    # One task delivery claims items in batches and stops after this many seconds, then
    # re-enqueues itself. Must stay well below the ``evaluations.run`` soft time limit.
    evaluation_batch_size: int = Field(default=10, ge=1, le=500)
    evaluation_batch_time_budget_seconds: int = Field(default=600, ge=10, le=3600)
    # Stuck-run recovery (beat task ``evaluations.runs.recover``).
    evaluation_stuck_run_threshold_seconds: int = Field(default=900, ge=60, le=86_400)
    evaluation_stuck_run_check_interval_seconds: int = Field(default=120, ge=10, le=3600)
    evaluation_stuck_run_max_recoveries: int = Field(default=3, ge=0, le=20)
    # The run lease: one delivery works on a run at a time. It is renewed in the background
    # about every third of this time (also while a corpus is prepared or an item retries) and
    # expires when its worker dies, which lets recovery or a retry take the run over.
    evaluation_run_lease_seconds: int = Field(default=120, ge=10, le=3600)
    # A running run that showed no sign of life for this long no longer counts toward
    # EVALUATION_MAX_CONCURRENT_RUNS_PER_ORG (a run of the single task engine never
    # heartbeats; keep it above the evaluations.run hard time limit).
    evaluation_active_run_window_seconds: int = Field(default=3600, ge=60, le=86_400)
    # R18-09: at most one ``evaluation.run`` progress event per run and worker this often.
    evaluation_progress_event_interval_seconds: float = Field(default=2.0, ge=0.0, le=60.0)
    # R18-11: scheduled runs, off by default (F159 flag ``evaluation_schedules``), the beat
    # interval, the shortest allowed spacing of two ticks, schedules per organization, and
    # the schedules one poll handles.
    feature_enable_evaluation_schedules: bool = False
    evaluation_schedule_poll_interval_seconds: int = Field(default=60, ge=10, le=3600)
    evaluation_schedule_min_interval_minutes: int = Field(default=60, ge=5, le=10_080)
    evaluation_max_schedules_per_org: int = Field(default=20, ge=1, le=1000)
    evaluation_schedule_batch_size: int = Field(default=50, ge=1, le=500)
    # R18-03: base seed of evaluation items (sent where the provider supports one; trial n
    # uses base + n) and the most trials one item may be repeated.
    evaluation_seed: int = Field(default=20260101, ge=0, le=2_000_000_000)
    evaluation_max_trials: int = Field(default=10, ge=1, le=100)
    # R18-05: the cut-off of the retrieval metrics at k, the bootstrap confidence intervals
    # (resamples, level, fixed seed recorded in the summary), and the word overlap above which
    # an answer sentence counts as supported by the selected chunks (heuristic faithfulness).
    evaluation_metrics_k: int = Field(default=5, ge=1, le=100)
    evaluation_bootstrap_resamples: int = Field(default=1000, ge=100, le=5000)
    # Breakdown groups use fewer resamples; a scope with more than ``max_work`` (units times
    # resamples) gets no intervals (the reason is recorded in the report).
    evaluation_bootstrap_group_resamples: int = Field(default=200, ge=50, le=5000)
    evaluation_bootstrap_max_work: int = Field(default=10_000_000, ge=1000, le=1_000_000_000)
    evaluation_confidence_level: float = Field(default=0.95, ge=0.5, le=0.999)
    evaluation_bootstrap_seed: int = Field(default=1801, ge=0, le=2_000_000_000)
    evaluation_claim_support_threshold: float = Field(default=0.6, gt=0.0, le=1.0)

    # R18-06: the judge. Empty provider and model: the organization's ``evaluation_judge``
    # profile, else the run's evaluation profile. Calls at the same time per delivery, the
    # passages and characters shown to the judge, its reply budget, the age at which cached
    # verdicts are deleted, and the size limit of an organization's calibration set.
    evaluation_judge_provider: str = ""
    evaluation_judge_model: str = ""
    evaluation_judge_max_concurrency: int = Field(default=4, ge=1, le=32)
    evaluation_judge_max_chunks: int = Field(default=6, ge=1, le=50)
    evaluation_judge_max_chunk_chars: int = Field(default=1200, ge=100, le=20_000)
    evaluation_judge_max_answer_chars: int = Field(default=6000, ge=100, le=50_000)
    evaluation_judge_max_output_tokens: int = Field(default=1200, ge=100, le=16_000)
    evaluation_judge_cache_retention_days: int = Field(default=90, ge=1, le=3650)
    evaluation_calibration_max_examples: int = Field(default=200, ge=1, le=2000)
    # A judged metric counts as calibrated only with at least this many labelled examples.
    evaluation_judge_min_calibration_examples: int = Field(default=10, ge=1, le=2000)
    # R18-07: how far a metric must drop (with an interval excluding zero) to be a
    # regression, the permutations of the paired test, and what a quality gate accepts from
    # an engine v2 run when the gate sets no limit of its own.
    evaluation_regression_tolerance: float = Field(default=0.02, ge=0.0, le=1.0)
    # Fewer paired questions than this report insufficient_data, never a regression.
    evaluation_regression_min_pairs: int = Field(default=10, ge=2, le=100_000)
    evaluation_comparison_permutations: int = Field(default=5000, ge=200, le=20_000)
    evaluation_gate_max_error_rate: float = Field(default=0.2, ge=0.0, le=1.0)
    evaluation_gate_min_scored_items: int = Field(default=1, ge=1, le=100_000)


def validate_evaluation_lease(settings: Any) -> None:
    """The lease is renewed on the event loop, so a blocking call (bounded by the request
    timeout) must fit twice into it, or another delivery could take the run over meanwhile."""
    if settings.evaluation_run_lease_seconds <= 2 * settings.request_timeout_seconds:
        raise ValueError(
            "evaluation_run_lease_seconds must be greater than twice request_timeout_seconds"
        )
