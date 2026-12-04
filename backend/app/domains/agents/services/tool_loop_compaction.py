"""History compaction for ``tool_loop`` runs (R13-03).

Older tool results are replaced by a deterministic summary so the model context stays small
over many steps. The summary keeps what later steps need: the scalar fields of the result,
the number of items in each list, and every identifier (chunk, document, and citation IDs),
so the model can still cite or re-read them. Free text (passages, previews, answers) is
dropped; the model can fetch it again by ID. The most recent results stay untouched.

Compaction is local to the model context. The run's grounded output and the stored steps
are not changed, and a compacted message is never compacted again.
"""

from __future__ import annotations

import json
from typing import Any

from app.domains.ai.providers.request_parts import ChatMessage

COMPACTED_KEY = "compacted"
_ID_KEYS = frozenset({"chunk_id", "document_id", "id", "first_chunk_id"})
_ID_LIST_CAP = 50
_SCALAR_STRING_CAP = 120


def _collect_ids(value: Any, found: dict[str, None]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _ID_KEYS and isinstance(item, str) and item:
                found[item] = None
            elif key.endswith("_ids") and isinstance(item, list):
                for entry in item:
                    if isinstance(entry, str) and entry:
                        found[entry] = None
            else:
                _collect_ids(item, found)
    elif isinstance(value, list):
        for item in value:
            _collect_ids(item, found)


def summarize_tool_result(content: str) -> str:
    """The compact form of one tool message; content that is not a JSON object is kept."""
    try:
        parsed = json.loads(content)
    except ValueError:
        return content
    if not isinstance(parsed, dict) or parsed.get(COMPACTED_KEY) is True:
        return content
    if "error" in parsed:
        return content
    summary: dict[str, Any] = {COMPACTED_KEY: True}
    for key, value in parsed.items():
        if isinstance(value, list):
            summary[f"{key}_count"] = len(value)
        elif isinstance(value, str):
            if key not in _ID_KEYS and len(value) <= _SCALAR_STRING_CAP:
                summary[key] = value
        elif not isinstance(value, dict):
            summary[key] = value
    ids: dict[str, None] = {}
    _collect_ids(parsed, ids)
    if ids:
        summary["ids"] = list(ids)[:_ID_LIST_CAP]
        if len(ids) > _ID_LIST_CAP:
            summary["ids_omitted"] = len(ids) - _ID_LIST_CAP
    return json.dumps(summary, ensure_ascii=False, default=str)


def compact_history(messages: list[ChatMessage], *, keep_recent: int) -> int:
    """Compact all but the ``keep_recent`` newest tool messages in place; return the count."""
    tool_positions = [i for i, message in enumerate(messages) if message.role == "tool"]
    older = tool_positions[: max(0, len(tool_positions) - max(0, keep_recent))]
    changed = 0
    for index in older:
        message = messages[index]
        content = message.content if isinstance(message.content, str) else ""
        compacted = summarize_tool_result(content)
        if compacted != content:
            messages[index] = ChatMessage(
                role="tool", tool_call_id=message.tool_call_id, content=compacted
            )
            changed += 1
    return changed
