"""Conversation history handed to the condense and summary prompts (1.2.0, R12-09).

History is untrusted input: earlier answers repeat document text, and earlier questions are
free text. Every block is neutralised and wrapped in context boundary markers before it
reaches a prompt, and each message is cut to ``CHAT_HISTORY_MESSAGE_MAX_CHARS``. Only the
message text is carried: earlier citations are never reused, so a follow-up is answered from
a fresh retrieval.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.domains.chat.services.untrusted_context import neutralise_markers, wrap_context


@dataclass(frozen=True)
class HistoryTurn:
    """One earlier question and its answer (the answer may be empty)."""

    question: str
    answer: str = ""


@dataclass(frozen=True)
class ConversationHistory:
    """The session summary and the most recent turns, oldest first."""

    turns: tuple[HistoryTurn, ...] = ()
    summary: str | None = None
    # Earlier questions in the session (the recent turns included).
    prior_turn_count: int = 0

    @property
    def empty(self) -> bool:
        return not self.turns and not (self.summary or "").strip()


def clip(text: str, max_chars: int) -> str:
    """``text`` cut to ``max_chars`` characters, marked when cut."""
    text = text.strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def format_turns(turns: Sequence[HistoryTurn], *, max_chars: int) -> str:
    lines: list[str] = []
    for turn in turns:
        lines.append(f"User: {clip(turn.question, max_chars)}")
        if turn.answer.strip():
            lines.append(f"Assistant: {clip(turn.answer, max_chars)}")
    return "\n".join(lines)


def wrap_untrusted(text: str, boundary: str) -> str:
    """One neutralised block between the boundary markers."""
    return wrap_context(neutralise_markers(text), boundary)


def history_blocks(history: ConversationHistory, *, boundary: str, max_chars: int) -> str:
    """The summary and the recent turns as wrapped blocks, each under a plain heading."""
    parts: list[str] = []
    summary = (history.summary or "").strip()
    if summary:
        parts.append("Conversation summary:\n" + wrap_untrusted(summary, boundary))
    if history.turns:
        turns = format_turns(history.turns, max_chars=max_chars)
        parts.append("Recent turns:\n" + wrap_untrusted(turns, boundary))
    return "\n\n".join(parts)
