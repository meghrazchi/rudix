"""Refusal outcome of one item against ``expected_behavior`` (R18-05).

The positive class is "should refuse" (``expected_behavior == refuse``). ``clarify`` and
``answer`` questions are negatives, so a refusal on them is a false positive.
Precision = refused when expected / all refusals; recall = refused when expected / all
expected refusals; ``accuracy`` is the share of items whose refusal matched the expectation.
The aggregate is computed from counts (``aggregate.refusal_block``), never averaged per item.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.domains.evaluations.question_rules import BEHAVIOR_REFUSE


@dataclass(frozen=True)
class RefusalOutcome:
    expected_refuse: bool
    refused: bool


def refusal_outcome(*, expected_behavior: str, not_found: bool) -> RefusalOutcome:
    return RefusalOutcome(
        expected_refuse=expected_behavior == BEHAVIOR_REFUSE, refused=bool(not_found)
    )
