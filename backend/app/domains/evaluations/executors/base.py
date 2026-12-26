"""Shared behaviour of the executors: the evaluation settings scope and typed results."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from time import perf_counter
from typing import TYPE_CHECKING, Any

from app.core.generation_determinism import deterministic_generation
from app.core.result_cache_bypass import bypass_result_caches
from app.domains.evaluations.executors.errors import classify_error
from app.domains.evaluations.executors.types import (
    ExecutionResult,
    ExecutionSettings,
    ExecutionTarget,
    ExecutorError,
    QuestionLike,
    TokenLedger,
)

if TYPE_CHECKING:
    from app.workers.evaluation.question import EvaluationQuestionComputation
    from app.workers.evaluation.target import RunContext


@contextmanager
def execution_scope(settings: ExecutionSettings) -> Iterator[None]:
    """Result caches bypassed, temperature pinned, seed set, for the calls made inside."""
    with (
        bypass_result_caches(settings.bypass_caches),
        deterministic_generation(temperature=settings.temperature, seed=settings.seed),
    ):
        yield


def ledger_of(computation: EvaluationQuestionComputation) -> TokenLedger:
    metrics = computation.metrics
    return TokenLedger(
        input_tokens=int(metrics.token_input_count or 0),
        output_tokens=int(metrics.token_output_count or 0),
        cached_tokens=int(getattr(metrics, "token_cached_count", 0) or 0),
        cost_usd=Decimal(str(metrics.cost_usd or 0)),
        llm_calls=int(getattr(metrics, "llm_call_count", 0) or 0),
    )


def result_of(
    executor: str, trial: int, computation: EvaluationQuestionComputation
) -> ExecutionResult:
    details: dict[str, Any] = computation.details
    timings = details.get("latencies_ms")
    return ExecutionResult(
        executor=executor,
        trial=trial,
        answer=computation.generated_answer,
        citations=list(details.get("citations") or []),
        retrieved_chunks=list(details.get("retrieved_chunks") or []),
        selected_chunks=list(details.get("selected_chunks") or []),
        tokens=ledger_of(computation),
        timings_ms=dict(timings)
        if isinstance(timings, dict)
        else {"total": computation.latency_ms},
        computation=computation,
    )


class ExecutorBase:
    """``execute`` = ``compute`` inside the evaluation settings, errors typed and safe."""

    name: str = ""

    async def compute(
        self, ctx: RunContext, question: QuestionLike, target: ExecutionTarget
    ) -> EvaluationQuestionComputation:
        raise NotImplementedError

    def classify(self, exc: Exception) -> ExecutorError:
        """The safe error of an exception raised by ``compute`` (executors refine this)."""
        return classify_error(exc)

    async def execute(
        self,
        ctx: RunContext,
        question: QuestionLike,
        target: ExecutionTarget,
        settings: ExecutionSettings,
    ) -> ExecutionResult:
        started = perf_counter()
        try:
            with execution_scope(settings):
                computation = await self.compute(ctx, question, target)
        except Exception as exc:
            return ExecutionResult(
                executor=self.name,
                trial=settings.trial,
                timings_ms={"total": int((perf_counter() - started) * 1000)},
                error=self.classify(exc),
            )
        details = computation.details
        details["executor"] = self.name
        details["execution"] = {
            "trial": settings.trial,
            "temperature": settings.temperature,
            "seed": settings.seed,
            "caches_bypassed": settings.bypass_caches,
        }
        return result_of(self.name, settings.trial, computation)
