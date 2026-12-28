"""A provider that cuts the rerank answer is asked once, not for every question."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.domains.ai.providers.protocols import ChatCompletionRequest, ChatCompletionResponse
from app.domains.chat.services import rerank_output_cap
from app.domains.chat.services.rerank_output_cap import OutputCapMemory
from app.domains.chat.services.rerank_results import RerankCandidate, RerankSettings
from app.domains.chat.services.rerank_service import OUTPUT_CAP_TOO_SMALL, RerankService


class _Provider:
    def __init__(self, *, cuts: bool, reason: str = "max_tokens") -> None:
        self.cuts = cuts
        self.reason = reason
        self.calls = 0

    def get_chat_provider(self, provider_key: str | None = None) -> _Provider:
        return self

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.calls += 1
        keys = [line[5:] for line in request.prompt.splitlines() if line.startswith("key: ")]
        # The last candidate is the best one, so a working rerank changes the order.
        scores = [{"key": key, "score": index / 10} for index, key in enumerate(keys)]
        text = json.dumps({"scores": scores})
        return ChatCompletionResponse(
            content=text[:80] if self.cuts else text,
            model=request.model,
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            latency_ms=1,
            stop_reason=self.reason if self.cuts else "end_turn",
        )


def _candidates(count: int = 8) -> list[RerankCandidate]:
    return [
        RerankCandidate(key=str(UUID(int=i + 1)), text="t", similarity_score=1 - i / 10,
                        original_rank=i + 1)
        for i in range(count)
    ]  # fmt: skip


async def _rerank(service: RerankService, organization: UUID | None, model: str = "m") -> Any:
    return await service.rerank(
        query="q",
        candidates=_candidates(),
        enabled=True,
        final_top_k=2,
        settings_override=RerankSettings(
            enabled=True, provider_key="p", model_name=model, batch_size=8, max_input_candidates=8
        ),
        organization_id=organization,
    )


async def test_a_cut_is_paid_for_once_and_the_result_stays_the_same() -> None:
    provider, organization = _Provider(cuts=True), uuid4()
    service = RerankService(provider_factory=provider)
    first = await _rerank(service, organization)
    second = await _rerank(service, organization)
    assert provider.calls == 1
    assert [c.key for c in first.candidates] == [c.key for c in second.candidates]
    assert first.diagnostics.fallback_used and second.diagnostics.fallback_used
    assert second.diagnostics.fallback_reason == OUTPUT_CAP_TOO_SMALL
    assert second.diagnostics.total_tokens == 0

    # Another organization or model may reach another server.
    await _rerank(service, uuid4())
    await _rerank(service, organization, model="other")
    assert provider.calls == 3


async def test_a_provider_that_ignores_the_cap_reranks_every_question() -> None:
    provider, organization = _Provider(cuts=False), uuid4()
    service = RerankService(provider_factory=provider)
    for _ in range(2):
        result = await _rerank(service, organization)
        assert result.candidates[0].key == str(UUID(int=8))
    assert provider.calls == 2


@pytest.mark.parametrize(("reason", "known"), [("end_turn", True), ("max_tokens", False)])
async def test_other_failures_are_not_remembered(reason: str, known: bool) -> None:
    """Broken text without a reported cut, or a call without an organization."""
    provider = _Provider(cuts=True, reason=reason)
    service = RerankService(provider_factory=provider)
    organization = uuid4() if known else None
    await _rerank(service, organization)
    await _rerank(service, organization)
    assert provider.calls == 2


async def test_a_cut_of_a_batch_that_fits_is_not_remembered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.domains.chat.services.rerank_service.output_cannot_fit", lambda _labels: False
    )
    provider, organization = _Provider(cuts=True), uuid4()
    service = RerankService(provider_factory=provider)
    await _rerank(service, organization)
    await _rerank(service, organization)
    assert provider.calls == 2


def test_the_memory_forgets_after_an_hour_and_stays_small(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]
    monkeypatch.setattr(rerank_output_cap, "monotonic", lambda: now[0])
    memory = OutputCapMemory()
    route = (uuid4(), "p", "m")
    assert not memory.is_cut(route)
    memory.remember(route)
    now[0] = 3599
    assert memory.is_cut(route)
    now[0] = 3600
    assert not memory.is_cut(route) and not memory._cut_at

    memory.remember(route)
    for number in range(256):
        memory.remember((uuid4(), "p", str(number)))
    assert len(memory._cut_at) == 256 and not memory.is_cut(route)
