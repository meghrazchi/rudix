"""Rerank token usage of one agent tool call (1.2.0, R12-01).

The agent retrieval tools rerank candidates with the LLM listwise reranker; its calls were
not part of the tool's reported usage. ``RerankUsage`` sums the diagnostics of the rerank
calls so the agent run's usage event counts them. Counts and cost only, never text.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from app.domains.chat.services.rerank_service import RerankDiagnostics


@dataclass(frozen=True)
class RerankUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def as_debug(self) -> dict[str, int | float]:
        return {
            "rerank_prompt_tokens": self.prompt_tokens,
            "rerank_completion_tokens": self.completion_tokens,
            "rerank_cost_usd": self.cost_usd,
        }


def rerank_usage(diagnostics: Iterable[RerankDiagnostics]) -> RerankUsage:
    items = list(diagnostics)
    return RerankUsage(
        prompt_tokens=sum(item.prompt_tokens for item in items),
        completion_tokens=sum(item.completion_tokens for item in items),
        cost_usd=float(sum(item.approximate_cost_usd for item in items)),
    )
