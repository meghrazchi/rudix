"""Counting evaluation runs from usage events (1.2.0, R12-11).

An evaluation run through the chat pipeline writes one ``evaluation.chat_completion`` usage
event per question, each tagged with the run id in ``metadata.evaluation_run_id``. Usage
counters that report "evaluation runs" must count distinct runs, not questions. Any other
``evaluation.*`` event without a run id still counts as one run.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

EVALUATION_USAGE_PREFIX = "evaluation."
EVALUATION_CHAT_COMPLETION_EVENT = "evaluation.chat_completion"


def evaluation_run_key(event_type: str | None, metadata: Any, fallback: str) -> str | None:
    """Return the key that identifies the run an evaluation usage event belongs to.

    ``None`` when the event is not an evaluation event. Events of one chat-pipeline run share
    the key ``run:<id>``; any other evaluation event gets its own key from ``fallback``.
    """
    if not (event_type or "").startswith(EVALUATION_USAGE_PREFIX):
        return None
    if event_type == EVALUATION_CHAT_COMPLETION_EVENT and isinstance(metadata, dict):
        run_id = metadata.get("evaluation_run_id")
        if isinstance(run_id, str) and run_id:
            return f"run:{run_id}"
    return f"event:{fallback}"


def count_evaluation_runs(events: Iterable[tuple[str | None, Any, str]]) -> int:
    """Count distinct evaluation runs in ``(event_type, metadata, fallback_key)`` triples."""
    keys = {evaluation_run_key(event_type, metadata, key) for event_type, metadata, key in events}
    keys.discard(None)
    return len(keys)
