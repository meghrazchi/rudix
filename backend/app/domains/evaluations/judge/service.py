"""Judge one item: cached verdicts, bounded concurrency, validated output (R18-06).

Invalid output is retried once, then recorded as ``judge_error`` for that metric only. A
transient provider error is retried with backoff up to ``EVALUATION_ITEM_MAX_ATTEMPTS``. A
judge failure never fails the item. The cache key includes the organization.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.domains.chat.services.prompt_cache import untrusted_completion_request
from app.domains.chat.services.untrusted_context import new_context_boundary
from app.domains.evaluations.executors.errors import classify_error
from app.domains.evaluations.fingerprint import hash_json
from app.domains.evaluations.judge import METRIC_CORRECTNESS
from app.domains.evaluations.judge.config import JudgeConfig
from app.domains.evaluations.judge.rubrics import (
    RUBRICS,
    InvalidJudgeOutput,
    JudgeInput,
    applies,
    build_prompt,
    parse_output,
    score_of,
    system_message,
)

ERROR_INVALID_OUTPUT = "judge_invalid_output"
ERROR_PREFIX = "judge_"
_INVALID_ATTEMPTS = 2

CacheLookup = Callable[[Sequence[str]], Awaitable[dict[str, dict[str, Any]]]]


@dataclass(frozen=True)
class MetricVerdict:
    metric: str
    score: float | None
    rationale: str = ""
    claims: tuple[dict[str, Any], ...] = ()
    error_code: str | None = None
    cached: bool = False

    def payload(self) -> dict[str, Any]:
        """The part that is cached and stored with the result."""
        return {"score": self.score, "rationale": self.rationale, "claims": list(self.claims)}


@dataclass(frozen=True)
class CacheWrite:
    digest: str
    metric: str
    rubric_version: str
    judge_model: str
    verdict: dict[str, Any]


@dataclass
class Judgement:
    verdicts: dict[str, MetricVerdict] = field(default_factory=dict)
    cache_writes: list[CacheWrite] = field(default_factory=list)


def cache_digest(organization_id: UUID, config: JudgeConfig, metric: str, data: JudgeInput) -> str:
    rubric = RUBRICS[metric]
    limits = config.limits
    return hash_json(
        {
            "organization_id": str(organization_id),
            "rubric": rubric.version,
            "prompt_version": config.prompt_version,
            "provider": config.provider,
            "model": config.model,
            "max_output_tokens": config.max_output_tokens,
            "question": data.question,
            "answer": data.answer[: limits.max_answer_chars],
            "expected_answer": data.expected_answer,
            "required_facts": list(data.required_facts),
            "context": [
                text[: limits.max_chunk_chars] for text in data.contexts[: limits.max_chunks]
            ]
            if rubric.uses_context
            else [],
        }
    )


def _expected_claims(metric: str, data: JudgeInput) -> int:
    """Correctness judges every required fact, so a reply that lists fewer is not complete."""
    return len(data.required_facts) if metric == METRIC_CORRECTNESS else 0


async def _call(provider: Any, config: JudgeConfig, metric: str, data: JudgeInput) -> MetricVerdict:
    rubric = RUBRICS[metric]
    invalid = 0
    attempt = 0
    while True:
        attempt += 1
        boundary = new_context_boundary()
        request = untrusted_completion_request(
            prompt=build_prompt(rubric, data, boundary=boundary, limits=config.limits),
            system_message=system_message(),
            boundary=boundary,
            model=config.model,
            max_tokens=config.max_output_tokens,
        )
        try:
            with llm_task("evaluation_judge"):
                response = await provider.complete(request)
        except Exception as exc:
            error = classify_error(exc)
            if error.transient and attempt < settings.evaluation_item_max_attempts:
                await asyncio.sleep(
                    min(
                        settings.evaluation_item_retry_max_seconds,
                        error.retry_after_seconds
                        or settings.evaluation_item_retry_base_seconds * 2 ** (attempt - 1),
                    )
                )
                continue
            return MetricVerdict(metric, None, error_code=f"{ERROR_PREFIX}{error.code}"[:64])
        try:
            output = parse_output(response.content)
        except InvalidJudgeOutput:
            invalid += 1
            if invalid < _INVALID_ATTEMPTS:
                continue
            return MetricVerdict(metric, None, error_code=ERROR_INVALID_OUTPUT)
        return MetricVerdict(
            metric,
            score_of(rubric, output, expected_claims=_expected_claims(metric, data)),
            rationale=output.rationale,
            claims=tuple(claim.model_dump() for claim in output.claims),
        )


async def judge_item(
    config: JudgeConfig,
    data: JudgeInput,
    metrics: Sequence[str],
    *,
    organization_id: UUID,
    provider_factory: Any,
    semaphore: asyncio.Semaphore,
    cache_lookup: CacheLookup | None = None,
) -> Judgement:
    """One call per applicable metric that is not cached, at most ``semaphore`` at a time."""
    wanted = [metric for metric in metrics if applies(metric, data)]
    out = Judgement()
    if not wanted:
        return out
    if config.blocked_code is not None:
        for metric in wanted:
            out.verdicts[metric] = MetricVerdict(metric, None, error_code=config.blocked_code)
        return out
    digests = {m: cache_digest(organization_id, config, m, data) for m in wanted}
    cached = await cache_lookup(list(digests.values())) if cache_lookup is not None else {}
    pending: list[str] = []
    for metric in wanted:
        hit = cached.get(digests[metric])
        if hit is None:
            pending.append(metric)
            continue
        out.verdicts[metric] = MetricVerdict(
            metric,
            hit.get("score"),
            rationale=str(hit.get("rationale") or ""),
            claims=tuple(hit.get("claims") or ()),
            cached=True,
        )
    if not pending:
        return out
    try:
        provider = provider_factory.get_chat_provider(config.provider)
    except Exception as exc:
        code = f"{ERROR_PREFIX}{classify_error(exc).code}"[:64]
        for metric in pending:
            out.verdicts[metric] = MetricVerdict(metric, None, error_code=code)
        return out

    async def one(metric: str) -> MetricVerdict:
        async with semaphore:
            return await _call(provider, config, metric, data)

    for verdict in await asyncio.gather(*(one(metric) for metric in pending)):
        out.verdicts[verdict.metric] = verdict
        if verdict.error_code is None and cache_lookup is not None:
            out.cache_writes.append(
                CacheWrite(
                    digest=digests[verdict.metric],
                    metric=verdict.metric,
                    rubric_version=RUBRICS[verdict.metric].version,
                    judge_model=config.model,
                    verdict=verdict.payload(),
                )
            )
    return out
