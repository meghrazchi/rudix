"""Token-ledger bookkeeping for the auxiliary provider calls of a chat run (R05-07).

Stage labels: ``rewrite``, ``retrieve`` (query embeddings, one entry per retrieval query,
sub-queries included), ``rerank`` (one entry per batch), ``conflict``, ``generate`` (answer,
guidance, and every tree-search candidate), ``verifier``, and ``refiner``. Entries carry
counts, provider keys, and model names only, never prompt or document text.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.ledger import LedgerEntry, TokenLedger
from app.core.llm_call_context import combined_credential_source
from app.domains.chat.services.aux_llm import AuxCallUsage
from app.domains.chat.services.llm_service import LLMAnswerResult
from app.domains.chat.services.rerank_service import RerankDiagnostics


def record_aux_usage(ctx: ChatContext, stage: str, usage: AuxCallUsage | None) -> None:
    """Record one auxiliary call; ``None`` means no provider call completed."""
    if usage is None:
        return
    ctx.ledger.record(
        stage,
        usage.provider_key,
        usage.model_name,
        usage.prompt_tokens,
        usage.completion_tokens,
        cached_tokens=usage.cached_tokens,
        cache_write_tokens=usage.cache_write_tokens,
        cost_usd=usage.cost_usd,
    )


def record_rerank_usage(ctx: ChatContext, diagnostics: RerankDiagnostics | None) -> None:
    if diagnostics is None:
        return
    for usage in diagnostics.batch_usages:
        record_aux_usage(ctx, "rerank", usage)


def record_llm_results(
    ctx: ChatContext,
    results: Iterable[LLMAnswerResult],
    *,
    stage: str = "generate",
) -> None:
    for result in results:
        ctx.ledger.record(
            stage,
            result.provider_key,
            result.model_name,
            result.prompt_tokens,
            result.completion_tokens,
            cached_tokens=result.cached_prompt_tokens,
            cache_write_tokens=result.cache_write_tokens,
            cost_usd=result.approximate_cost_usd,
        )
        for usage in result.repair_usage:
            record_aux_usage(ctx, "answer_repair", usage)


def ledger_metadata(ledger: TokenLedger) -> list[dict[str, Any]]:
    """The per-call breakdown stored in ``usage_events.metadata_json.token_ledger``."""
    return [_entry_metadata(entry) for entry in ledger.entries]


def stage_costs(ledger: TokenLedger) -> dict[str, dict[str, Any]]:
    """Per-stage totals for ``usage_events.metadata_json.stage_costs`` (R09-09): tokens,
    cached prompt tokens (and, R12-04, prompt tokens written to the cache), the cost in USD
    (``None`` when no entry of the stage carries one), ``estimated``, and (R12-01) the call
    count with the provider, model, and credential source (``mixed`` when the stage's calls
    differ)."""
    by_stage: dict[str, list[LedgerEntry]] = {}
    for entry in ledger.entries:
        by_stage.setdefault(entry.stage, []).append(entry)
    return {
        stage: {
            "prompt_tokens": totals.prompt_tokens,
            "completion_tokens": totals.completion_tokens,
            "cached_tokens": totals.cached_tokens,
            "cache_write_tokens": totals.cache_write_tokens,
            "cost_usd": float(totals.cost_usd) if totals.cost_usd is not None else None,
            "estimated": totals.estimated,
            "calls": sum(entry.call_count for entry in by_stage[stage]),
            "provider": _shared(entry.provider_key for entry in by_stage[stage]),
            "model": _shared(entry.model for entry in by_stage[stage]),
            "credential_source": combined_credential_source(
                entry.credential_source
                for entry in by_stage[stage]
                if entry.credential_source is not None
            ),
        }
        for stage, totals in ledger.by_stage().items()
    }


def _shared(values: Iterable[str | None]) -> str | None:
    """The one value of a stage's calls, ``mixed`` when they differ, ``None`` when unset."""
    distinct = {value for value in values if value is not None}
    if not distinct:
        return None
    return next(iter(distinct)) if len(distinct) == 1 else "mixed"


def _entry_metadata(entry: LedgerEntry) -> dict[str, Any]:
    return {
        "stage": entry.stage,
        "provider": entry.provider_key,
        "model": entry.model,
        "prompt_tokens": entry.prompt_tokens,
        "completion_tokens": entry.completion_tokens,
        "cached_tokens": entry.cached_tokens,
        "cache_write_tokens": entry.cache_write_tokens,
        "credential_source": entry.credential_source,
        "cost_usd": float(entry.cost_usd) if entry.cost_usd is not None else None,
        "estimated": entry.estimated,
    }
