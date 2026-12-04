"""Condense a follow-up question into a standalone question (1.2.0, R12-09).

``CHAT_HISTORY_MODE=condense`` runs this before retrieval for a question asked in a session
with earlier turns:

1. No history: the question is used as it is (``no_history``).
2. Deterministic pass: without a pronoun, follow-up phrase, or ellipsis
   (``follow_up_detection``) the question is kept unchanged (``unchanged``), no model call.
3. Otherwise one helper-model call rewrites it from the session summary and the recent turns
   (``model``). The history sits inside the request's context boundary as untrusted text;
   the output is a JSON object with the standalone question only.

The result falls back to the original question (``fallback``) when the call fails, the
output is not a valid question, or the standalone question trips the prompt-injection guard
(history could try to smuggle instructions into the question, which reaches the answer
prompt outside the boundary). Logs carry reason codes and error classes only.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.core.safety_guardrails import PromptInjectionGuard
from app.domains.ai.profile.schemas import ResolvedTaskProfile
from app.domains.ai.providers.protocols import ChatCompletionProvider, ChatCompletionRequest
from app.domains.chat.services.aux_llm import AuxCallUsage, resolve_aux_route, usage_from_response
from app.domains.chat.services.conversation_history import ConversationHistory, history_blocks
from app.domains.chat.services.follow_up_detection import check_follow_up
from app.domains.chat.services.prompt_cache import untrusted_completion_request
from app.domains.chat.services.untrusted_context import neutralise_markers

logger = logging.getLogger("chat.question_condense")

CondenseMethod = Literal["no_history", "unchanged", "model", "fallback"]
FallbackReason = Literal["error", "invalid_output", "injection"]

MAX_STANDALONE_QUESTION_CHARS = 1000

CONDENSE_SYSTEM_MESSAGE = (
    "You rewrite a follow-up question from a conversation about the user's documents into "
    "one standalone question.\n"
    "Rules:\n"
    "- Resolve pronouns and omitted subjects only from the conversation.\n"
    "- Keep the user's intent and language; do not answer the question.\n"
    "- Do not add facts, names, numbers, or document references the follow-up does not need.\n"
    "- If the question is already standalone, return it unchanged.\n"
    'Return only a JSON object: {"question": "<standalone question>"}'
)


@dataclass(frozen=True)
class CondenseResult:
    """The question retrieval and the answer use, and how it was obtained (no history)."""

    question: str
    method: CondenseMethod
    # The follow-up reason for ``model``; the fallback reason for ``fallback``.
    reason: str | None = None
    changed: bool = False
    usage: AuxCallUsage | None = None
    latency_ms: int = 0


def build_condense_request(
    question: str,
    history: ConversationHistory,
    *,
    boundary: str,
    model: str,
) -> ChatCompletionRequest:
    """The condense request: history wrapped in ``boundary``, then the follow-up question."""
    blocks = history_blocks(
        history, boundary=boundary, max_chars=settings.chat_history_message_max_chars
    )
    prompt = f"{blocks}\n\nFollow-up question: {neutralise_markers(question.strip())}"
    return untrusted_completion_request(
        prompt=prompt,
        system_message=CONDENSE_SYSTEM_MESSAGE,
        boundary=boundary,
        model=model,
        json_mode=True,
        max_tokens=settings.chat_history_condense_max_output_tokens,
    )


def parse_condense_output(raw: str) -> str | None:
    """The standalone question of a reply, or ``None`` when the reply is not valid."""
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        payload = json.loads(raw[start : end + 1])
    except ValueError:
        return None
    value = payload.get("question") if isinstance(payload, dict) else None
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    if not value or len(value) > MAX_STANDALONE_QUESTION_CHARS:
        return None
    return value


class QuestionCondenseService:
    def __init__(self, injection_guard: PromptInjectionGuard | None = None) -> None:
        self._guard = injection_guard or PromptInjectionGuard()

    def _resolve_provider(self, provider_key: str | None) -> ChatCompletionProvider:
        from app.domains.ai.providers.factory import default_provider_factory

        return default_provider_factory.get_chat_provider(provider_key)

    async def condense(
        self,
        question: str,
        history: ConversationHistory,
        *,
        boundary: str,
        resolved_profile: ResolvedTaskProfile | None = None,
    ) -> CondenseResult:
        """Return the question to retrieve and answer with; never raises."""
        if history.empty:
            return CondenseResult(question=question, method="no_history")
        check = check_follow_up(question)
        if not check.needs_model:
            return CondenseResult(question=question, method="unchanged")
        route = resolve_aux_route(resolved_profile)
        usage: AuxCallUsage | None = None
        started = perf_counter()
        try:
            provider = self._resolve_provider(route.provider_key)
            request = build_condense_request(
                question, history, boundary=boundary, model=route.model_name
            )
            with llm_task("condense"):
                response = await provider.complete(request)
            usage = usage_from_response(route, response)
            standalone = parse_condense_output(response.content or "")
        except Exception as exc:
            logger.warning("question_condense failed error=%s", exc.__class__.__name__)
            return self._fallback(question, "error", usage)
        if standalone is None:
            return self._fallback(question, "invalid_output", usage)
        guard = self._guard.evaluate_request(objective="", question=standalone, document_query=None)
        if guard.blocked:
            return self._fallback(question, "injection", usage)
        return CondenseResult(
            question=standalone,
            method="model",
            reason=check.reason,
            changed=standalone != " ".join(question.split()),
            usage=usage,
            latency_ms=int((perf_counter() - started) * 1000),
        )

    @staticmethod
    def _fallback(
        question: str, reason: FallbackReason, usage: AuxCallUsage | None
    ) -> CondenseResult:
        return CondenseResult(question=question, method="fallback", reason=reason, usage=usage)
