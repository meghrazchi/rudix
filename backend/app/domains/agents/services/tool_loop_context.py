"""What a ``tool_loop`` run sends of its history, and where it may be cached.

- ``model_view`` (``AGENT_LEAN_TOOL_RESULTS_ENABLED``): the tool result without what the
  model has no use for. Every later call of the run sends each result again, so a debug block
  costs its tokens once per remaining step. The stored step, the run's evidence, and the
  memoized result's meaning are unchanged: they are taken from the whole output first.
- ``history_cache_hint`` (``AGENT_HISTORY_CACHE_HINT_ENABLED``): a prompt-cache breakpoint at
  the end of the part of the history the next call repeats unchanged. Compaction rewrites the
  oldest whole tool result at each step once a run has more than
  ``AGENT_HISTORY_KEEP_RECENT_RESULTS``; a breakpoint after it would pay for cache writes
  nobody reads. Providers with automatic prefix caching ignore the hint.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.core.config import settings
from app.core.token_profile import token_int
from app.domains.ai.providers.protocols import CacheHint, ChatMessage

# Diagnostics of the retrieval and answer services: tokens spent, model names, latencies.
_DIAGNOSTIC_KEYS = frozenset({"debug"})
# The score's derivation; the score and category stay.
_CONFIDENCE_KEYS = frozenset({"score", "category"})


def model_view(output: dict[str, Any]) -> dict[str, Any]:
    """``output`` without diagnostics and ``null`` fields. IDs, texts, paging, scores, and
    empty lists (a meaningful "nothing found") stay."""
    view: dict[str, Any] = {}
    for key, value in output.items():
        if key in _DIAGNOSTIC_KEYS or value is None:
            continue
        if key == "confidence" and isinstance(value, dict):
            view[key] = {k: v for k, v in value.items() if k in _CONFIDENCE_KEYS}
            continue
        view[key] = _without_nulls(value)
    return view


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _without_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_without_nulls(item) for item in value]
    return value


def history_cache_hint(messages: Sequence[ChatMessage], *, keep_recent: int) -> CacheHint | None:
    """The breakpoint of a call that sends ``messages``; ``None`` when nothing after the
    system message is certain to be repeated by the next call."""
    if keep_recent <= 0 or not messages:
        return None
    results = [index for index, message in enumerate(messages) if message.role == "tool"]
    # The next call has at least one more result, so it compacts this one.
    rewritten_next = len(results) - keep_recent
    end = results[rewritten_next] - 1 if rewritten_next >= 0 else len(messages) - 1
    return CacheHint(target="message", message_index=end)


def loop_cache_hints(
    messages: Sequence[ChatMessage], *, last_call: bool = False
) -> list[CacheHint]:
    """Where one call of the loop may be cached: the system message, then its history.

    ``last_call``: the step budget allows no further call, so nothing would read the history
    again. A run that ends because the model asks for no more tools cannot be known here: its
    last call writes a cache entry nobody reads (cost in TOKEN_EFFICIENCY_PLAN.md)."""
    hints = [CacheHint(target="system")]
    if settings.agent_history_cache_hint_enabled and not last_call:
        keep_recent = token_int("agent_history_keep_recent_results")
        history = history_cache_hint(messages, keep_recent=keep_recent)
        hints += [history] if history is not None else []
    return hints
