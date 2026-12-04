"""Token ledger of one chat run (R05-01, contract 4.2.5).

S1 records the query embedding and the answer generation only, so ``totals()`` equals the
usage event written today. B1 records every auxiliary call and switches the usage event to
the totals; A1 uses it for cancelled runs.

0.9.0 (R09-09): ``forbidden_stages`` holds the ledger labels of stages the plan excludes
(set by the stage gate); recording one raises ``StageNotAllowedError``. The gate check comes
before every provider call, so this only trips on a bug, as defence in depth.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from app.core.llm_call_context import current_usage_ledger


class StageNotAllowedError(RuntimeError):
    """A provider call was recorded for a stage the organisation's plan excludes."""

    def __init__(self, stage: str) -> None:
        self.stage = stage
        super().__init__(f"stage not allowed by the plan: {stage}")


@dataclass(frozen=True)
class LedgerEntry:
    stage: str
    provider_key: str | None
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int = 0
    cost_usd: Decimal | None = None
    estimated: bool = False
    # R12-01: ``organization`` or ``platform`` key; ``None`` when no call was traced.
    credential_source: str | None = None
    # R12-01: traced provider calls since the previous entry (retries and failed calls
    # count); 0 for an entry without a call, such as an embedding cache hit.
    call_count: int = 1
    # R12-04: prompt tokens written to the provider cache (Anthropic; 0 elsewhere).
    cache_write_tokens: int = 0

    @property
    def provider_call(self) -> bool:
        return self.call_count > 0


@dataclass(frozen=True)
class LedgerTotals:
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    cost_usd: Decimal | None
    estimated: bool
    cache_write_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class TokenLedger:
    entries: list[LedgerEntry] = field(default_factory=list)
    forbidden_stages: frozenset[str] = frozenset()
    # Traced calls of the open usage ledger already matched to an entry.
    _matched_calls: int = field(default=0, repr=False)

    def record(
        self,
        stage: str,
        provider_key: str | None,
        model: str | None,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
        cost_usd: Decimal | None = None,
        estimated: bool = False,
        credential_source: str | None = None,
        cache_write_tokens: int = 0,
    ) -> LedgerEntry:
        if stage in self.forbidden_stages:
            raise StageNotAllowedError(stage)
        open_ledger = current_usage_ledger()
        call_count = 1
        if open_ledger is not None:
            # Traced calls (retries and failed attempts included) since the last entry.
            call_count = max(0, open_ledger.calls - self._matched_calls)
            self._matched_calls = open_ledger.calls
            if credential_source is None and call_count > 0:
                credential_source = open_ledger.last_source
        entry = LedgerEntry(
            stage=stage,
            provider_key=provider_key,
            model=model,
            prompt_tokens=max(0, int(prompt_tokens)),
            completion_tokens=max(0, int(completion_tokens)),
            cached_tokens=max(0, int(cached_tokens)),
            cost_usd=cost_usd,
            estimated=estimated,
            credential_source=credential_source,
            call_count=call_count,
            cache_write_tokens=max(0, int(cache_write_tokens)),
        )
        self.entries.append(entry)
        return entry

    def totals(self) -> LedgerTotals:
        """Sum of all entries; the cost is ``None`` when no entry carries one."""
        costs = [entry.cost_usd for entry in self.entries if entry.cost_usd is not None]
        return LedgerTotals(
            prompt_tokens=sum(entry.prompt_tokens for entry in self.entries),
            completion_tokens=sum(entry.completion_tokens for entry in self.entries),
            cached_tokens=sum(entry.cached_tokens for entry in self.entries),
            cost_usd=sum(costs, Decimal("0")) if costs else None,
            estimated=any(entry.estimated for entry in self.entries),
            cache_write_tokens=sum(entry.cache_write_tokens for entry in self.entries),
        )

    def by_stage(self) -> dict[str, LedgerTotals]:
        stages: dict[str, TokenLedger] = {}
        for entry in self.entries:
            stages.setdefault(entry.stage, TokenLedger()).entries.append(entry)
        return {stage: ledger.totals() for stage, ledger in stages.items()}
