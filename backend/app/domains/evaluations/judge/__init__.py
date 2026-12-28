"""The LLM judge of the evaluation run engine v2 (1.8.0, R18-06)."""

from __future__ import annotations

METRIC_FAITHFULNESS = "faithfulness"
METRIC_CORRECTNESS = "correctness"
METRIC_RELEVANCE = "relevance"
JUDGE_METRICS = (METRIC_FAITHFULNESS, METRIC_CORRECTNESS, METRIC_RELEVANCE)

METHOD_JUDGE = "judge"
METHOD_JUDGE_WITH_REVIEW = "judge_with_review"

# A judged score at or above this counts as a pass (calibration agreement, item diffs).
PASS_THRESHOLD = 0.5
