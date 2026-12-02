"""Anthropic adapter (R11-05): error mapping, auth-failure hook, factory, settings, catalogue,
and LLMService honouring Retry-After. No network."""

from __future__ import annotations

from typing import Any

import anthropic
import httpx
import pytest
from pydantic import SecretStr, ValidationError
from test_config import valid_settings_kwargs

from app.core.config import Settings, settings
from app.core.settings.ai_providers import parse_model_catalog
from app.domains.ai.providers.anthropic.adapter import AnthropicChatProvider
from app.domains.ai.providers.anthropic.catalog import catalog_capabilities
from app.domains.ai.providers.anthropic.error_mapping import translate_error
from app.domains.ai.providers.capability_registry import ModelCapabilityRegistry
from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderAuthenticationError,
    ProviderContentFilterError,
    ProviderContextLengthError,
    ProviderError,
    ProviderInternalError,
    ProviderOverloadedError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.factory import ProviderFactory
from app.domains.ai.providers.protocols import ChatCompletionRequest
from app.domains.ai.providers.resilience import ResilientChatProvider, counts_as_failure
from app.domains.chat.services.llm_service import LLMService

_SECRET = "sk-ant-api03-contract-secret-0123456789"
_PROMPT_TEXT = "Confidential context block"
_REQUEST = httpx.Request("POST", "https://api.anthropic.test/v1/messages")


def _status_error(
    status: int,
    *,
    message: str = f"Invalid key {_SECRET} for {_PROMPT_TEXT}",
    error_type: str | None = None,
    headers: dict[str, str] | None = None,
) -> anthropic.APIStatusError:
    response = httpx.Response(status, request=_REQUEST, headers=headers or {})
    body: Any = {"type": "error", "error": {"type": error_type, "message": message}}
    if error_type is None:
        body = None
    classes: dict[int, type[anthropic.APIStatusError]] = {
        400: anthropic.BadRequestError,
        401: anthropic.AuthenticationError,
        403: anthropic.PermissionDeniedError,
        404: anthropic.NotFoundError,
        413: anthropic.RequestTooLargeError,
        429: anthropic.RateLimitError,
        500: anthropic.InternalServerError,
        503: anthropic.ServiceUnavailableError,
        504: anthropic.DeadlineExceededError,
        529: anthropic.OverloadedError,
    }
    return classes[status](message, response=response, body=body)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_status_error(401, error_type="authentication_error"), ProviderAuthenticationError),
        (_status_error(403, error_type="permission_error"), ProviderPolicyBlockedError),
        (_status_error(413, error_type="request_too_large"), ProviderContextLengthError),
        (
            _status_error(400, message="prompt is too long: 2000000 tokens > 1000000 maximum"),
            ProviderContextLengthError,
        ),
        (_status_error(400, error_type="invalid_request_error"), InvalidProviderResponseError),
        (_status_error(404, error_type="not_found_error"), InvalidProviderResponseError),
        (_status_error(429, error_type="rate_limit_error"), ProviderQuotaExceededError),
        (_status_error(529, error_type="overloaded_error"), ProviderOverloadedError),
        (_status_error(503, error_type="overloaded_error"), ProviderOverloadedError),
        (_status_error(503), ProviderUnavailableError),
        (_status_error(504), ProviderTimeoutError),
        (_status_error(500, error_type="api_error"), ProviderInternalError),
        (anthropic.APITimeoutError(request=_REQUEST), ProviderTimeoutError),
        (anthropic.APIConnectionError(request=_REQUEST), ProviderUnavailableError),
        (ConnectionResetError("reset"), ProviderUnavailableError),
        (RuntimeError(_SECRET), ProviderInternalError),
    ],
)
def test_errors_are_mapped_without_secrets_or_prompt_text(
    error: Exception, expected: type[ProviderError]
) -> None:
    mapped = translate_error(error)

    assert type(mapped) is expected
    assert _SECRET not in str(mapped)
    assert _PROMPT_TEXT not in str(mapped)


def test_error_type_is_named_only_when_it_is_a_plain_token() -> None:
    assert "permission_error" in str(
        translate_error(_status_error(403, error_type="permission_error"))
    )
    odd = translate_error(_status_error(403, error_type="Bad Type!"))
    assert str(odd) == "Anthropic denied the request (status 403)"


def test_retry_after_is_kept_on_rate_limit_and_overload() -> None:
    limited = translate_error(_status_error(429, headers={"retry-after": "7"}))
    overloaded = translate_error(_status_error(529, headers={"retry-after-ms": "1500"}))

    assert isinstance(limited, ProviderQuotaExceededError)
    assert limited.retry_after_seconds == 7.0
    assert isinstance(overloaded, ProviderOverloadedError)
    assert overloaded.retry_after_seconds == 1.5
    # Overload is transient (breaker and retries); a rate limit and context length are not.
    assert counts_as_failure(overloaded)
    assert not counts_as_failure(limited)
    assert not counts_as_failure(ProviderContextLengthError("x"))


def test_provider_errors_pass_through_and_auth_marks_credential() -> None:
    original = ProviderContentFilterError("refusal")
    assert translate_error(original) is original
    assert ProviderAuthenticationError.credential_invalid is True
    assert isinstance(ProviderAuthenticationError("x"), ProviderPolicyBlockedError)


class _FailingMessages:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def create(self, **kwargs: Any) -> Any:
        raise self.error


class _FailingClient:
    def __init__(self, error: Exception) -> None:
        self.messages = _FailingMessages(error)


def _provider(error: Exception, hook: Any = None) -> AnthropicChatProvider:
    return AnthropicChatProvider(
        client=_FailingClient(error),
        model_name="claude-contract-1",
        max_output_tokens=16,
        on_auth_failure=hook,
    )


async def test_auth_failure_calls_hook_once_and_raises_safely() -> None:
    calls: list[str] = []

    async def mark_invalid() -> None:
        calls.append("invalid")

    provider = _provider(_status_error(401, error_type="authentication_error"), mark_invalid)
    with pytest.raises(ProviderAuthenticationError) as caught:
        await provider.complete(ChatCompletionRequest(prompt=_PROMPT_TEXT))

    assert calls == ["invalid"]
    assert _SECRET not in str(caught.value) and _PROMPT_TEXT not in str(caught.value)


async def test_failing_hook_does_not_mask_the_auth_error(caplog: pytest.LogCaptureFixture) -> None:
    async def broken() -> None:
        raise RuntimeError(_SECRET)

    provider = _provider(_status_error(401), broken)
    with pytest.raises(ProviderAuthenticationError):
        await provider.complete(ChatCompletionRequest(prompt="Q"))
    assert _SECRET not in caplog.text


async def test_other_errors_do_not_call_hook_and_stream_errors_are_mapped() -> None:
    calls: list[str] = []

    async def hook() -> None:
        calls.append("x")

    provider = _provider(_status_error(429), hook)
    with pytest.raises(ProviderQuotaExceededError):
        await provider.complete(ChatCompletionRequest(prompt="Q"))
    with pytest.raises(ProviderQuotaExceededError):
        async for _ in provider.stream(ChatCompletionRequest(prompt="Q")):
            pass  # pragma: no cover - the stream fails before yielding
    with pytest.raises(ProviderAuthenticationError):
        async for _ in _provider(_status_error(401)).stream(ChatCompletionRequest(prompt="Q")):
            pass  # pragma: no cover - the stream fails before yielding
    assert calls == []


async def test_error_during_stream_iteration_is_mapped() -> None:
    from test_anthropic_adapter import _Client, _FakeStream

    stream = _FakeStream([], error=anthropic.APIConnectionError(request=_REQUEST))
    provider = AnthropicChatProvider(client=_Client(stream), model_name="m", max_output_tokens=16)
    with pytest.raises(ProviderUnavailableError):
        async for _ in provider.stream(ChatCompletionRequest(prompt="Q")):
            pass  # pragma: no cover - no events
    assert stream.closed is True


# --- factory --------------------------------------------------------------------------


def test_factory_builds_anthropic_chat_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "anthropic_api_key", SecretStr(_SECRET))
    monkeypatch.setattr(settings, "anthropic_llm_model", "claude-unit")
    monkeypatch.setattr(settings, "anthropic_forced_tool_choice_enabled", True)

    provider = ProviderFactory().get_chat_provider("anthropic")

    assert isinstance(provider, ResilientChatProvider)
    inner = provider.inner
    assert isinstance(inner, AnthropicChatProvider)
    assert inner._model_name == "claude-unit"
    assert inner._forced_tool_choice is True


def test_factory_anthropic_needs_key_and_has_no_embeddings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    factory = ProviderFactory()

    with pytest.raises(ProviderUnavailableError, match="ANTHROPIC_API_KEY"):
        factory.get_chat_provider("anthropic")
    with pytest.raises(UnsupportedCapabilityError):
        factory.get_embedding_provider("anthropic")


# --- settings and catalogue -----------------------------------------------------------


def _settings(**extra: Any) -> Settings:
    kwargs: dict[str, Any] = {"_env_file": None, **valid_settings_kwargs(), **extra}
    return Settings(**kwargs)


def test_settings_defaults_and_catalogue() -> None:
    loaded = _settings()
    assert loaded.anthropic_api_key is None
    assert loaded.anthropic_send_sampling_params is False
    assert loaded.anthropic_forced_tool_choice_enabled is False
    names = [cap.model_name for cap in catalog_capabilities(loaded.anthropic_chat_models)]
    assert "claude-opus-5-5" in names


@pytest.mark.parametrize(
    "catalogue",
    ["claude", "bad name:1000", "m:abc", "m:0", "m:1000,m:2000"],
)
def test_settings_reject_malformed_catalogue(catalogue: str) -> None:
    with pytest.raises(ValidationError, match="ANTHROPIC_CHAT_MODELS"):
        _settings(anthropic_chat_models=catalogue)


def test_catalogue_parses_blank_entries_and_registers_models() -> None:
    assert parse_model_catalog(" a:10 , ,b@2:20") == [("a", 10), ("b@2", 20)]
    assert parse_model_catalog("") == []
    registry = ModelCapabilityRegistry()
    from app.domains.ai.providers.anthropic.catalog import register_anthropic

    register_anthropic(registry, "claude-x:200000")
    assert registry.require("anthropic", "claude-x").context_window == 200000
    assert registry.provider_capabilities("anthropic").supports_embeddings is False


def test_settings_require_key_for_anthropic_default_provider() -> None:
    with pytest.raises(ValidationError, match="anthropic_api_key is required"):
        _settings(llm_default_provider="anthropic", feature_enable_llm=True)
    loaded = _settings(
        llm_default_provider="anthropic", feature_enable_llm=True, anthropic_api_key=_SECRET
    )
    assert loaded.anthropic_api_key is not None
    assert _settings(
        llm_default_provider="anthropic",
        feature_enable_llm=False,
        feature_enable_evaluations=False,
    )


def test_settings_reject_anthropic_embeddings() -> None:
    with pytest.raises(ValidationError, match="no embeddings"):
        _settings(embedding_default_provider="anthropic")


def test_settings_reject_model_name_with_whitespace() -> None:
    with pytest.raises(ValidationError):
        _settings(anthropic_llm_model="claude opus")


# --- LLMService honours Retry-After ---------------------------------------------------


def test_llm_service_honours_retry_after_up_to_the_cap() -> None:
    service = LLMService(retry_base_seconds=0.4, retry_max_seconds=3.0)

    assert (
        service._honour_retry_after(ProviderOverloadedError("x", retry_after_seconds=2), 0.4) == 2
    )
    assert (
        service._honour_retry_after(ProviderQuotaExceededError("x", retry_after_seconds=60), 0.4)
        == 3.0
    )
    assert service._honour_retry_after(ProviderOverloadedError("x"), 0.4) == 0.4
    assert (
        service._honour_retry_after(ProviderOverloadedError("x", retry_after_seconds=0.1), 0.4)
        == 0.4
    )
