"""R05-07: the chat usage event and the token quota carry every provider call of a run.

All auxiliary stages are on and the stub provider returns known usage per prompt kind, so
the stored usage equals the sum of the stubbed calls, and ``QuotaType.tokens`` usage equals
the total.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

import pytest
from chat_aux_support import (
    AUX_RESPONDERS,
    EXPECTED_AUX_KINDS,
    ask_aux_questions,
    enable_all_aux_stages,
    install_chat_provider,
)
from chat_golden_providers import _KIND_TOKENS, RecordingChatProvider
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import chat_query_client  # noqa: F401  (pytest fixture re-export)

from app.application.chat.pipeline.ledger import TokenLedger
from app.application.chat.pipeline.stages._ledger import ledger_metadata, stage_costs
from app.core import metrics
from app.core.config import settings
from app.core.llm_call_context import current_usage_ledger, llm_usage_ledger
from app.models.quotas import OrgQuotaUsage
from app.models.usage import UsageEvent

EMBEDDING_TOKENS_PER_CALL = 7  # _FakeEmbeddingProvider


@pytest.mark.asyncio
async def test_usage_event_equals_sum_of_stubbed_calls_with_all_stages_on(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable_all_aux_stages(monkeypatch)
    provider = RecordingChatProvider(responders=AUX_RESPONDERS)
    embed = install_chat_provider(monkeypatch, provider, provider_key=settings.llm_default_provider)
    recorded: list[tuple[str, str, int]] = []
    monkeypatch.setattr(metrics, "is_metrics_enabled", lambda: True)
    original = metrics.CHAT_TOKENS_TOTAL.labels

    def _labels(**labels: str) -> object:
        counter = original(**labels)

        class _Spy:
            def inc(self, amount: float = 1) -> None:
                recorded.append((labels["stage"], labels["kind"], int(amount)))
                counter.inc(amount)

        return _Spy()

    monkeypatch.setattr(metrics.CHAT_TOKENS_TOTAL, "labels", _labels)

    _payloads, organization_id = await ask_aux_questions(
        client=chat_query_client, db_session=db_session, provider=provider
    )

    kinds = [kind for kind, _ in provider.calls]
    assert EXPECTED_AUX_KINDS <= set(kinds), kinds
    expected_prompt = sum(_KIND_TOKENS[k][0] for k in kinds)
    expected_prompt += EMBEDDING_TOKENS_PER_CALL * len(embed.calls)
    expected_completion = sum(_KIND_TOKENS[k][1] for k in kinds)
    assert len(embed.calls) > 2  # sub-queries from decomposition are embedded too

    events = list(
        (
            await db_session.execute(
                select(UsageEvent).where(UsageEvent.event_type == "chat.completion")
            )
        )
        .scalars()
        .all()
    )
    assert len(events) == 2
    assert sum(e.input_tokens for e in events) == expected_prompt
    assert sum(e.output_tokens for e in events) == expected_completion

    stages: set[str] = set()
    for event in events:
        ledger = event.metadata_json["token_ledger"]
        assert sum(entry["prompt_tokens"] for entry in ledger) == event.input_tokens
        assert sum(entry["completion_tokens"] for entry in ledger) == event.output_tokens
        costs = [Decimal(str(e["cost_usd"])) for e in ledger if e["cost_usd"] is not None]
        assert event.cost_usd is not None
        assert Decimal(str(event.cost_usd)) == pytest.approx(sum(costs, Decimal("0")))
        stages.update(entry["stage"] for entry in ledger)
        for entry in ledger:
            assert set(entry) == {
                "stage",
                "provider",
                "model",
                "prompt_tokens",
                "completion_tokens",
                "cached_tokens",
                "cache_write_tokens",
                "credential_source",
                "cost_usd",
                "estimated",
            }
    assert {"rewrite", "retrieve", "rerank", "conflict", "generate", "verifier", "refiner"} <= (
        stages
    )

    usage = (
        await db_session.execute(
            select(OrgQuotaUsage).where(
                OrgQuotaUsage.organization_id == UUID(organization_id),
                OrgQuotaUsage.quota_type == "tokens",
            )
        )
    ).scalar_one()
    assert usage.current_value == expected_prompt + expected_completion

    prompt_metric = sum(a for _, kind, a in recorded if kind == "prompt")
    completion_metric = sum(a for _, kind, a in recorded if kind == "completion")
    assert (prompt_metric, completion_metric) == (expected_prompt, expected_completion)


def test_ledger_metadata_lists_each_entry_without_text() -> None:
    ledger = TokenLedger()
    ledger.record("rerank", "openai", "m", 3, 2, cached_tokens=1, cost_usd=Decimal("0.5"))
    ledger.record("retrieve", None, "e", 4, 0)
    assert ledger_metadata(ledger) == [
        {
            "stage": "rerank",
            "provider": "openai",
            "model": "m",
            "prompt_tokens": 3,
            "completion_tokens": 2,
            "cached_tokens": 1,
            "cache_write_tokens": 0,
            "credential_source": None,
            "cost_usd": 0.5,
            "estimated": False,
        },
        {
            "stage": "retrieve",
            "provider": None,
            "model": "e",
            "prompt_tokens": 4,
            "completion_tokens": 0,
            "cached_tokens": 0,
            "cache_write_tokens": 0,
            "credential_source": None,
            "cost_usd": None,
            "estimated": False,
        },
    ]


def test_stage_costs_carry_cached_tokens_calls_and_sources() -> None:
    """R12-01: per-stage cached tokens, call count, provider, model, credential source."""
    ledger = TokenLedger()
    with llm_usage_ledger():
        record_traced_call("organization")
        ledger.record("rerank", "openai", "m", 10, 2, cached_tokens=4, cost_usd=Decimal("0.5"))
        record_traced_call("platform")
        ledger.record("rerank", "openai", "m", 5, 1, cached_tokens=0, cache_write_tokens=6)
        record_traced_call("platform")
        ledger.record("generate", "anthropic", "a", 7, 3, credential_source="organization")
    ledger.record("retrieve", None, None, 4, 0)  # no open ledger: source unknown
    ledger.record("conflict", "openai", "x", 1, 1)
    ledger.record("conflict", "gemini", "y", 1, 1)
    costs = stage_costs(ledger)
    assert costs["rerank"] == {
        "prompt_tokens": 15,
        "completion_tokens": 3,
        "cached_tokens": 4,
        "cache_write_tokens": 6,
        "cost_usd": 0.5,
        "estimated": False,
        "calls": 2,
        "provider": "openai",
        "model": "m",
        "credential_source": "mixed",
    }
    assert costs["generate"]["credential_source"] == "organization"
    assert costs["retrieve"]["provider"] is None
    assert costs["retrieve"]["model"] is None
    assert costs["retrieve"]["credential_source"] is None
    assert costs["conflict"]["provider"] == "mixed"
    assert costs["conflict"]["model"] == "mixed"


def test_cache_hit_entry_after_traced_call_is_not_a_provider_call() -> None:
    """R12-01: an entry without a new traced call (embedding cache hit) is not counted."""
    ledger = TokenLedger()
    with llm_usage_ledger():
        record_traced_call("organization")
        ledger.record("rewrite", "openai", "m", 5, 1)
        cached = ledger.record("retrieve", "openai", "e", 0, 0)
    assert cached.provider_call is False
    assert cached.credential_source is None
    costs = stage_costs(ledger)
    assert costs["rewrite"]["calls"] == 1
    assert costs["rewrite"]["credential_source"] == "organization"
    assert costs["retrieve"]["calls"] == 0
    assert costs["retrieve"]["credential_source"] is None


def test_chat_token_metric_ignores_zero_and_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics, "is_metrics_enabled", lambda: True)
    before = metrics.CHAT_TOKENS_TOTAL.labels(stage="unit", kind="prompt")._value.get()
    metrics.record_chat_tokens("unit", "prompt", 0)
    metrics.record_chat_tokens("unit", "prompt", 5)
    after = metrics.CHAT_TOKENS_TOTAL.labels(stage="unit", kind="prompt")._value.get()
    assert after - before == 5
    monkeypatch.setattr(metrics, "is_metrics_enabled", lambda: False)
    metrics.record_chat_tokens("unit", "prompt", 5)
    assert metrics.CHAT_TOKENS_TOTAL.labels(stage="unit", kind="prompt")._value.get() == after


def record_traced_call(source: str) -> None:
    open_ledger = current_usage_ledger()
    assert open_ledger is not None
    open_ledger.record(source)


def test_failed_traced_call_is_consumed_by_next_entry_not_a_later_cache_hit() -> None:
    """R12-01: a traced call with no entry (failed) is not attributed to a cache hit."""
    ledger = TokenLedger()
    with llm_usage_ledger():
        record_traced_call("organization")  # failed aux call: no entry recorded
        record_traced_call("platform")
        first = ledger.record("rewrite", "openai", "m", 5, 1)
        cached = ledger.record("retrieve", "openai", "e", 0, 0)
    assert first.call_count == 2
    assert cached.call_count == 0
    assert cached.credential_source is None
    assert stage_costs(ledger)["retrieve"]["calls"] == 0


def test_retried_generation_counts_every_traced_call() -> None:
    """R12-01: one entry backed by two traced calls (a retry) counts two calls."""
    ledger = TokenLedger()
    with llm_usage_ledger():
        record_traced_call("organization")
        record_traced_call("organization")
        entry = ledger.record("generate", "openai", "m", 50, 5)
    assert entry.call_count == 2
    assert stage_costs(ledger)["generate"]["calls"] == 2
