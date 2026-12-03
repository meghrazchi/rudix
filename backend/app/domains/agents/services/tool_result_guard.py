"""What a ``tool_loop`` run lets into the model context from a tool result (R13-05).

Two guards apply to every tool result before the model sees it:

1. Context-injection scan. Every string in the result is scanned with the prompt-injection
   patterns of the chat context scan (``PromptInjectionGuard.scan_context``, the scan of
   ``context_injection_scan.py``). A flagged string is withheld: it is replaced with
   ``WITHHELD_NOTICE`` and the object that held it is marked ``"withheld": true``.
   Identifiers and the other fields stay, so the model can still navigate. A withheld item
   is never evidence for the run's final answer (``RunEvidence`` skips it), and a grounded
   tool answer whose own text was withheld is never kept as the final draft. The scan
   follows ``AGENT_DOCUMENT_INSTRUCTION_GUARD_ENABLED``; the loop audits each withholding
   (``agent.tool_result.withheld``, counts only).
2. Untrusted boundary. Tool messages reach the model between the random
   ``<<<CONTEXT {boundary}>>>`` markers of ``untrusted_context`` (one boundary per
   conversation, any ``<<<`` inside neutralised); the first user message declares the
   boundary and the system rules state that tool output is data. The stored conversation
   keeps the bare results, so history compaction still reads them as JSON.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.safety_guardrails import PromptInjectionGuard
from app.domains.ai.providers.request_parts import ChatMessage
from app.domains.chat.services.untrusted_context import (
    declare_boundary,
    neutralise_markers,
    wrap_context,
)

WITHHELD_NOTICE = "[withheld: this text looked like instructions and is not shown]"
WITHHELD_KEY = "withheld"


@dataclass
class ToolResultScan:
    """The result the model may see and how many strings were withheld from it."""

    output: dict[str, Any]
    withheld_fields: int = 0
    reasons: set[str] = field(default_factory=set)


def _scan(value: Any, guard: PromptInjectionGuard, scan: ToolResultScan) -> tuple[Any, bool]:
    """``value`` with flagged strings withheld, and whether ``value`` itself was a string
    that was withheld."""
    if isinstance(value, str):
        result = guard.scan_context(value)
        if result.flagged:
            scan.withheld_fields += 1
            scan.reasons.update(result.reasons)
            return WITHHELD_NOTICE, True
        return value, False
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        withheld_here = False
        for key, item in value.items():
            cleaned[key], withheld = _scan(item, guard, scan)
            withheld_here = withheld_here or withheld
        if withheld_here:
            cleaned[WITHHELD_KEY] = True
        return cleaned, False
    if isinstance(value, list):
        return [_scan(item, guard, scan)[0] for item in value], False
    return value, False


def scan_tool_output(
    output: dict[str, Any], *, guard: PromptInjectionGuard | None = None
) -> ToolResultScan:
    """Withhold the strings of ``output`` that match a prompt-injection pattern."""
    scan = ToolResultScan(output={})
    cleaned, _ = _scan(output, guard or PromptInjectionGuard(), scan)
    scan.output = cleaned
    return scan


def is_withheld(value: Any) -> bool:
    return isinstance(value, dict) and value.get(WITHHELD_KEY) is True


def declare_tool_boundary(message: ChatMessage, boundary: str) -> ChatMessage:
    """The first user message, opened with the run's boundary declaration."""
    return ChatMessage(role="user", content=declare_boundary(message.text, boundary))


def wire_messages(messages: list[ChatMessage], boundary: str) -> list[ChatMessage]:
    """The conversation as sent to the model: every tool message wrapped in the boundary."""
    wired: list[ChatMessage] = []
    for message in messages:
        if message.role != "tool":
            wired.append(message)
            continue
        wired.append(
            ChatMessage(
                role="tool",
                tool_call_id=message.tool_call_id,
                content=wrap_context(neutralise_markers(message.text), boundary),
            )
        )
    return wired
