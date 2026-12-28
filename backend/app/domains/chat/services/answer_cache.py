"""Exact and semantic answer cache values (1.2.0, R12-08, D6).

Values live in the application cache under the organization scope (``app.core.cache``):

- namespace ``chat_answer``: one ``CachedAnswer`` per exact key (permission fingerprint,
  scope, normalized question, answer settings, index generation, template, and model; see
  ``app.application.chat.pipeline.cache_keys``);
- namespace ``chat_answer_semantic``: per key space (the exact key without the question) a
  bounded list of ``(exact key, question embedding)`` pairs. A lookup takes the most similar
  entry at or above ``CHAT_SEMANTIC_ANSWER_CACHE_THRESHOLD`` and reads its exact value, so a
  semantic hit never crosses permissions, scope, settings, or index generation.

The stored answer is the one before the AI policy post-check (the post-check runs again on
every hit). A value that no longer validates is a miss. Any Redis failure is a miss.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime
from typing import Final

from pydantic import BaseModel, Field, TypeAdapter

from app.core.cache import OrgScope
from app.core.cache_batch import read_many, write_many
from app.core.config import settings
from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.chat.services.confidence_service import ConfidenceExplanation
from app.domains.chat.services.sentence_sources import SentenceLink

NAMESPACE_ANSWER: Final = "chat_answer"
NAMESPACE_ANSWER_SEMANTIC: Final = "chat_answer_semantic"


class CachedAnswer(BaseModel):
    answer: str
    citations: list[ChatCitationResponse]
    confidence_score: float
    confidence_category: str
    confidence_explanation: ConfidenceExplanation
    llm_model: str | None = None
    llm_provider: str | None = None
    # Feeds the AI policy post-check (``stale_source_count``) on a hit.
    stale_source_count: int = 0
    generated_at: datetime
    # Entries of an earlier version have none.
    sentence_links: list[SentenceLink] | None = None


class SemanticEntry(BaseModel):
    key: str
    vector: list[float]


class SemanticIndex(BaseModel):
    entries: list[SemanticEntry] = Field(default_factory=list)


_ANSWER_ADAPTER: Final = TypeAdapter(CachedAnswer)
_INDEX_ADAPTER: Final = TypeAdapter(SemanticIndex)


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    """Cosine similarity; ``0.0`` for vectors of different length or zero norm."""
    if len(left) != len(right) or not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


async def read_answer(scope: OrgScope, key: str) -> tuple[int | None, CachedAnswer | None]:
    """``(version, answer)``; ``version`` is ``None`` when the cache cannot be used."""
    version, hits = await read_many(
        scope=scope, namespace=NAMESPACE_ANSWER, key_ids=[key], adapter=_ANSWER_ADAPTER
    )
    return version, hits.get(key)


async def find_semantic(
    scope: OrgScope, space_key: str, vector: Sequence[float]
) -> CachedAnswer | None:
    """The stored answer of the most similar question in ``space_key`` above the threshold."""
    _, hits = await read_many(
        scope=scope,
        namespace=NAMESPACE_ANSWER_SEMANTIC,
        key_ids=[space_key],
        adapter=_INDEX_ADAPTER,
    )
    index = hits.get(space_key)
    if index is None:
        return None
    threshold = settings.chat_semantic_answer_cache_threshold
    best: tuple[float, str] | None = None
    for entry in index.entries:
        similarity = cosine_similarity(vector, entry.vector)
        if similarity >= threshold and (best is None or similarity > best[0]):
            best = (similarity, entry.key)
    if best is None:
        return None
    _, answer = await read_answer(scope, best[1])
    return answer


async def store_answer(
    scope: OrgScope,
    *,
    version: int,
    key: str,
    answer: CachedAnswer,
    space_key: str | None = None,
    vector: Sequence[float] | None = None,
) -> None:
    """Store ``answer`` under ``version``; with a vector, add it to the semantic index.

    The index update is a read-modify-write: a concurrent store may drop the other's entry,
    which only costs a later semantic hit. The newest entries are kept.
    """
    ttl = settings.chat_answer_cache_ttl_seconds
    await write_many(
        scope=scope,
        version=version,
        namespace=NAMESPACE_ANSWER,
        values={key: answer},
        ttl=ttl,
        adapter=_ANSWER_ADAPTER,
    )
    if space_key is None or vector is None:
        return
    _, hits = await read_many(
        scope=scope,
        namespace=NAMESPACE_ANSWER_SEMANTIC,
        key_ids=[space_key],
        adapter=_INDEX_ADAPTER,
    )
    current = hits.get(space_key) or SemanticIndex()
    entries = [entry for entry in current.entries if entry.key != key]
    entries.append(SemanticEntry(key=key, vector=list(vector)))
    limit = settings.chat_semantic_answer_cache_max_entries
    await write_many(
        scope=scope,
        version=version,
        namespace=NAMESPACE_ANSWER_SEMANTIC,
        values={space_key: SemanticIndex(entries=entries[-limit:])},
        ttl=ttl,
        adapter=_INDEX_ADAPTER,
    )
