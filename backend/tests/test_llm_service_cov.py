from __future__ import annotations

import pytest

from app.core.config import settings
from app.domains.ai.providers.errors import (
    ProviderInternalError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.protocols import ChatCompletionRequest, ChatCompletionResponse
from app.domains.ai.providers.resilience import BreakerOpenError
from app.domains.chat.services.llm_service import (
    LLMService,
    PermanentLLMServiceError,
    ProviderBusyLLMServiceError,
    TransientLLMServiceError,
)
from app.rate_limit.concurrency import ProviderBusyError

GOOD = '{"answer":"Fine","not_found":false,"citations":[]}'


def response(content: str) -> ChatCompletionResponse:
    return ChatCompletionResponse(
        content=content,
        model="m",
        prompt_tokens=1,
        completion_tokens=1,
        total_tokens=2,
        latency_ms=1,
    )


class Scripted:
    def __init__(self, *items: ChatCompletionResponse | Exception) -> None:
        self.items = list(items)
        self.calls: list[ChatCompletionRequest] = []

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.calls.append(request)
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr("app.domains.chat.services.llm_service.asyncio.sleep", fake_sleep)
    return slept


def service(provider: Scripted, attempts: int = 3) -> LLMService:
    return LLMService(
        retry_max_attempts=attempts,
        retry_base_seconds=1.0,
        retry_max_seconds=1.5,
        provider=provider,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_disabled_feature_and_blank_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    svc = service(Scripted())
    with pytest.raises(PermanentLLMServiceError, match="prompt is required"):
        await svc.generate_answer(prompt="   ")
    monkeypatch.setattr(settings, "feature_enable_llm", False)
    with pytest.raises(PermanentLLMServiceError, match="disabled"):
        await svc.generate_answer(prompt="hello")


@pytest.mark.asyncio
async def test_json_mode_rejected_twice_is_permanent() -> None:
    provider = Scripted(UnsupportedCapabilityError("no json"), UnsupportedCapabilityError("no"))
    with pytest.raises(PermanentLLMServiceError, match="JSON mode"):
        await service(provider).generate_answer(prompt="p")
    assert [call.json_mode for call in provider.calls] == [True, False]


@pytest.mark.asyncio
async def test_breaker_open_is_transient_without_retry(no_sleep: list[float]) -> None:
    provider = Scripted(BreakerOpenError("open"))
    with pytest.raises(TransientLLMServiceError, match="circuit breaker"):
        await service(provider).generate_answer(prompt="p")
    assert len(provider.calls) == 1 and no_sleep == []


@pytest.mark.asyncio
async def test_provider_busy_is_a_permanent_busy_error() -> None:
    with pytest.raises(ProviderBusyLLMServiceError, match="concurrency"):
        await service(Scripted(ProviderBusyError("busy"))).generate_answer(prompt="p")


@pytest.mark.asyncio
async def test_unknown_provider_exception_is_permanent() -> None:
    with pytest.raises(PermanentLLMServiceError, match="failed permanently"):
        await service(Scripted(RuntimeError("boom"))).generate_answer(prompt="p")


@pytest.mark.asyncio
async def test_transient_errors_back_off_then_exhaust(no_sleep: list[float]) -> None:
    errors = [ProviderInternalError("a"), ProviderInternalError("b"), ProviderInternalError("c")]
    provider = Scripted(*errors)
    with pytest.raises(TransientLLMServiceError, match="after retries") as info:
        await service(provider, attempts=3).generate_answer(prompt="p")
    assert info.value.__cause__ is errors[-1]
    # Exponential backoff is capped at retry_max_seconds.
    assert no_sleep == [1.0, 1.5]


@pytest.mark.asyncio
async def test_empty_content_is_retried_then_permanent(no_sleep: list[float]) -> None:
    ok = Scripted(response(""), response(GOOD))
    result = await service(ok, attempts=2).generate_answer(prompt="p")
    assert result.answer == "Fine" and result.retry_count == 1
    assert no_sleep == [1.0]
    empty = Scripted(response(""), response(""))
    with pytest.raises(PermanentLLMServiceError, match="no content"):
        await service(empty, attempts=2).generate_answer(prompt="p")


@pytest.mark.asyncio
async def test_unparseable_output_degrades_to_not_found() -> None:
    result = await service(Scripted(response("no json at all")), attempts=1).generate_answer(
        prompt="p"
    )
    assert result.answer == "" and result.not_found is True
    assert result.citations == [] and result.used_fallback_parser is True
    broken = await service(Scripted(response("{ not valid }")), attempts=1).generate_answer(
        prompt="p"
    )
    assert broken.not_found is True and broken.used_fallback_parser is True


@pytest.mark.asyncio
async def test_answer_is_truncated_and_stripped_of_nul_bytes() -> None:
    content = '{"answer":"  abc\\u0000defghij  ","not_found":false,"citations":[]}'
    svc = LLMService(max_answer_chars=6, provider=Scripted(response(content)))  # type: ignore[arg-type]
    result = await svc.generate_answer(prompt="p")
    assert result.answer == "abcdef"


@pytest.mark.asyncio
async def test_run_with_retry_without_attempts_is_transient() -> None:
    svc = service(Scripted())
    with pytest.raises(TransientLLMServiceError, match="after retries"):
        await svc._run_with_retry(
            prompt="p",
            provider=Scripted(),  # type: ignore[arg-type]
            model_name="m",
            max_attempts=0,
        )
