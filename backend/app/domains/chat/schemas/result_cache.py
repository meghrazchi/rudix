"""Result-cache record of the answer trust metadata (1.2.0, R12-08).

Present only when a cache served part of the run. ``answer_served_from_cache`` means the
answer, citations, and confidence were reused from an earlier answer to the same question
(``exact``) or a very similar one (``semantic``) under the same access, scope, settings,
and index; ``original_generated_at`` is when that answer was generated. No ids of the
original answer, its session, or its user are exposed.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class ResultCacheRecord(BaseModel):
    answer_served_from_cache: bool = False
    answer_cache_kind: Literal["exact", "semantic"] | None = None
    original_generated_at: datetime | None = None
    rewrite_cache_hit: bool = False
    retrieval_cache_hit: bool = False
