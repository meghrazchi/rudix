"""Result-cache state of one chat run (1.2.0, R12-08).

Filled by the answer-cache stage, the rewrite and retrieve stages, and read by persistence
(trust metadata, usage metadata, and the answer store). Ids, keys, flags, and timestamps
only; the pre-policy answer and its citations are kept so the stored answer is the one
before the AI policy post-check, which runs again on every hit.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from app.application.chat.pipeline.single_flight import Flight
from app.domains.chat.schemas.chat import ChatCitationResponse

AnswerCacheKind = Literal["exact", "semantic"]


@dataclass
class AnswerCacheLookup:
    """Keys and the cache version an answer lookup read under (the store writes under it)."""

    version: int
    exact_key: str
    space_key: str
    # The question's embedding when the semantic cache ran (stored with the answer).
    question_vector: list[float] | None = None


@dataclass(frozen=True)
class AnswerCacheHit:
    kind: AnswerCacheKind
    original_generated_at: datetime


@dataclass
class CacheState:
    # ``None`` with ``fingerprint_resolved``: the scope is too large to fingerprint.
    fingerprint: str | None = None
    fingerprint_resolved: bool = False
    rewrite_hit: bool = False
    retrieval_hit: bool = False
    answer_lookup: AnswerCacheLookup | None = None
    answer_hit: AnswerCacheHit | None = None
    # Token efficiency: this run answers for the identical questions that wait for it.
    flight: Flight | None = None
    pre_policy_answer: str | None = None
    pre_policy_citations: list[ChatCitationResponse] = field(default_factory=list)

    def release_flight(self) -> None:
        """Wake the waiting runs: the answer is stored, or there will be none."""
        if self.flight is not None:
            self.flight.release()
            self.flight = None
