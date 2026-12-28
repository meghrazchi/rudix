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
# 1.8.0 (R18-08): the model calls of the run engine and of judge calibrations.
EVALUATION_MODEL_CALL_EVENT = "evaluation.model_call"
_RUN_EVENTS = (EVALUATION_CHAT_COMPLETION_EVENT, EVALUATION_MODEL_CALL_EVENT)


def evaluation_run_key(event_type: str | None, metadata: Any, fallback: str) -> str | None:
    """Return the key that identifies the run an evaluation usage event belongs to.

    ``None`` when the event is not an evaluation run's (judge calibration calls included).
    Events of one run share the key ``run:<id>`` (chat completions and, since 1.8.0, the
    model calls of the run engine); any other evaluation event gets its own key from
    ``fallback``.
    """
    if not (event_type or "").startswith(EVALUATION_USAGE_PREFIX):
        return None
    if event_type in _RUN_EVENTS and isinstance(metadata, dict):
        run_id = metadata.get("evaluation_run_id")
        if isinstance(run_id, str) and run_id:
            return f"run:{run_id}"
        if event_type == EVALUATION_MODEL_CALL_EVENT and metadata.get("calibration_id"):
            return None
    return f"event:{fallback}"


def count_evaluation_runs(events: Iterable[tuple[str | None, Any, str]]) -> int:
    """Count distinct evaluation runs in ``(event_type, metadata, fallback_key)`` triples."""
    keys = {evaluation_run_key(event_type, metadata, key) for event_type, metadata, key in events}
    keys.discard(None)
    return len(keys)
