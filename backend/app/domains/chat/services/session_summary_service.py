"""Rolling summary of a chat session for follow-up questions (1.2.0, R12-09).

One helper-model call folds the turns that left the recent window into the previous summary.
Both are untrusted text and sit inside a fresh context boundary. The result is cut to
``CHAT_HISTORY_SUMMARY_MAX_TOKENS``, provider-key-shaped tokens and inline credentials or
bearer tokens are masked (as chat messages are in the organisation export), and an empty
reply yields no summary. Logs carry error classes
only, never conversation text.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.core.secret_patterns import redact_inline_secrets, redact_provider_keys
from app.domains.ai.profile.schemas import ResolvedTaskProfile
from app.domains.ai.providers.protocols import ChatCompletionProvider, ChatCompletionRequest
from app.domains.chat.services.aux_llm import AuxCallUsage, resolve_aux_route, usage_from_response
from app.domains.chat.services.conversation_history import (
    HistoryTurn,
    format_turns,
    wrap_untrusted,
)
from app.domains.chat.services.prompt_cache import untrusted_completion_request
from app.domains.chat.services.token_count import truncate_to_tokens
from app.domains.chat.services.untrusted_context import new_context_boundary

logger = logging.getLogger("chat.session_summary")

SUMMARY_SYSTEM_MESSAGE = (
    "You keep a short running summary of a conversation between a user and an assistant "
    "about the user's documents. Update the previous summary with the new turns. Keep the "
    "topics, documents, names, numbers, and dates the user asked about and what the answers "
    "concluded; drop greetings and repetition. Add nothing that is not in the text. Write "
    "plain sentences and return only the summary."
)


@dataclass(frozen=True)
class SummaryResult:
    """The new summary (``None`` when none was produced) and the call's usage."""

    summary: str | None
    usage: AuxCallUsage | None = None


def build_summary_request(
    previous: str | None,
    turns: Sequence[HistoryTurn],
    *,
    model: str,
    boundary: str,
) -> ChatCompletionRequest:
    previous_text = (previous or "").strip() or "(none)"
    new_turns = format_turns(turns, max_chars=settings.chat_history_message_max_chars)
    prompt = (
        "Previous summary:\n"
        + wrap_untrusted(previous_text, boundary)
        + "\n\nNew turns:\n"
        + wrap_untrusted(new_turns, boundary)
    )
    return untrusted_completion_request(
        prompt=prompt,
        system_message=SUMMARY_SYSTEM_MESSAGE,
        boundary=boundary,
        model=model,
        json_mode=False,
        max_tokens=settings.chat_history_summary_max_tokens,
    )


def finalize_summary(text: str) -> str | None:
    """Cap, mask, and normalise a model summary; ``None`` when nothing is left."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return None
    capped = truncate_to_tokens(cleaned, settings.chat_history_summary_max_tokens)
    return redact_inline_secrets(redact_provider_keys(capped))


class SessionSummaryService:
    def _resolve_provider(self, provider_key: str | None) -> ChatCompletionProvider:
        from app.domains.ai.providers.factory import default_provider_factory

        return default_provider_factory.get_chat_provider(provider_key)

    async def summarize(
        self,
        previous: str | None,
        turns: Sequence[HistoryTurn],
        *,
        resolved_profile: ResolvedTaskProfile | None = None,
    ) -> SummaryResult:
        """Fold ``turns`` into ``previous``; never raises."""
        if not turns:
            return SummaryResult(summary=None)
        route = resolve_aux_route(resolved_profile)
        usage: AuxCallUsage | None = None
        try:
            provider = self._resolve_provider(route.provider_key)
            request = build_summary_request(
                previous, turns, model=route.model_name, boundary=new_context_boundary()
            )
            with llm_task("history_summary"):
                response = await provider.complete(request)
            usage = usage_from_response(route, response)
            return SummaryResult(summary=finalize_summary(response.content or ""), usage=usage)
        except Exception as exc:
            logger.warning("session_summary failed error=%s", exc.__class__.__name__)
            return SummaryResult(summary=None, usage=usage)
