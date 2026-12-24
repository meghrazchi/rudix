"""Token efficiency switches, unit level: rerank labels, parent dedupe, output caps, the
agent's history view, single flight, metrics."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application.chat.pipeline import single_flight
from app.core import metrics_tokens
from app.core.config import settings
from app.core.metrics import registry
from app.domains.agents.services.tool_loop_context import history_cache_hint, model_view
from app.domains.ai.providers.protocols import ChatCompletionRequest, ChatCompletionResponse
from app.domains.ai.providers.request_parts import ChatMessage
from app.domains.chat.services.aux_llm import aux_max_output_tokens
from app.domains.chat.services.parent_context_expansion_service import (
    ParentContextExpansionService,
)
from app.domains.chat.services.rerank_prompt import batch_labels, output_cannot_fit
from app.domains.chat.services.rerank_service import RerankCandidate, RerankService

# --- listwise reranker -----------------------------------------------------------------


class _Reranker:
    """Scores the candidates in reverse order, with the labels found in the prompt."""

    def __init__(self, *, unknown: bool = False) -> None:
        self.unknown = unknown
        self.requests: list[ChatCompletionRequest] = []

    def get_chat_provider(self, provider_key: str | None = None) -> _Reranker:
        return self

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.requests.append(request)
        labels = [
            line.split(":", 1)[1].strip()
            for line in request.prompt.splitlines()
            if line.startswith("key:")
        ]
        scores = [
            {"key": "c99" if self.unknown else label, "score": (index + 1) / 100}
            for index, label in enumerate(labels)
        ]
        return ChatCompletionResponse(
            content=json.dumps({"scores": scores}),
            model="m",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            latency_ms=1,
        )


def _candidates(count: int) -> list[RerankCandidate]:
    return [
        RerankCandidate(key=str(uuid4()), text=f"Text {i}", similarity_score=0.9 - i / 100)
        for i in range(count)
    ]


def test_a_uuid_batch_cannot_fit_the_legacy_output_cap() -> None:
    keys = [str(uuid4()) for _ in range(8)]
    assert output_cannot_fit(batch_labels(keys, compact=False))
    assert not output_cannot_fit(batch_labels(keys[:2], compact=False))
    assert not output_cannot_fit(batch_labels(keys * 25, compact=True))


@pytest.mark.asyncio
async def test_a_rerank_that_cannot_be_answered_is_not_sent() -> None:
    provider = _Reranker()
    candidates = _candidates(8)
    result = await RerankService(provider_factory=provider).rerank(
        query="q", candidates=candidates, enabled=True, final_top_k=3
    )
    assert provider.requests == []
    assert [c.key for c in result.candidates] == [c.key for c in candidates[:3]]
    assert all(c.rerank_score is None for c in result.candidates)
    assert result.diagnostics.fallback_used
    assert result.diagnostics.fallback_reason == "output_cap_too_small"
    assert result.diagnostics.batch_count == 0


@pytest.mark.asyncio
async def test_the_skip_can_be_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rerank_skip_impossible_output_enabled", False)
    provider = _Reranker()
    result = await RerankService(provider_factory=provider).rerank(
        query="q", candidates=_candidates(8), enabled=True, final_top_k=3
    )
    assert len(provider.requests) == 1
    assert provider.requests[0].max_tokens == 64
    # This provider ignores the cap, so its scores are used.
    assert not result.diagnostics.fallback_used


@pytest.mark.asyncio
async def test_the_compact_prompt_is_scored_by_label(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rerank_compact_prompt_enabled", True)
    provider = _Reranker()
    candidates = _candidates(10)
    result = await RerankService(provider_factory=provider, default_batch_size=5).rerank(
        query="q", candidates=candidates, enabled=True, final_top_k=2
    )
    prompt = provider.requests[0].prompt
    assert "key: c1\n" in prompt and '"key": "c1"' in prompt
    assert candidates[0].key not in prompt
    assert "original_rank" not in prompt and "similarity_score" not in prompt
    assert provider.requests[0].max_tokens == 64 + 5 * 20
    # Labels repeat per batch and map back to the batch's own candidates.
    assert [c.key for c in result.candidates] == [candidates[4].key, candidates[9].key]


@pytest.mark.asyncio
async def test_an_unknown_label_keeps_the_vector_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rerank_compact_prompt_enabled", True)
    candidates = _candidates(2)
    result = await RerankService(provider_factory=_Reranker(unknown=True)).rerank(
        query="q", candidates=candidates, enabled=True, final_top_k=2
    )
    assert result.diagnostics.fallback_reason == "ValueError"
    assert [c.key for c in result.candidates] == [c.key for c in candidates]


def test_the_candidate_length_is_read_per_call(monkeypatch: pytest.MonkeyPatch) -> None:
    service = RerankService()
    monkeypatch.setattr(settings, "rerank_default_candidate_chars", 300)
    assert service.default_candidate_chars == 300
    assert RerankService(default_candidate_chars=150).default_candidate_chars == 150


# --- helper calls ----------------------------------------------------------------------


def test_the_helper_output_cap_is_off_at_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "chat_aux_max_output_tokens", 0)
    assert aux_max_output_tokens() is None
    monkeypatch.setattr(settings, "chat_aux_max_output_tokens", 512)
    assert aux_max_output_tokens() == 512


# --- parent sections -------------------------------------------------------------------


def _child(parent: str) -> SimpleNamespace:
    return SimpleNamespace(chunk_id=uuid4(), chunk_level=1, parent_text=parent)


def test_a_shared_parent_is_inserted_once_with_dedupe() -> None:
    chunks = [_child("Section one."), _child("Section one."), _child("Section two.")]
    service = ParentContextExpansionService()
    every = service.expand(chunks=chunks)
    assert (every.expanded_count, every.repeated_parent_count) == (3, 0)
    once = service.expand(chunks=chunks, dedupe=True)
    # The second child keeps its own text: it is not in the map.
    assert set(once.context_map) == {str(chunks[0].chunk_id), str(chunks[2].chunk_id)}
    assert once.repeated_parent_count == 1
    assert once.tokens_used < every.tokens_used


# --- agent history ---------------------------------------------------------------------


def test_the_model_view_drops_diagnostics_and_nulls_only() -> None:
    output = {
        "response": "Two days.",
        "not_found": False,
        "next_offset": None,
        "citations": [{"chunk_id": "c", "rerank_score": None, "tags": [], "withheld": True}],
        "confidence": {"score": 0.8, "category": "high", "explanation": {"weights": {}}},
        "debug": {"usage": {"total_tokens": 3}},
    }
    assert model_view(output) == {
        "response": "Two days.",
        "not_found": False,
        "citations": [{"chunk_id": "c", "tags": [], "withheld": True}],
        "confidence": {"score": 0.8, "category": "high"},
    }
    assert "debug" in output
    assert model_view({"confidence": "high"}) == {"confidence": "high"}


def _history(results: int) -> list[ChatMessage]:
    messages = [ChatMessage(role="user", content="Question")]
    for index in range(results):
        messages.append(ChatMessage(role="assistant", content=f"step {index}"))
        messages.append(ChatMessage(role="tool", content="{}", tool_call_id=f"call-{index}"))
    return messages


@pytest.mark.parametrize(
    ("results", "keep_recent", "expected"),
    [(0, 4, 0), (3, 4, 6), (4, 4, 1), (6, 4, 5), (2, 0, None)],
)
def test_the_breakpoint_ends_before_the_next_compaction(
    results: int, keep_recent: int, expected: int | None
) -> None:
    hint = history_cache_hint(_history(results), keep_recent=keep_recent)
    assert (hint.message_index if hint is not None else None) == expected


def test_no_breakpoint_without_messages() -> None:
    assert history_cache_hint([], keep_recent=4) is None


# --- single flight ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_followers_wait_for_the_leader() -> None:
    organization = uuid4()
    flight = single_flight.lead(organization, 1, "key")
    assert flight is not None
    assert single_flight.lead(organization, 1, "key") is None
    waiting = asyncio.create_task(
        single_flight.wait_for_leader(organization, 1, "key", timeout_seconds=5)
    )
    await asyncio.sleep(0)
    assert not waiting.done()
    flight.release()
    flight.release()
    assert await waiting is True
    assert single_flight._FLIGHTS == {}
    # Nobody leads any more: nothing to wait for.
    assert await single_flight.wait_for_leader(organization, 1, "key", timeout_seconds=5)


@pytest.mark.asyncio
async def test_a_slow_leader_is_not_waited_for_forever() -> None:
    flight = single_flight.lead("org", 1, "slow")
    assert flight is not None
    assert not await single_flight.wait_for_leader("org", 1, "slow", timeout_seconds=0.01)
    flight.release()


@pytest.mark.asyncio
@pytest.mark.isolation
async def test_organizations_and_versions_never_share_a_flight() -> None:
    flights = [
        single_flight.lead("org-a", 1, "key"),
        single_flight.lead("org-b", 1, "key"),
        single_flight.lead("org-a", 2, "key"),
    ]
    assert all(flight is not None for flight in flights)
    for flight in flights:
        assert flight is not None
        flight.release()


# --- metrics ---------------------------------------------------------------------------


def _value(name: str, **labels: str) -> float:
    return registry.get_sample_value(name, labels) or 0.0


def test_question_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics_tokens, "is_metrics_enabled", lambda: True)
    names = {
        "tokens": ("rudix_chat_question_tokens_sum", {"profile": "economy"}),
        "questions": ("rudix_chat_question_tokens_count", {"profile": "economy"}),
        "calls": ("rudix_chat_question_model_calls_sum", {"profile": "economy"}),
        "rerank": ("rudix_chat_model_calls_total", {"stage": "rerank"}),
        "shared": ("rudix_chat_single_flight_total", {"result": "shared"}),
        "cache": ("rudix_graph_extraction_cache_total", {"result": "hit"}),
    }

    def read() -> dict[str, float]:
        return {key: _value(name, **labels) for key, (name, labels) in names.items()}

    def record() -> None:
        metrics_tokens.record_question_tokens("economy", [("rerank", 3, 900), ("answer", 1, 100)])
        metrics_tokens.record_single_flight("shared")
        metrics_tokens.record_graph_extraction_cache("hit")

    before = read()
    record()
    after = read()
    assert {key: after[key] - before[key] for key in names} == {
        "tokens": 1000,
        "questions": 1,
        "calls": 4,
        "rerank": 3,
        "shared": 1,
        "cache": 1,
    }
    monkeypatch.setattr(metrics_tokens, "is_metrics_enabled", lambda: False)
    record()
    assert read() == after
