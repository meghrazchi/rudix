"""Verify an organization key with one minimal provider call (1.1.0, R11-09).

Each provider is asked for one page of its model list (no tokens are generated, nothing from
the organization is sent), with ``MODEL_CREDENTIAL_VERIFY_TIMEOUT_SECONDS`` and no SDK
retries. A failure is reduced to a safe reason code; the provider's message, which may quote
the key, is never returned or logged.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.ai.providers.errors import (
    ProviderError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

logger = get_logger("model_provider.credential_verifier")

ProbeCall = Callable[[str, str | None, float], Awaitable[None]]
Translator = Callable[[Exception], Exception]


@dataclass(frozen=True)
class VerificationResult:
    ok: bool
    reason: str | None = None


async def _probe_openai(api_key: str, base_url: str | None, timeout: float) -> None:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)
    try:
        await client.models.list()
    finally:
        await client.close()


async def _probe_anthropic(api_key: str, base_url: str | None, timeout: float) -> None:
    from anthropic import AsyncAnthropic

    client = AsyncAnthropic(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)
    try:
        await client.models.list(limit=1)
    finally:
        await client.close()


async def _probe_gemini(api_key: str, base_url: str | None, timeout: float) -> None:
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        vertexai=False,
        http_options=types.HttpOptions(
            base_url=base_url or str(settings.gemini_base_url),
            timeout=int(timeout * 1000),
        ),
    )
    try:
        await client.aio.models.list(config={"page_size": 1})
    finally:
        await client.aio.aclose()


async def _probe_rerank(api_key: str, base_url: str | None, timeout: float) -> None:
    """One rerank of a fixed word (R12-03): nothing from the organization is sent.

    The probe names ``RERANK_API_MODEL``. When the platform leaves it empty, an endpoint that
    needs a model refuses the body (400/422) after accepting the key; the key then counts as
    verified, since the organization's rerank profile names the model at call time. A
    rejected key (401/403) still fails.
    """
    from app.domains.ai.providers.errors import UnsupportedCapabilityError
    from app.domains.ai.providers.protocols import RerankRequest
    from app.domains.ai.providers.rerank.http_adapter import (
        HttpRerankProvider,
        RerankRequestRejectedError,
    )

    url = base_url or (str(settings.rerank_api_url) if settings.rerank_api_url else None)
    if url is None:
        raise UnsupportedCapabilityError("rerank endpoint is not configured")
    provider = HttpRerankProvider(
        url=url,
        model_name=settings.rerank_api_model,
        api_key=api_key,
        timeout_seconds=timeout,
        style="cohere",
    )
    try:
        await provider.rerank(RerankRequest(query="ping", documents=["ping"]))
    except RerankRequestRejectedError:
        if settings.rerank_api_model:
            raise


def _translate_rerank(exc: Exception) -> Exception:
    # The adapter raises provider errors itself; anything else is a provider error.
    return exc


def _translate_openai(exc: Exception) -> Exception:
    from app.domains.ai.providers.openai.adapter import _translate_chat_error

    return _translate_chat_error(exc)


def _translate_anthropic(exc: Exception) -> Exception:
    from app.domains.ai.providers.anthropic.error_mapping import translate_error

    return translate_error(exc)


def _translate_gemini(exc: Exception) -> Exception:
    from app.domains.ai.providers.gemini.error_mapping import translate_error

    return translate_error(exc)


PROBES: dict[str, tuple[ProbeCall, Translator]] = {
    "openai": (_probe_openai, _translate_openai),
    "anthropic": (_probe_anthropic, _translate_anthropic),
    "gemini": (_probe_gemini, _translate_gemini),
    "rerank": (_probe_rerank, _translate_rerank),
}


def reason_for(error: Exception) -> str:
    """The safe reason code of a translated provider error."""
    # 401 and 403 (incl. Gemini's API_KEY_INVALID and blocked-service answers): this key
    # cannot list models, so it cannot serve the organization's calls either.
    if isinstance(error, ProviderPolicyBlockedError):
        return "invalid_key"
    if isinstance(error, ProviderQuotaExceededError):
        return "insufficient_quota"
    if isinstance(error, ProviderTimeoutError | ProviderUnavailableError | TimeoutError):
        return "network"
    return "provider_error"


async def verify_key(provider: str, api_key: str, base_url: str | None) -> VerificationResult:
    """Whether ``api_key`` works for ``provider``; never raises for provider failures."""
    probe, translate = PROBES[provider]
    timeout = settings.model_credential_verify_timeout_seconds
    try:
        # The SDK timeout bounds each request; this bounds the whole probe.
        await asyncio.wait_for(probe(api_key, base_url, timeout), timeout=timeout + 1.0)
    except TimeoutError as exc:
        error: Exception = exc
    except Exception as exc:
        error = exc if isinstance(exc, ProviderError) else translate(exc)
    else:
        return VerificationResult(ok=True)
    reason = reason_for(error)
    logger.info(
        "model_credential.verification_failed",
        provider=provider,
        reason=reason,
        error_type=type(error).__name__,
    )
    return VerificationResult(ok=False, reason=reason)
