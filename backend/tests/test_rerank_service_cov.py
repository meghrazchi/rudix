from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import settings
from app.domains.ai.providers.protocols import ChatCompletionRequest, ChatCompletionResponse
from app.domains.chat.services.rerank_service import (
    RerankCandidate,
    RerankService,
    RerankSettings,
)


class Provider:
    def __init__(self, *contents: str) -> None:
        self.contents = list(contents)

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        return ChatCompletionResponse(
            content=self.contents.pop(0),
            model="m",
            prompt_tokens=3,
            completion_tokens=2,
            total_tokens=5,
            latency_ms=1,
        )


class Factory:
    def __init__(self, provider: Any = None, error: Exception | None = None) -> None:
        self.provider = provider
        self.error = error

    def get_chat_provider(self, provider_key: str | None = None) -> Any:
        if self.error is not None:
            raise self.error
        return self.provider


def candidate(key: str, similarity: float, rank: int) -> RerankCandidate:
    return RerankCandidate(
        key=key, text=f"{key} text", similarity_score=similarity, original_rank=rank
    )


CANDIDATES = [candidate("a", 0.9, 1), candidate("b", 0.8, 2)]


def config(**kw: Any) -> RerankSettings:
    base: dict[str, Any] = {
        "enabled": True,
        "provider_key": "p",
        "model_name": "rerank-model",
        "batch_size": 2,
        "max_input_candidates": 2,
        "max_candidate_chars": 256,
    }
    base.update(kw)
    return RerankSettings(**base)


def test_clamp_and_truncate_helpers() -> None:
    assert RerankService._clamp_score(-0.5) == 0.0
    assert RerankService._clamp_score(1.5) == 1.0
    assert RerankService._clamp_score(0.4) == 0.4
    assert RerankService._truncate_text("  abcdef  ", 3) == "abc"
    assert RerankService._truncate_text("  ab  ", 3) == "ab"


@pytest.mark.asyncio
async def test_final_top_k_must_be_positive_and_no_candidates_is_empty() -> None:
    service = RerankService(default_provider_key="p")
    with pytest.raises(ValueError, match="final_top_k"):
        await service.rerank(query="q", candidates=CANDIDATES, enabled=True, final_top_k=0)
    result = await service.rerank(query="q", candidates=[], enabled=True, final_top_k=2)
    assert result.candidates == [] and result.diagnostics.requested_count == 0


@pytest.mark.asyncio
async def test_missing_provider_key_falls_back_to_original_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rerank_default_provider", "")
    service = RerankService(default_provider_key=None, provider_factory=Factory())
    result = await service.rerank(
        query="q",
        candidates=CANDIDATES,
        enabled=True,
        final_top_k=2,
        settings_override=config(provider_key=None),
    )
    assert [c.key for c in result.candidates] == ["a", "b"]
    assert result.diagnostics.fallback_used is True
    assert result.diagnostics.fallback_reason == "provider_not_configured"
    assert result.diagnostics.provider_key is None


@pytest.mark.asyncio
async def test_provider_factory_failure_falls_back() -> None:
    service = RerankService(provider_factory=Factory(error=RuntimeError("no such provider")))
    result = await service.rerank(
        query="q",
        candidates=CANDIDATES,
        enabled=True,
        final_top_k=1,
        settings_override=config(),
    )
    assert [c.key for c in result.candidates] == ["a"]
    assert result.diagnostics.fallback_reason == "provider_unavailable"
    assert result.diagnostics.provider_key == "p"
    assert result.diagnostics.selected_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("", "no content"),
        ("not json", "invalid"),
        (json.dumps({"scores": [{"key": "a", "score": 0.5}]}), "mismatch"),
        (json.dumps({"scores": [{"key": "a", "score": 0.5}, {"key": "zzz", "score": 0.5}]}), None),
    ],
)
async def test_malformed_provider_output_falls_back(content: str, reason: str | None) -> None:
    service = RerankService(provider_factory=Factory(Provider(content)))
    result = await service.rerank(
        query="q",
        candidates=CANDIDATES,
        enabled=True,
        final_top_k=2,
        settings_override=config(),
    )
    assert [c.key for c in result.candidates] == ["a", "b"]
    assert result.diagnostics.fallback_used is True
    assert all(c.rerank_score is None for c in result.candidates)


@pytest.mark.asyncio
async def test_out_of_range_scores_are_clamped() -> None:
    content = json.dumps({"scores": [{"key": "a", "score": 0.2}, {"key": "b", "score": 0.7}]})
    service = RerankService(provider_factory=Factory(Provider(content)))
    result = await service.rerank(
        query="q",
        candidates=CANDIDATES,
        enabled=True,
        final_top_k=2,
        settings_override=config(),
    )
    assert [c.key for c in result.candidates] == ["b", "a"]
    assert result.diagnostics.total_tokens == 5


def test_route_uses_profile_provider_and_model() -> None:
    service = RerankService(default_provider_key="p", default_model_name="rm")
    profile = SimpleNamespace(provider_type="p2", base_model="base")
    assert service._route(config(provider_key=None, model_name=None), profile) == (  # type: ignore[arg-type]
        "p2",
        "base",
    )
    same = SimpleNamespace(provider_type="p", base_model="base")
    assert service._route(config(provider_key=None, model_name=None), same) == (  # type: ignore[arg-type]
        "p",
        "rm",
    )
    assert service._route(config(), profile) == ("p", "rerank-model")  # type: ignore[arg-type]
    assert service._route(config(provider_key=None, model_name=None), None) == ("p", "rm")


def test_default_provider_factory_and_candidate_count() -> None:
    from app.domains.ai.providers.factory import default_provider_factory

    service = RerankService(default_input_candidates=7)
    assert service.candidate_count == 7
    assert service._resolve_provider_factory() is default_provider_factory
    injected = Factory()
    assert RerankService(provider_factory=injected)._resolve_provider_factory() is injected
