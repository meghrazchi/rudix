from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from time import perf_counter
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.core.metrics import record_chat_answer_repair
from app.domains.ai.pricing import estimate_cost
from app.domains.ai.providers.errors import (
    ProviderInternalError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.factory import default_chat_model_name
from app.domains.ai.providers.protocols import ChatCompletionProvider, ChatCompletionRequest
from app.domains.ai.providers.resilience import BreakerOpenError, as_resilient
from app.domains.chat.services.answer_output import (
    ParsedCitation,
    ParsedLLMOutput,
    answer_max_tokens,
    resolve_citation_refs,
)
from app.domains.chat.services.answer_repair import (
    ANSWER_RESPONSE_SCHEMA,
    OUTCOME_ERROR,
    OUTCOME_FAILED,
    OUTCOME_SUCCESS,
    STEP_DETERMINISTIC,
    STEP_REGENERATE,
    STEP_UTILITY,
    RepairRoute,
    looks_repairable,
    repair_enabled,
    repair_json_text,
    repair_model_enabled,
    repair_with_model,
    structured_output_enabled,
)
from app.domains.chat.services.answer_stream import (
    AnswerStream,
    ResetCallback,
    StreamProgress,
    TextCallback,
)
from app.domains.chat.services.aux_llm import AuxCallUsage
from app.domains.chat.services.prompt_cache import cacheable_request
from app.rate_limit.concurrency import ProviderBusyError

if TYPE_CHECKING:
    from app.domains.ai.profile.schemas import ResolvedTaskProfile
    from app.domains.ai.providers.protocols import ChatCompletionResponse


class LLMServiceError(RuntimeError):
    """Base class for LLM service errors."""


class TransientLLMServiceError(LLMServiceError):
    """Retryable provider errors."""


class PermanentLLMServiceError(LLMServiceError):
    """Non-retryable provider errors."""


class ProviderBusyLLMServiceError(PermanentLLMServiceError):
    """The organisation's concurrent LLM call limit is reached (R05-06): no retry, no
    fallback; the chat transports answer ``provider_busy``."""


@dataclass(frozen=True)
class LLMAnswerResult:
    answer: str
    not_found: bool
    citations: list[ParsedCitation]
    model_name: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    approximate_cost_usd: Decimal
    latency_ms: int
    retry_count: int
    used_fallback_parser: bool
    provider_key: str = "openai"
    fallback_used: bool = False
    fallback_from: str | None = None
    fallback_to: str | None = None
    fallback_reason: str | None = None
    # True when the provider stream reported no usage and the tokens are estimates (R05-03).
    usage_estimated: bool = False
    cached_prompt_tokens: int = 0
    # R12-04: prompt tokens written to the provider cache (Anthropic; 0 elsewhere).
    cache_write_tokens: int = 0
    # R12-06: helper-model calls that repaired a malformed answer (empty without one).
    repair_usage: tuple[AuxCallUsage, ...] = ()


@dataclass(frozen=True)
class RepairSpec:
    """Where the model-repair step runs (R12-06); ``provider_key`` ``None`` keeps the
    service's default provider."""

    provider_key: str | None
    model_name: str
    task_type: str | None = None


_TRANSIENT_PROVIDER_ERRORS = (
    ProviderTimeoutError,
    ProviderQuotaExceededError,
    ProviderUnavailableError,
    ProviderInternalError,
)

# Rough chars-per-token estimate used for context-window budget checks.
_CHARS_PER_TOKEN = 4
# Reserve 15 % of the context window for the model's completion.
_CONTEXT_WINDOW_PROMPT_BUDGET = 0.85


@dataclass
class _RepairState:
    """The model-repair step of one answer call: its route is resolved on first use and
    its usage collected for the ledger."""

    spec: RepairSpec
    route: RepairRoute | None = None


class LLMService:
    async def _repair_output(
        self, raw_text: str, repair: _RepairState | None
    ) -> ParsedLLMOutput | None:
        """Steps 1 and 2 of the repair ladder (R12-06); ``None`` sends the caller on to the
        full regeneration. Disabled (``CHAT_ANSWER_REPAIR_ENABLED``) it does nothing."""
        if not repair_enabled():
            return None
        repaired = repair_json_text(raw_text)
        if repaired is not None:
            record_chat_answer_repair(STEP_DETERMINISTIC, OUTCOME_SUCCESS)
            return repaired
        record_chat_answer_repair(STEP_DETERMINISTIC, OUTCOME_FAILED)
        if repair is None or not repair_model_enabled() or not looks_repairable(raw_text):
            return None
        if repair.route is None:
            try:
                repair.route = self._repair_route(repair.spec)
            except Exception:
                record_chat_answer_repair(STEP_UTILITY, OUTCOME_ERROR)
                return None
        return await repair_with_model(repair.route, raw_text)

    def _repair_state(self, profile: ResolvedTaskProfile | None) -> _RepairState | None:
        """The model-repair route: the helper profile, else the answer's profile, else the
        service defaults. ``None`` while the model step is disabled."""
        if not repair_model_enabled():
            return None
        if profile is None:
            return _RepairState(RepairSpec(None, self.model_name))
        return _RepairState(
            RepairSpec(profile.provider_type, profile.base_model, profile.task_type.value)
        )

    @staticmethod
    def _repair_usage(repair: _RepairState | None) -> tuple[AuxCallUsage, ...]:
        if repair is None or repair.route is None:
            return ()
        return tuple(repair.route.usage)

    def _repair_route(self, spec: RepairSpec) -> RepairRoute:
        key = spec.provider_key or settings.llm_default_provider
        return RepairRoute(
            provider=as_resilient(self._resolve_provider(spec.provider_key), key),
            provider_key=key,
            model_name=spec.model_name,
            task_type=spec.task_type,
        )

    def _honour_retry_after(self, exc: Exception, backoff: float) -> float:
        """The provider's ``Retry-After`` (rate limit, overload; R11-05) when it is longer
        than the computed backoff, capped at ``retry_max_seconds``."""
        retry_after = getattr(exc, "retry_after_seconds", None)
        if isinstance(retry_after, int | float) and retry_after > backoff:
            return min(float(retry_after), self.retry_max_seconds)
        return backoff

    def __init__(
        self,
        *,
        model_name: str | None = None,
        retry_max_attempts: int | None = None,
        retry_base_seconds: float | None = None,
        retry_max_seconds: float | None = None,
        input_cost_per_million_tokens_usd: float | None = None,
        output_cost_per_million_tokens_usd: float | None = None,
        max_answer_chars: int = 8000,
        provider: ChatCompletionProvider | None = None,
    ) -> None:
        self.model_name = (model_name or default_chat_model_name()).strip()
        self.retry_max_attempts = retry_max_attempts or settings.llm_retry_max_attempts
        self.retry_base_seconds = retry_base_seconds or settings.llm_retry_base_seconds
        self.retry_max_seconds = retry_max_seconds or settings.llm_retry_max_seconds
        # R11-10: without explicit rates, costs come from the price catalogue (``pricing``).
        self._explicit_rates = (
            input_cost_per_million_tokens_usd is not None
            or output_cost_per_million_tokens_usd is not None
        )
        self.input_cost_per_million_tokens_usd = (
            input_cost_per_million_tokens_usd
            if input_cost_per_million_tokens_usd is not None
            else settings.openai_llm_input_cost_per_million_tokens_usd
        )
        self.output_cost_per_million_tokens_usd = (
            output_cost_per_million_tokens_usd
            if output_cost_per_million_tokens_usd is not None
            else settings.openai_llm_output_cost_per_million_tokens_usd
        )
        self.max_answer_chars = max_answer_chars
        self._provider = provider

    def _resolve_provider(self, provider_key: str | None = None) -> ChatCompletionProvider:
        if self._provider is not None:
            # R05-06: an injected provider gets the breaker too (never wrapped twice).
            return as_resilient(  # type: ignore[no-any-return]
                self._provider, provider_key or settings.llm_default_provider
            )
        from app.domains.ai.providers.factory import default_provider_factory

        return default_provider_factory.get_chat_provider(provider_key)

    @staticmethod
    def _parse_strict_output(raw_text: str) -> ParsedLLMOutput:
        payload = json.loads(raw_text)
        return ParsedLLMOutput.model_validate(payload)

    @staticmethod
    def _parse_fallback_output(raw_text: str) -> ParsedLLMOutput:
        start = raw_text.find("{")
        end = raw_text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("No JSON object found in model output")
        payload = json.loads(raw_text[start : end + 1])
        return ParsedLLMOutput.model_validate(payload)

    def _estimate_cost(
        self,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        provider_key: str | None = None,
        model: str | None = None,
        cached_prompt_tokens: int = 0,
        cost_metadata: Mapping[str, Any] | None = None,
    ) -> Decimal:
        if not self._explicit_rates:
            return estimate_cost(
                provider_key or settings.llm_default_provider,
                model or self.model_name,
                input_tokens=prompt_tokens,
                output_tokens=completion_tokens,
                cached_input_tokens=cached_prompt_tokens,
                cost_metadata=cost_metadata,
            )
        input_cost = (Decimal(prompt_tokens) / Decimal(1_000_000)) * Decimal(
            str(self.input_cost_per_million_tokens_usd)
        )
        output_cost = (Decimal(completion_tokens) / Decimal(1_000_000)) * Decimal(
            str(self.output_cost_per_million_tokens_usd)
        )
        return input_cost + output_cost

    @staticmethod
    def _apply_context_window(
        prompt: str, context_window: int | None, *, reserved_chars: int = 0
    ) -> str:
        """Truncate prompt to fit within the model's context-window budget; a cacheable
        system message (R12-04) takes ``reserved_chars`` of that budget."""
        if context_window is None:
            return prompt
        max_chars = int(context_window * _CONTEXT_WINDOW_PROMPT_BUDGET * _CHARS_PER_TOKEN)
        max_chars = max(0, max_chars - reserved_chars)
        if len(prompt) <= max_chars:
            return prompt
        return prompt[:max_chars]

    @staticmethod
    def _request(
        *,
        prompt: str,
        model_name: str,
        json_mode: bool,
        system_message: str | None,
        prompt_cache_key: str | None,
        max_tokens: int | None = None,
        structured: bool = False,
    ) -> ChatCompletionRequest:
        """Legacy request without ``system_message``; else the cache layout (R12-04): the
        static system message is a cache breakpoint and carries the routing key."""
        if system_message is None:
            return ChatCompletionRequest(
                prompt=prompt,
                model=model_name,
                temperature=0.0,
                json_mode=json_mode,
                max_tokens=max_tokens,
                response_schema=ANSWER_RESPONSE_SCHEMA if structured else None,
            )
        return cacheable_request(
            prompt=prompt,
            system_message=system_message,
            model=model_name,
            json_mode=json_mode,
            max_tokens=max_tokens,
            cache_key=prompt_cache_key,
            response_schema=ANSWER_RESPONSE_SCHEMA if structured else None,
        )

    async def _run_with_retry(
        self,
        *,
        prompt: str,
        provider: ChatCompletionProvider,
        model_name: str,
        max_attempts: int,
        stream: AnswerStream | None = None,
        system_message: str | None = None,
        prompt_cache_key: str | None = None,
        max_tokens: int | None = None,
        repair: _RepairState | None = None,
    ) -> tuple[ChatCompletionResponse, ParsedLLMOutput, bool, int]:
        """Run a completion with retry loop.

        Returns (raw_response, parsed_output, used_fallback_parser, retry_count).
        Raises TransientLLMServiceError when all retries are exhausted.
        Raises PermanentLLMServiceError for non-retryable failures.
        """
        supports_json_mode = True
        structured = structured_output_enabled()
        regen_pending = False
        retries = 0

        attempt = 1
        first_call = True
        while attempt <= max_attempts:
            if stream is not None and not first_call:
                await stream.reset("retry")
            first_call = False
            request = self._request(
                prompt=prompt,
                model_name=model_name,
                json_mode=supports_json_mode,
                system_message=system_message,
                prompt_cache_key=prompt_cache_key,
                max_tokens=max_tokens,
                structured=structured,
            )
            try:
                if stream is not None:
                    response = await stream.call(provider, request)
                else:
                    response = await provider.complete(request)
            except UnsupportedCapabilityError:
                if structured:
                    structured = False
                    continue
                if supports_json_mode:
                    supports_json_mode = False
                    continue
                raise PermanentLLMServiceError(
                    "LLM does not support JSON mode and fallback failed"
                ) from None
            except BreakerOpenError as exc:
                # R05-06: no retry and no backoff; the caller goes to the fallback provider.
                raise TransientLLMServiceError("LLM provider circuit breaker is open") from exc
            except ProviderBusyError as exc:
                raise ProviderBusyLLMServiceError("LLM organisation concurrency limit") from exc
            except _TRANSIENT_PROVIDER_ERRORS as exc:
                if attempt >= max_attempts:
                    raise TransientLLMServiceError("LLM request failed after retries") from exc
                retries += 1
                backoff = min(
                    self.retry_base_seconds * (2 ** (attempt - 1)), self.retry_max_seconds
                )
                await asyncio.sleep(self._honour_retry_after(exc, backoff))
                attempt += 1
                continue
            except Exception as exc:
                raise PermanentLLMServiceError("LLM request failed permanently") from exc

            raw_text = response.content
            if not raw_text:
                if attempt >= max_attempts:
                    raise PermanentLLMServiceError("LLM response contained no content")
                retries += 1
                backoff = min(
                    self.retry_base_seconds * (2 ** (attempt - 1)), self.retry_max_seconds
                )
                await asyncio.sleep(backoff)
                attempt += 1
                continue

            used_fallback_parser = False
            try:
                parsed = self._parse_strict_output(raw_text)
                if regen_pending:
                    record_chat_answer_repair(STEP_REGENERATE, OUTCOME_SUCCESS)
            except (json.JSONDecodeError, ValidationError):
                if regen_pending:
                    record_chat_answer_repair(STEP_REGENERATE, OUTCOME_FAILED)
                    regen_pending = False
                repaired = await self._repair_output(raw_text, repair)
                if repaired is not None:
                    return response, repaired, True, retries
                if attempt < max_attempts:
                    regen_pending = repair_enabled()
                    retries += 1
                    backoff = min(
                        self.retry_base_seconds * (2 ** (attempt - 1)), self.retry_max_seconds
                    )
                    await asyncio.sleep(backoff)
                    attempt += 1
                    continue
                try:
                    parsed = self._parse_fallback_output(raw_text)
                    used_fallback_parser = True
                except (ValueError, json.JSONDecodeError, ValidationError):
                    parsed = ParsedLLMOutput(answer="", not_found=True, citations=[])
                    used_fallback_parser = True

            return response, parsed, used_fallback_parser, retries

        raise TransientLLMServiceError("LLM request failed after retries")

    def _normalise_answer(self, parsed: ParsedLLMOutput) -> tuple[str, bool, list[ParsedCitation]]:
        answer = parsed.answer.replace("\x00", "").strip()
        if len(answer) > self.max_answer_chars:
            answer = answer[: self.max_answer_chars].strip()
        if not answer:
            return "", True, []
        return answer, parsed.not_found, parsed.citations

    def _build_result(
        self,
        *,
        response: ChatCompletionResponse,
        parsed: ParsedLLMOutput,
        used_fallback_parser: bool,
        retry_count: int,
        started: float,
        provider_key: str,
        fallback_used: bool = False,
        fallback_from: str | None = None,
        fallback_to: str | None = None,
        fallback_reason: str | None = None,
        cost_metadata: Mapping[str, Any] | None = None,
        citation_refs: Mapping[str, ParsedCitation] | None = None,
        repair_usage: tuple[AuxCallUsage, ...] = (),
    ) -> LLMAnswerResult:
        answer, not_found, citations = self._normalise_answer(parsed)
        if citation_refs is not None:
            citations = resolve_citation_refs(citations, citation_refs)
        return LLMAnswerResult(
            answer=answer,
            not_found=not_found,
            citations=citations,
            model_name=response.model,
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
            total_tokens=response.total_tokens,
            approximate_cost_usd=self._estimate_cost(
                prompt_tokens=response.prompt_tokens,
                completion_tokens=response.completion_tokens,
                provider_key=provider_key,
                model=response.model,
                cached_prompt_tokens=response.cached_prompt_tokens,
                cost_metadata=cost_metadata,
            ),
            latency_ms=int((perf_counter() - started) * 1000),
            retry_count=retry_count,
            used_fallback_parser=used_fallback_parser,
            provider_key=provider_key,
            fallback_used=fallback_used,
            fallback_from=fallback_from,
            fallback_to=fallback_to,
            fallback_reason=fallback_reason,
            usage_estimated=response.usage_estimated,
            cached_prompt_tokens=response.cached_prompt_tokens,
            cache_write_tokens=response.cache_write_tokens,
            repair_usage=repair_usage,
        )

    async def generate_answer(
        self,
        *,
        prompt: str,
        resolved_profile: ResolvedTaskProfile | None = None,
        system_message: str | None = None,
        prompt_cache_key: str | None = None,
        citation_refs: Mapping[str, ParsedCitation] | None = None,
        repair_profile: ResolvedTaskProfile | None = None,
    ) -> LLMAnswerResult:
        """``system_message`` set sends the cache layout (R12-04): that static message is a
        cache breakpoint and ``prompt`` holds the per-request part. ``citation_refs`` (R12-05,
        lean prompt) joins the full citations back onto the model's short references."""
        return await self._answer(
            prompt=prompt,
            resolved_profile=resolved_profile,
            system_message=system_message,
            prompt_cache_key=prompt_cache_key,
            citation_refs=citation_refs,
            repair_profile=repair_profile,
        )

    async def stream_answer(
        self,
        *,
        prompt: str,
        resolved_profile: ResolvedTaskProfile | None = None,
        on_text: TextCallback,
        on_reset: ResetCallback | None = None,
        progress: StreamProgress | None = None,
        system_message: str | None = None,
        prompt_cache_key: str | None = None,
        citation_refs: Mapping[str, ParsedCitation] | None = None,
        repair_profile: ResolvedTaskProfile | None = None,
    ) -> LLMAnswerResult:
        """``generate_answer`` with the answer text streamed to ``on_text`` (R05-03).

        Same parsing, normalisation, retries, provider fallback, and cost. When a retry or
        the fallback provider starts after text was streamed, ``on_reset`` gets ``"retry"``
        or ``"fallback"``. Cancelling the caller closes the provider stream; ``progress``
        keeps every attempt for partial usage.
        """
        return await self._answer(
            prompt=prompt,
            resolved_profile=resolved_profile,
            stream=AnswerStream(
                on_text=on_text,
                on_reset=on_reset,
                progress=progress if progress is not None else StreamProgress(),
                provider_key="",
            ),
            system_message=system_message,
            prompt_cache_key=prompt_cache_key,
            citation_refs=citation_refs,
            repair_profile=repair_profile,
        )

    async def _answer(
        self,
        *,
        prompt: str,
        resolved_profile: ResolvedTaskProfile | None,
        stream: AnswerStream | None = None,
        system_message: str | None = None,
        prompt_cache_key: str | None = None,
        citation_refs: Mapping[str, ParsedCitation] | None = None,
        repair_profile: ResolvedTaskProfile | None = None,
    ) -> LLMAnswerResult:
        # R11-10: the calls are traced as this profile's task, costed at its rates.
        task_type = resolved_profile.task_type.value if resolved_profile is not None else None
        cost_metadata = resolved_profile.cost_metadata if resolved_profile is not None else None
        with llm_task(task_type, cost_metadata=cost_metadata):
            return await self._answer_in_task(
                prompt=prompt,
                resolved_profile=resolved_profile,
                stream=stream,
                system_message=system_message,
                prompt_cache_key=prompt_cache_key,
                citation_refs=citation_refs,
                repair_profile=repair_profile,
            )

    async def _answer_in_task(
        self,
        *,
        prompt: str,
        resolved_profile: ResolvedTaskProfile | None,
        stream: AnswerStream | None = None,
        system_message: str | None = None,
        prompt_cache_key: str | None = None,
        citation_refs: Mapping[str, ParsedCitation] | None = None,
        repair_profile: ResolvedTaskProfile | None = None,
    ) -> LLMAnswerResult:
        if not settings.feature_enable_llm:
            raise PermanentLLMServiceError("LLM feature is disabled")
        if not prompt.strip():
            raise PermanentLLMServiceError("prompt is required")

        # Determine routing from profile; fall back to instance-level defaults.
        if resolved_profile is not None:
            primary_provider_key = resolved_profile.provider_type
            primary_model = resolved_profile.base_model
            fallback_key: str | None = (
                resolved_profile.fallback_provider_key
                if settings.feature_enable_provider_fallback
                else None
            )
            effective_prompt = self._apply_context_window(
                prompt,
                resolved_profile.context_window,
                reserved_chars=len(system_message or ""),
            )
            primary_provider = as_resilient(
                self._resolve_provider(primary_provider_key), primary_provider_key
            )
        else:
            # No profile: honour the injected provider (self._provider) when present,
            # then fall back to factory default.
            primary_provider_key = settings.llm_default_provider
            primary_model = self.model_name
            fallback_key = None
            effective_prompt = prompt
            primary_provider = as_resilient(self._resolve_provider(None), primary_provider_key)

        started = perf_counter()
        max_tokens = answer_max_tokens(resolved_profile)
        repair = self._repair_state(repair_profile or resolved_profile)
        if stream is not None:
            stream.provider_key = primary_provider_key

        try:
            response, parsed, used_fallback_parser, retry_count = await self._run_with_retry(
                prompt=effective_prompt,
                provider=primary_provider,
                model_name=primary_model,
                max_attempts=self.retry_max_attempts,
                stream=stream,
                system_message=system_message,
                prompt_cache_key=prompt_cache_key,
                max_tokens=max_tokens,
                repair=repair,
            )
        except TransientLLMServiceError as primary_exc:
            if not fallback_key:
                raise

            fallback_reason = (
                type(primary_exc.__cause__).__name__
                if primary_exc.__cause__
                else type(primary_exc).__name__
            )
            fallback_provider = as_resilient(self._resolve_provider(fallback_key), fallback_key)

            # Use the fallback provider's configured model name when available.
            fb_model = getattr(fallback_provider, "_model_name", None) or primary_model
            if stream is not None:
                stream.provider_key = fallback_key
                await stream.reset("fallback")

            try:
                # Retry with original (untruncated) prompt: fallback likely has larger context.
                response, parsed, used_fallback_parser, retry_count = await self._run_with_retry(
                    prompt=prompt,
                    provider=fallback_provider,
                    model_name=fb_model,
                    max_attempts=self.retry_max_attempts,
                    stream=stream,
                    system_message=system_message,
                    prompt_cache_key=prompt_cache_key,
                    max_tokens=max_tokens,
                    repair=repair,
                )
            except ProviderBusyLLMServiceError:
                raise
            except (TransientLLMServiceError, PermanentLLMServiceError):
                raise TransientLLMServiceError(
                    "LLM request failed on primary and fallback provider"
                ) from primary_exc

            return self._build_result(
                response=response,
                parsed=parsed,
                used_fallback_parser=used_fallback_parser,
                retry_count=retry_count,
                started=started,
                provider_key=fallback_key,
                fallback_used=True,
                fallback_from=primary_provider_key,
                fallback_to=fallback_key,
                fallback_reason=fallback_reason,
                citation_refs=citation_refs,
                repair_usage=self._repair_usage(repair),
            )

        return self._build_result(
            response=response,
            parsed=parsed,
            used_fallback_parser=used_fallback_parser,
            retry_count=retry_count,
            started=started,
            provider_key=primary_provider_key,
            cost_metadata=resolved_profile.cost_metadata if resolved_profile is not None else None,
            citation_refs=citation_refs,
            repair_usage=self._repair_usage(repair),
        )
