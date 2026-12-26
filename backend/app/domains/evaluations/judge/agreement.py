"""Agreement of judge scores with human labels (R18-06, D19). Pure functions."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.domains.evaluations.judge import PASS_THRESHOLD


def agreement_of(pairs: Sequence[tuple[float, float]]) -> dict[str, Any]:
    """``pairs`` of (human, judge) scores: mean absolute error, the share with the same
    pass or fail verdict, and Cohen's kappa of those verdicts (None when undefined)."""
    n = len(pairs)
    if n == 0:
        return {"n": 0, "mean_absolute_error": None, "agreement_rate": None, "cohen_kappa": None}
    human = [h >= PASS_THRESHOLD for h, _ in pairs]
    judge = [j >= PASS_THRESHOLD for _, j in pairs]
    observed = sum(1 for h, j in zip(human, judge, strict=True) if h == j) / n
    human_pass, judge_pass = sum(human) / n, sum(judge) / n
    expected = human_pass * judge_pass + (1 - human_pass) * (1 - judge_pass)
    kappa = (observed - expected) / (1 - expected) if expected < 1 else None
    return {
        "n": n,
        "mean_absolute_error": round(sum(abs(h - j) for h, j in pairs) / n, 4),
        "agreement_rate": round(observed, 4),
        "cohen_kappa": round(kappa, 4) if kappa is not None else None,
    }
