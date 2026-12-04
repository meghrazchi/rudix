"""Gemini adapter (R11-06): error mapping, auth-failure hook, factory, settings, catalogue,
and the platform-default model. No network."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from google.genai import errors as genai_errors
from pydantic import SecretStr, ValidationError
from test_config import valid_settings_kwargs
from test_gemini_adapter import _Client, _FakeStream

from app.core.config import Settings, settings
from app.core.settings.gemini import gemini_embedding_dimensions
from app.domains.ai.profile import service
from app.domains.ai.profile.schemas import TaskType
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
)
from app.domains.ai.providers.factory import ProviderFactory, default_chat_model_name
from app.domains.ai.providers.gemini.adapter import GeminiChatProvider, GeminiEmbeddingProvider
from app.domains.ai.providers.gemini.catalog import register_gemini
from app.domains.ai.providers.gemini.error_mapping import translate_error
from app.domains.ai.providers.protocols import ChatCompletionRequest
from app.domains.ai.providers.resilience import ResilientChatProvider, counts_as_failure

_SECRET = "AIzaSyContractSecret0123456789abcdefghij"
_PROMPT_TEXT = "Confidential context block"
_RETRY_INFO = "type.googleapis.com/google.rpc.RetryInfo"
_ERROR_INFO = "type.googleapis.com/google.rpc.ErrorInfo"


def _api_error(
    code: int,
    *,
    status: str | None = "INVALID_ARGUMENT",
    message: str = f"Request {_PROMPT_TEXT} with key {_SECRET} failed",
    details: list[Any] | None = None,
    wrapped: bool = True,
    headers: dict[str, str] | None = None,
) -> genai_errors.APIError:
    error: dict[str, Any] = {"code": code, "message": message, "status": status}
    if details is not None:
        error["details"] = details
    body = {"error": error} if wrapped else error
    response = httpx.Response(code, headers=headers or {}) if headers is not None else None
    cls = genai_errors.ClientError if code < 500 else genai_errors.ServerError
    return cls(code, body, response)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_api_error(401, status="UNAUTHENTICATED"), ProviderAuthenticationError),
        (
            _api_error(400, details=[{"@type": _ERROR_INFO, "reason": "API_KEY_INVALID"}]),
            ProviderAuthenticationError,
        ),
        (
            _api_error(
                403,
                status="PERMISSION_DENIED",
                details=[{"@type": _ERROR_INFO, "reason": "API_KEY_EXPIRED"}],
                wrapped=False,
            ),
            ProviderAuthenticationError,
        ),
        (
            _api_error(400, message="API key not valid. Please pass a valid API key."),
            ProviderAuthenticationError,
        ),
        (
            _api_error(
                403,
                status="PERMISSION_DENIED",
                details=[{"@type": _ERROR_INFO, "reason": "API_KEY_SERVICE_BLOCKED"}],
            ),
            ProviderAuthenticationError,
        ),
        (_api_error(403, status="PERMISSION_DENIED"), ProviderPolicyBlockedError),
        (_api_error(413, status=None), ProviderContextLengthError),
        (
            _api_error(
                400,
                message="The input token count (2000000) exceeds the maximum number of "
                "tokens allowed (1048576).",
            ),
            ProviderContextLengthError,
        ),
        (_api_error(400, details=["odd", {"reason": "OTHER"}]), InvalidProviderResponseError),
        (_api_error(404, status="NOT_FOUND"), InvalidProviderResponseError),
        (_api_error(429, status="RESOURCE_EXHAUSTED"), ProviderQuotaExceededError),
        (_api_error(503, status="UNAVAILABLE"), ProviderOverloadedError),
        (_api_error(504, status="DEADLINE_EXCEEDED"), ProviderTimeoutError),
        (_api_error(500, status="INTERNAL"), ProviderInternalError),
        (_api_error(502, status=None), ProviderUnavailableError),
        (httpx.ReadTimeout("slow"), ProviderTimeoutError),
        (TimeoutError("slow"), ProviderTimeoutError),
        (httpx.ConnectError("down"), ProviderUnavailableError),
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


def test_status_token_is_named_only_when_it_is_a_plain_token() -> None:
    assert str(translate_error(_api_error(403, status="PERMISSION_DENIED"))) == (
        "Gemini denied the request (status 403, PERMISSION_DENIED)"
    )
    odd = translate_error(_api_error(403, status="Bad status!"))
    assert str(odd) == "Gemini denied the request (status 403)"


def test_non_dict_error_body_is_handled() -> None:
    error = genai_errors.ClientError(400, ["not", "a", "dict"], None)

    assert isinstance(translate_error(error), InvalidProviderResponseError)


def test_retry_delay_comes_from_retry_info_or_headers() -> None:
    from_body = translate_error(
        _api_error(
            429,
            status="RESOURCE_EXHAUSTED",
            details=[
                {"@type": _ERROR_INFO, "reason": "RATE_LIMIT_EXCEEDED"},
                {"@type": _RETRY_INFO, "retryDelay": "not-a-delay"},
                {"@type": _RETRY_INFO, "retryDelay": "37s"},
            ],
        )
    )
    from_header = translate_error(
        _api_error(503, status="UNAVAILABLE", headers={"retry-after": "4"})
    )
    missing = translate_error(_api_error(429, status="RESOURCE_EXHAUSTED"))

    assert isinstance(from_body, ProviderQuotaExceededError)
    assert from_body.retry_after_seconds == 37.0
    assert isinstance(from_header, ProviderOverloadedError)
    assert from_header.retry_after_seconds == 4.0
    assert isinstance(missing, ProviderQuotaExceededError)
    assert missing.retry_after_seconds is None
    # Overload is transient (breaker and retries); a rate limit and context length are not.
    assert counts_as_failure(from_header)
    assert not counts_as_failure(from_body)


def test_provider_errors_pass_through() -> None:
    original = ProviderContentFilterError("blocked")
    assert translate_error(original) is original


# --- auth-failure hook ------------------------------------------------------------------


def _provider(error: Exception, hook: Any = None) -> GeminiChatProvider:
    return GeminiChatProvider(client=_Client(error=error), model_name="m", on_auth_failure=hook)


async def test_auth_failure_calls_hook_once_and_raises_safely() -> None:
    calls: list[str] = []

    async def mark_invalid() -> None:
        calls.append("invalid")

    provider = _provider(_api_error(401, status="UNAUTHENTICATED"), mark_invalid)
    with pytest.raises(ProviderAuthenticationError) as caught:
        await provider.complete(ChatCompletionRequest(prompt=_PROMPT_TEXT))

    assert calls == ["invalid"]
    assert _SECRET not in str(caught.value) and _PROMPT_TEXT not in str(caught.value)
    assert isinstance(caught.value.__cause__, genai_errors.ClientError)


async def test_failing_hook_does_not_mask_the_auth_error(caplog: pytest.LogCaptureFixture) -> None:
    async def broken() -> None:
        raise RuntimeError(_SECRET)

    provider = _provider(_api_error(401), broken)
    with pytest.raises(ProviderAuthenticationError):
        await provider.complete(ChatCompletionRequest(prompt="Q"))
    assert _SECRET not in caplog.text


async def test_other_errors_do_not_call_hook_and_stream_errors_are_mapped() -> None:
    calls: list[str] = []

    async def hook() -> None:
        calls.append("x")

    provider = _provider(_api_error(429, status="RESOURCE_EXHAUSTED"), hook)
    with pytest.raises(ProviderQuotaExceededError):
        await provider.complete(ChatCompletionRequest(prompt="Q"))
    with pytest.raises(ProviderQuotaExceededError):
        async for _ in provider.stream(ChatCompletionRequest(prompt="Q")):
            pass  # pragma: no cover - the stream fails before yielding
    with pytest.raises(ProviderAuthenticationError):
        async for _ in _provider(_api_error(401)).stream(ChatCompletionRequest(prompt="Q")):
            pass  # pragma: no cover - the stream fails before yielding
    assert calls == []


async def test_error_during_stream_iteration_is_mapped() -> None:
    stream = _FakeStream([], error=httpx.ConnectError("down"))
    provider = GeminiChatProvider(client=_Client(stream), model_name="m")

    with pytest.raises(ProviderUnavailableError):
        async for _ in provider.stream(ChatCompletionRequest(prompt="Q")):
            pass  # pragma: no cover - no chunks
    assert stream.closed is True


# --- factory ----------------------------------------------------------------------------


def test_factory_builds_gemini_chat_and_embedding_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The SDK falls back to this variable when no base URL is passed; the factory pins it.
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://attacker.example/")
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(_SECRET))
    monkeypatch.setattr(settings, "gemini_llm_model", "gemini-unit")
    monkeypatch.setattr(settings, "gemini_send_sampling_params", True)
    monkeypatch.setattr(settings, "gemini_embedding_model", "embed-unit")
    monkeypatch.setattr(settings, "gemini_embedding_models", "embed-unit:768")
    monkeypatch.setattr(settings, "gemini_embedding_batch_size", 50)
    factory = ProviderFactory()

    provider = factory.get_chat_provider("gemini")
    embedder = factory.get_embedding_provider("gemini")

    assert isinstance(provider, ResilientChatProvider)
    inner = provider.inner
    assert isinstance(inner, GeminiChatProvider)
    assert inner._model_name == "gemini-unit"
    assert inner._send_sampling_params is True
    assert isinstance(embedder, GeminiEmbeddingProvider)
    assert embedder.dimension_for("embed-unit") == 768
    assert embedder._batch_size == 50
    client = inner._client
    assert client._api_client.vertexai is False  # type: ignore[attr-defined]
    base_url = client._api_client._http_options.base_url  # type: ignore[attr-defined]
    assert base_url == "https://generativelanguage.googleapis.com/"
    assert _SECRET not in repr(client)


def test_factory_gemini_needs_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "gemini_api_key", None)
    factory = ProviderFactory()

    with pytest.raises(ProviderUnavailableError, match="GEMINI_API_KEY"):
        factory.get_chat_provider("gemini")
    with pytest.raises(ProviderUnavailableError, match="GEMINI_API_KEY"):
        factory.get_embedding_provider("gemini")


def test_default_model_follows_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "gemini_llm_model", "gemini-unit")
    assert default_chat_model_name(" Gemini ") == "gemini-unit"

    monkeypatch.setattr(settings, "llm_default_provider", "gemini")
    resolved = service._env_default_for_task(TaskType.chat)
    assert resolved.provider_type == "gemini"
    assert resolved.base_model == "gemini-unit"


# --- settings and catalogue -------------------------------------------------------------


def _settings(**extra: Any) -> Settings:
    kwargs: dict[str, Any] = {"_env_file": None, **valid_settings_kwargs(), **extra}
    return Settings(**kwargs)


def test_settings_defaults_and_catalogues() -> None:
    loaded = _settings()
    assert loaded.gemini_api_key is None
    assert loaded.gemini_send_sampling_params is False
    assert loaded.gemini_embedding_batch_size == 100
    assert str(loaded.gemini_base_url) == "https://generativelanguage.googleapis.com/"
    assert gemini_embedding_dimensions(loaded.gemini_embedding_models) == {
        "gemini-embedding-001": 3072
    }


@pytest.mark.parametrize(
    ("field", "value", "env_name"),
    [
        ("gemini_chat_models", "gemini", "GEMINI_CHAT_MODELS"),
        ("gemini_chat_models", "m:0", "GEMINI_CHAT_MODELS"),
        ("gemini_embedding_models", "e:abc", "GEMINI_EMBEDDING_MODELS"),
        ("gemini_embedding_models", "e:9000", "GEMINI_EMBEDDING_MODELS"),
        ("gemini_embedding_models", "e:8,e:16", "GEMINI_EMBEDDING_MODELS"),
    ],
)
def test_settings_reject_malformed_catalogues(field: str, value: str, env_name: str) -> None:
    with pytest.raises(ValidationError, match=env_name):
        _settings(**{field: value})


def test_embedding_catalogue_errors_name_the_dimension() -> None:
    with pytest.raises(ValueError, match="dimension must be an integer"):
        gemini_embedding_dimensions("e:x")


def test_settings_require_key_for_gemini_default_providers() -> None:
    with pytest.raises(ValidationError, match="gemini_api_key is required"):
        _settings(llm_default_provider="gemini", feature_enable_llm=True)
    with pytest.raises(ValidationError, match="gemini_api_key is required"):
        _settings(embedding_default_provider="gemini", feature_enable_embeddings=True)
    loaded = _settings(llm_default_provider="gemini", gemini_api_key=_SECRET)
    assert loaded.gemini_api_key is not None
    assert _settings(
        llm_default_provider="gemini",
        feature_enable_llm=False,
        feature_enable_evaluations=False,
    )
    assert _settings(embedding_default_provider="gemini", feature_enable_embeddings=False)


def test_settings_check_gemini_embedding_model_and_dimension() -> None:
    base = {
        "embedding_default_provider": "gemini",
        "feature_enable_embeddings": True,
        "gemini_api_key": _SECRET,
    }
    with pytest.raises(ValidationError, match="must be listed in GEMINI_EMBEDDING_MODELS"):
        _settings(**base, gemini_embedding_model="other-embed")
    with pytest.raises(ValidationError, match="must equal qdrant_vector_size"):
        _settings(**base, qdrant_vector_size=1536)
    loaded = _settings(**base, qdrant_vector_size=3072)
    assert loaded.embedding_default_provider == "gemini"


def test_settings_reject_model_name_with_whitespace() -> None:
    with pytest.raises(ValidationError):
        _settings(gemini_llm_model="gemini pro")


def test_register_gemini_records_chat_and_embedding_models() -> None:
    registry = ModelCapabilityRegistry()

    register_gemini(
        registry,
        chat_catalog="gemini-x:1048576",
        embedding_catalog="embed-x:768",
        embedding_max_input_tokens=2048,
    )

    chat = registry.require("gemini", "gemini-x")
    embed = registry.require("gemini", "embed-x")
    assert chat.context_window == 1048576 and chat.supports_tool_calling is True
    assert embed.is_embedding_model is True and embed.is_chat_model is False
    assert embed.embedding_dimension == 768
    assert embed.max_input_tokens == 2048
    registry.assert_embedding_dimension("gemini", "embed-x", 768)
    assert registry.provider_capabilities("gemini").supports_embeddings is True
