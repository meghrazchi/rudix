"""Follow-up question state of one chat run (1.2.0, R12-09)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class HistoryState:
    """What the condense stage did. ``standalone_question`` is set only when the model
    rewrote the question; retrieval and the answer then use it (``ChatContext.question``)
    while the stored user message keeps the question as asked."""

    # ``off`` (no history read), else how the question was obtained (``CondenseMethod``)
    # or why the stage did not run (``new_session``, ``not_grounded``, ``session_missing``);
    # ``blocked`` (reason ``policy``) when the AI policy topic check refused the rewrite.
    method: str = "off"
    reason: str | None = None
    prior_turn_count: int = 0
    turns_used: int = 0
    summary_used: bool = False
    standalone_question: str | None = None

    def usage_metadata(self) -> dict[str, Any] | None:
        """Usage-event metadata (counts and codes only); ``None`` when the mode is off."""
        if self.method == "off":
            return None
        return {
            "method": self.method,
            "reason": self.reason,
            "rewritten": self.standalone_question is not None,
            "prior_turn_count": self.prior_turn_count,
            "turns_used": self.turns_used,
            "summary_used": self.summary_used,
        }
