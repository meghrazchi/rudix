"""Rollout gates of the docproc stage engines (1.5.0, R15-08).

Pure decisions over counters read from Prometheus (``scripts/docproc_rollout_gate.py`` does
the reading). A stage moves ``python`` -> ``shadow`` -> ``rust`` in :data:`ROLLOUT_ORDER`, one
at a time, and each step needs its gates to pass over a soak window:

* ``order``: every earlier stage already runs on ``rust`` (the stage itself may be in
  ``shadow`` or already on ``rust``);
* ``samples``: enough runs were observed to judge;
* ``parity`` (shadow): mismatching comparisons stay under the stage's threshold;
* ``fallback``: runs that fell back (or whose shadow call failed) stay under the threshold;
  a permanent error (an encrypted PDF) is a real document failure, not a fallback;
* ``failures``: the failed share of ingestion stage runs did not rise against the previous
  window of the same length.

The defaults are starting points that the owner reviews, not measured acceptance values:
the parity documents record how close each stage was on the synthetic corpus only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from app.workers.ingestion.engines import EngineStage

# Smallest stage first in cost order: OCR, then PDF, then chunking, then cleaning (plan R15-08).
ROLLOUT_ORDER: tuple[EngineStage, ...] = (
    EngineStage.ocr,
    EngineStage.pdf,
    EngineStage.chunk,
    EngineStage.clean,
)

# Shadow comparisons that were a clean match or a real difference. Every other outcome is the
# fallback reason of a docproc call that failed (timeout, unavailable, unsupported, ...).
_COMPARED = ("match", "mismatch")


class Target(StrEnum):
    """Which soak the window comes from: the stage in ``shadow`` or on ``rust``."""

    shadow = "shadow"
    rust = "rust"


@dataclass(frozen=True)
class StageWindow:
    """Counter increases of one stage over the soak window."""

    shadow_match: float = 0
    shadow_mismatch: float = 0
    shadow_failed: float = 0
    rust_served: float = 0
    fallbacks: float = 0
    permanent: float = 0

    @classmethod
    def from_outcomes(
        cls,
        *,
        shadow: Mapping[str, float],
        rust_served: float,
        fallbacks: float,
        permanent: float,
    ) -> StageWindow:
        return cls(
            shadow_match=shadow.get("match", 0),
            shadow_mismatch=shadow.get("mismatch", 0),
            shadow_failed=sum(v for k, v in shadow.items() if k not in _COMPARED),
            rust_served=rust_served,
            fallbacks=fallbacks,
            permanent=permanent,
        )

    @property
    def shadow_runs(self) -> float:
        return self.shadow_match + self.shadow_mismatch + self.shadow_failed

    @property
    def rust_runs(self) -> float:
        return self.rust_served + self.fallbacks + self.permanent


@dataclass(frozen=True)
class IngestWindow:
    """Stage runs of the whole ingestion pipeline over one window."""

    completed: float = 0
    failed: float = 0

    @property
    def runs(self) -> float:
        return self.completed + self.failed

    @property
    def failure_rate(self) -> float:
        return self.failed / self.runs if self.runs else 0.0


@dataclass(frozen=True)
class GateThresholds:
    min_samples: int = 200
    # None: the stage's default in DEFAULT_MISMATCH_RATES.
    max_mismatch_rate: float | None = None
    max_fallback_rate: float = 0.05
    max_failure_increase: float = 0.005


# Exact stages (chunks and hashes drive embedding reuse) allow no mismatch. OCR text differs
# slightly from Tesseract-on-MuPDF pixels (normalized CER 0.002 on the corpus, 18 of 19 pages
# identical), so a per-document hash can differ; the starting threshold is looser.
DEFAULT_MISMATCH_RATES: dict[EngineStage, float] = {
    EngineStage.ocr: 0.10,
    EngineStage.pdf: 0.0,
    EngineStage.chunk: 0.0,
    EngineStage.clean: 0.0,
}


def mismatch_limit(stage: EngineStage, thresholds: GateThresholds) -> float:
    if thresholds.max_mismatch_rate is None:
        return DEFAULT_MISMATCH_RATES[stage]
    return thresholds.max_mismatch_rate


@dataclass(frozen=True)
class GateResult:
    name: str
    passed: bool
    detail: str


def _rate(part: float, whole: float) -> float:
    return part / whole if whole else 0.0


def check_order(stage: EngineStage, engines: Mapping[EngineStage, str]) -> GateResult:
    """Moving ``stage`` to ``rust`` needs every earlier stage on ``rust``."""
    earlier = ROLLOUT_ORDER[: ROLLOUT_ORDER.index(stage)]
    behind = [s.value for s in earlier if engines.get(s) != "rust"]
    if behind:
        return GateResult("order", False, f"earlier stages not on rust: {', '.join(behind)}")
    return GateResult("order", True, "every earlier stage runs on rust")


def check_samples(runs: float, thresholds: GateThresholds) -> GateResult:
    ok = runs >= thresholds.min_samples
    return GateResult("samples", ok, f"{runs:g} runs, at least {thresholds.min_samples} needed")


def check_parity(stage: EngineStage, window: StageWindow, thresholds: GateThresholds) -> GateResult:
    compared = window.shadow_match + window.shadow_mismatch
    limit = mismatch_limit(stage, thresholds)
    rate = _rate(window.shadow_mismatch, compared)
    detail = f"{window.shadow_mismatch:g} of {compared:g} compared differ ({rate:.4f})"
    return GateResult("parity", compared > 0 and rate <= limit, f"{detail}, at most {limit}")


def check_fallback(target: Target, window: StageWindow, thresholds: GateThresholds) -> GateResult:
    if target is Target.shadow:
        failed, runs = window.shadow_failed, window.shadow_runs
    else:
        failed, runs = window.fallbacks, window.rust_runs
    rate = _rate(failed, runs)
    limit = thresholds.max_fallback_rate
    detail = f"{failed:g} of {runs:g} runs did not use docproc ({rate:.4f})"
    return GateResult("fallback", rate <= limit, f"{detail}, at most {limit}")


def check_failures(
    current: IngestWindow, previous: IngestWindow, thresholds: GateThresholds
) -> GateResult:
    increase = current.failure_rate - previous.failure_rate
    ok = increase <= thresholds.max_failure_increase
    detail = (
        f"failed stage runs {current.failure_rate:.4f} now, {previous.failure_rate:.4f} before "
        f"(rise {increase:.4f}, at most {thresholds.max_failure_increase})"
    )
    return GateResult("failures", ok, detail)


def evaluate(
    stage: EngineStage,
    target: Target,
    *,
    engines: Mapping[EngineStage, str],
    window: StageWindow,
    current: IngestWindow,
    previous: IngestWindow,
    thresholds: GateThresholds | None = None,
) -> list[GateResult]:
    """Every gate for moving ``stage`` to ``target``; the step may proceed when all pass."""
    limits = thresholds or GateThresholds()
    runs = window.shadow_runs if target is Target.shadow else window.rust_runs
    results = [check_order(stage, engines), check_samples(runs, limits)]
    if target is Target.shadow:
        results.append(check_parity(stage, window, limits))
    results.append(check_fallback(target, window, limits))
    results.append(check_failures(current, previous, limits))
    return results


def passed(results: list[GateResult]) -> bool:
    return all(result.passed for result in results)
